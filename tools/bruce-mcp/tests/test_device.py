"""End-to-end against the fake Bruce on a pty (real pyserial, real protocol bytes)."""

import pytest

from bruce_mcp.link import BruceError
from bruce_mcp.safety import PolicyError


def test_status(tools):
    s = tools.status()
    assert "1.17" in s["info"]
    assert s["policy"]["allow_destructive"] is False


def test_list_dir(tools, dev):
    r = tools.list_dir("/")
    assert {"name": "scripts", "dir": True, "size": None} in r["entries"]
    r = tools.list_dir("scripts")
    assert r["entries"][0]["name"] == "hello.js"
    with pytest.raises(BruceError):
        tools.list_dir("/nope")


def test_read_file(tools, dev):
    r = tools.read_file("/scripts/hello.js")
    assert r["content"] == 'serial.println("hi");\nserial.println("__DONE__");\n'
    assert "warning" not in r


def test_read_file_with_hash_lines(tools, dev):
    dev.files["/claude/n.md"] = b"# Title\n\n# \n"
    dev.dirs.add("/claude")
    assert tools.read_file("/claude/n.md")["content"] == "# Title\n\n# \n"


def test_read_too_big(tools, dev):
    dev.files["/big.txt"] = b"x" * 5000
    with pytest.raises(BruceError, match="4096"):
        tools.read_file("/big.txt")
    assert not any(c.startswith("cat") for c in dev.commands)


def test_write_roundtrip(tools, dev):
    text = "var a = 1;\r\nprintln(\"привет\");\n\n// конец\n"
    r = tools.write_file("/scripts/new.js", text)
    assert r["verified"] is True, r
    assert dev.files["/scripts/new.js"] == text.encode()
    assert tools.read_file("/scripts/new.js")["content"] == text


def test_write_large(tools, dev):
    text = "".join(f"line {i:05d} " + "x" * 50 + "\n" for i in range(300))  # ~18 KB
    r = tools.write_file("/scripts/large.txt", text)
    assert r["verified"] is True
    assert dev.files["/scripts/large.txt"] == text.encode()


def test_write_no_trailing_newline(tools, dev):
    r = tools.write_file("/scripts/t.txt", "abc")
    assert dev.files["/scripts/t.txt"] == b"abc\n"
    assert "note" in r


def test_write_guards(tools, dev):
    with pytest.raises(PolicyError):
        tools.write_file("/bruce.conf", "{}")
    with pytest.raises(PolicyError):
        tools.write_file("/bruce.conf", "{}", allow_outside_roots=True)
    with pytest.raises(BruceError, match="EOF"):
        tools.write_file("/scripts/x.txt", "a\nEOF\nb\n")
    with pytest.raises(BruceError, match="overwrite"):
        tools.write_file("/scripts/hello.js", "x\n")
    tools.write_file("/scripts/hello.js", "x\n", overwrite=True)
    assert dev.files["/scripts/hello.js"] == b"x\n"
    assert "/bruce.conf" not in dev.files


def test_write_outside_with_both_flags(danger_tools, dev):
    danger_tools.write_file("/bruce.conf", "{}\n", allow_outside_roots=True)
    assert dev.files["/bruce.conf"] == b"{}\n"


def test_delete_guards(tools, danger_tools, dev):
    with pytest.raises(PolicyError):
        tools.delete("/scripts/hello.js", confirm="DELETE /scripts/hello.js")
    with pytest.raises(PolicyError):
        danger_tools.delete("/scripts/hello.js")
    assert "/scripts/hello.js" in dev.files
    danger_tools.delete("/scripts/hello.js", confirm="DELETE /scripts/hello.js")
    assert "/scripts/hello.js" not in dev.files


def test_mkdir(tools, dev):
    assert tools.make_dir("/claude/sub")["created"] is True
    assert tools.make_dir("/claude/sub")["created"] is False
    with pytest.raises(PolicyError):
        tools.make_dir("/other")


