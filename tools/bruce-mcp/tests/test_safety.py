import pytest

from bruce_mcp.parsing import parse_ls, parse_options_json, parse_options_list, parse_stat
from bruce_mcp.safety import (
    DESTRUCTIVE, FORBIDDEN, SAFE, TX, USE_TOOL, Policy, PolicyError,
    classify_command, es5_warnings, js_uses_tx, normalize_path,
)


@pytest.mark.parametrize("raw,norm", [
    ("scripts/a.js", "/scripts/a.js"),
    ("/scripts//a.js", "/scripts/a.js"),
    ("/scripts/./a.js", "/scripts/a.js"),
    ("//x", "/x"),
    ("/", "/"),
])
def test_normalize(raw, norm):
    assert normalize_path(raw) == norm


@pytest.mark.parametrize("bad", ["", "  ", "/a/../b", "..", '/a"b', "/a\nb"])
def test_normalize_rejects(bad):
    with pytest.raises(PolicyError):
        normalize_path(bad)


def test_roots():
    p = Policy()
    assert p.in_roots("/scripts/x.js")
    assert p.in_roots("/scripts")
    assert not p.in_roots("/scriptsX/x.js")
    assert not p.in_roots("/bruce.conf")
    with pytest.raises(PolicyError):
        p.check_write("/bruce.conf", allow_outside_roots=False)
    with pytest.raises(PolicyError):  # flag alone is not enough
        p.check_write("/bruce.conf", allow_outside_roots=True)
    Policy(allow_destructive=True).check_write("/bruce.conf", allow_outside_roots=True)
    with pytest.raises(PolicyError):
        Policy(readonly=True).check_write("/scripts/a.js", False)


def test_destructive_confirm():
    p = Policy(allow_destructive=True)
    with pytest.raises(PolicyError):
        p.check_destructive("x", "", "DELETE /a")
    p.check_destructive("x", "DELETE /a", "DELETE /a")
    with pytest.raises(PolicyError):
        Policy().check_destructive("x", "DELETE /a", "DELETE /a")


@pytest.mark.parametrize("cmd,kind", [
    ("ls /", SAFE),
    ("info", SAFE),
    ("ir rx", SAFE),
    ("ir tx NEC 0x04 0x08", TX),
    ("ir tx_from_file /a.ir", TX),
    ("subghz tx_from_file /a.sub", TX),
    ("rf scan 433 434", SAFE),
    ("badusb run_from_file /x.txt", TX),
    ("rfid clone", TX),
    ("nfc write", TX),
    ("rm /a", DESTRUCTIVE),
    ("storage remove /a", DESTRUCTIVE),
    ("factory_reset", DESTRUCTIVE),
    ("settings priColor 0xff", DESTRUCTIVE),
    ("settings", SAFE),
    ("storage write /a 10", USE_TOOL),
    ("js run_from_buffer 10", USE_TOOL),
    ("js /scripts/tx.js", USE_TOOL),
    ("js run_from_file /scripts/tx.js", USE_TOOL),
    ("run /scripts/tx.js", USE_TOOL),
    ("interpreter /scripts/tx.js", USE_TOOL),
    ("js exit", SAFE),
    ("subghz jammer", FORBIDDEN),
    ("rf JAM 433", FORBIDDEN),
])
def test_classify(cmd, kind):
    assert classify_command(cmd).kind == kind


def test_es5():
    assert es5_warnings("var a = 1; function f(){ return a; }") == []
    w = es5_warnings("let a = () => 1; const b = `x`;")
    assert "let" in w and "const" in w and "arrow functions (=>)" in w
    assert es5_warnings("// let x = 1\nvar y;") == []
    assert js_uses_tx('var ir = require("ir"); ir.transmitFile("/a.ir");')
    assert not js_uses_tx('println("hi")')


def test_parsers():
    ls = parse_ls("b.txt\t12\r\nscripts\t<DIR>\nA.js\t3\n")
    assert ls[0] == {"name": "scripts", "dir": True, "size": None}
    assert [e["name"] for e in ls[1:]] == ["A.js", "b.txt"]
    assert parse_stat("File: /a\nSize: 10\t\tregular file\nModify: 5\n") == {"size": 10, "dir": False, "mtime": 5}
    assert parse_stat("") is None
    m = parse_options_list("Next Pressed\nand Released after 1ms\nActual Menu: Main\nOptions available: \n 0 - WiFi\n>1 - BLE\n")
    assert m == {"menu_title": "Main", "options": [{"n": 0, "label": "WiFi"}, {"n": 1, "label": "BLE"}], "active": 1}
    j = parse_options_json('{"width":320, "height":170,"menu":"main_menu","menu_title":"M", "options":[{"n":0,"label":"A"}], "active":0}')
    assert j["options"][0]["label"] == "A"
    # unescaped quote in a label breaks JSON -> regex fallback
    j = parse_options_json('{"width":320, "height":170,"menu":"sub_menu","menu_title":"M", "options":[{"n":0,"label":"Say "hi""},{"n":1,"label":"B"}], "active":1}')
    assert j["options"][1]["label"] == "B" and j["active"] == 1