def test_run_js_file(tools, dev):
    r = tools.run_js_file("/scripts/hello.js", timeout=5)
    assert r["marker_found"] is True
    assert "hi" in r["output"]


def test_run_js_buffer(tools, dev):
    r = tools.run_js_buffer(
        'serial.println("one");\nserial.println("two");\nserial.println("__DONE__");\n', timeout=5
    )
    assert r["marker_found"] is True
    assert "one" in r["output"] and "two" in r["output"]
    assert "Reading input data" not in r["output"]


def test_run_js_es6_warning_and_tx_block(tools, dev):
    r = tools.run_js_buffer('let a = 1;\nserial.println("__DONE__");', timeout=5)
    assert any("let" in w for w in r["warnings"])
    with pytest.raises(PolicyError):
        tools.run_js_buffer('var ir = require("ir"); ir.transmitFile("/infrared/a.ir");')


def test_run_js_no_marker(tools, dev):
    r = tools.run_js_buffer('serial.println("only");', wait_for="", timeout=5)
    assert "only" in r["output"]


def test_bare_println_warns(tools, dev):
    r = tools.run_js_buffer('println("hi");', wait_for="", timeout=3)
    assert any("serial.println" in w for w in r["warnings"])
    assert "ReferenceError" in r["output"]
    r = tools.run_js_buffer('serial.println("__DONE__");', timeout=3)
    assert "warnings" not in r


def test_nav_and_menu(tools, dev):
    m = tools.get_menu()
    assert m["menu_title"] == "Main Menu" and m["active"] == 0
    r = tools.nav("next", times=2)
    assert r["menu"]["active"] == 2
    assert r["menu"]["options"][2]["label"] == "RF"
    r = tools.nav("select")
    assert r["menu"]["menu_title"] == "RF"
    with pytest.raises(BruceError):
        tools.nav("jump")
    assert tools.select_menu(1)["selected"] == 1


def test_raw_command(tools, dev):
    assert "Available" in tools.raw_command("help")["output"]
    with pytest.raises(PolicyError):
        tools.raw_command("ir tx NEC 0x04 0x08")
    with pytest.raises(PolicyError):
        tools.raw_command("factory_reset")
    with pytest.raises(PolicyError):
        tools.raw_command("subghz jammer")
    with pytest.raises(PolicyError):
        tools.raw_command("storage write /a 10")
    assert not any(c.startswith(("ir tx", "factory", "subghz", "storage write")) for c in dev.commands)


def test_readonly_mode(dev):
    from bruce_mcp.link import BruceLink
    from bruce_mcp.safety import Policy
    from bruce_mcp.server import BruceTools

    link = BruceLink(port=dev.port, settle=0.1, chunk_delay=0)
    t = BruceTools(link, Policy(readonly=True))
    try:
        assert t.list_dir("/")["entries"]
        assert t.raw_command("info")["output"]
        for call in (lambda: t.write_file("/scripts/a.txt", "x"),
                     lambda: t.nav("next"),
                     lambda: t.run_js_file("/scripts/hello.js"),
                     lambda: t.raw_command("wifi on")):
            with pytest.raises(PolicyError):
                call()
    finally:
        link.close()


def test_noise_before_command(tools, dev):
    tools.status()
    dev.println("[I] some async log line")  # stale noise must be drained
    r = tools.read_file("/scripts/hello.js")
    assert "async log" not in r["content"]


def test_boot_after_open(dev):
    """First command lands while the device reboots after port open: retried once."""
    from bruce_mcp.link import BruceLink
    from bruce_mcp.safety import Policy
    from bruce_mcp.server import BruceTools

    link = BruceLink(port=dev.port, settle=0.1, chunk_delay=0)
    try:
        link.open()
        dev.reboot(1.5)  # reset happens just after open, as on the real Mac
        s = BruceTools(link, Policy()).status()
        assert "1.17" in s["info"]
    finally:
        link.close()
