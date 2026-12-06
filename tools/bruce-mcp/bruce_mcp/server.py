"""MCP server: drive a Bruce 1.17 device over USB serial.

Run:  bruce-mcp            (stdio transport, for any MCP client)
Env:  BRUCE_PORT, BRUCE_BAUD, BRUCE_DTR, BRUCE_WRITE_ROOTS, BRUCE_MCP_READONLY,
      BRUCE_MCP_ALLOW_DESTRUCTIVE, BRUCE_MCP_ALLOW_TX
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # SDK 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]
from mcp.types import ToolAnnotations

from . import __version__
from .link import BruceError, BruceLink, find_ports, quote_arg
from .parsing import parse_ls, parse_options_json, parse_options_list, parse_stat
from .safety import (
    DESTRUCTIVE,
    FORBIDDEN,
    TX,
    USE_TOOL,
    Policy,
    PolicyError,
    classify_command,
    es5_warnings,
    js_uses_tx,
    normalize_path,
)

MAX_CAT = 4096            # SAFE_STACK_BUFFER_SIZE on PSRAM boards (readSmallFile limit)
MAX_WRITE = 256 * 1024    # sanity cap for text uploads over serial
_BARE_PRINTLN = re.compile(r"(?<![.\w$])println\s*\(")
NAV_SETTLE = 0.3          # seconds to let the menu redraw after `nav`
NAV_BUTTONS = ("next", "prev", "up", "down", "sel", "esc", "nextpage", "prevpage")


class BruceTools:
    """All tool logic, independent of MCP (unit-testable)."""

    def __init__(self, link: BruceLink, policy: Policy) -> None:
        self.link = link
        self.policy = policy

    # ------------------------------------------------------------- helpers
    def _cmd(self, cmd: str, timeout: float = 5.0) -> str:
        res = self.link.command(cmd, timeout)
        if not res.prompt_seen:
            raise BruceError(
                f"No response to `{cmd}` within {timeout} s. The device is busy (dialog open, "
                "script running?) or wrong port. Received: " + res.output[-300:]
            )
        return res.output

    def _stat(self, path: str) -> dict | None:
        return parse_stat(self._cmd(f"storage stat {quote_arg(path)}"))

    # --------------------------------------------------------------- tools
    def status(self) -> dict:
        info = self._cmd("info")
        return {
            "port": self.link.connected_port,
            "policy": self.policy.describe(),
            "server_version": __version__,
            "info": info.strip(),
        }

    def list_ports(self) -> dict:
        return {"candidates": find_ports(), "configured": self.link.port}

    def list_dir(self, path: str = "/") -> dict:
        path = normalize_path(path)
        out = self._cmd(f"ls {quote_arg(path)}", timeout=10)
        entries = parse_ls(out)
        if not entries:
            st = self._stat(path)
            if st is None:
                raise BruceError(f"Folder {path} not found (or SD not mounted)")
            if not st["dir"]:
                raise BruceError(f"{path} is a file, not a folder")
        return {"path": path, "entries": entries}

    def stat(self, path: str) -> dict:
        path = normalize_path(path)
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} not found")
        return {"path": path, **st}

    def read_file(self, path: str) -> dict:
        path = normalize_path(path)
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} not found")
        if st["dir"]:
            raise BruceError(f"{path} is a folder, use list_dir")
        if st["size"] > MAX_CAT:
            # Bruce would show a blocking "File is too big" dialog on screen.
            raise BruceError(
                f"{path}: {st['size']} bytes, but serial `cat` in Bruce 1.17 reads at most {MAX_CAT}. "
                "For large files use Files → Mass Storage or the WebUI."
            )
        if st["size"] == 0:
            return {"path": path, "size": 0, "content": ""}
        body, ok = self.link.command_bytes(f"cat {quote_arg(path)}", timeout=10)
        if not ok:
            raise BruceError(f"Did not see the end of the `cat {path}` output")
        if body.endswith(b"\r\n"):
            body = body[:-2]
        elif body.endswith(b"\n"):
            body = body[:-1]
        text = body.decode("utf-8", errors="replace")
        result: dict[str, Any] = {"path": path, "size": st["size"], "content": text}
        if len(body) != st["size"]:
            result["warning"] = (
                f"Received {len(body)} bytes but the file size is {st['size']}: possible log noise "
                "or binary data."
            )
        if "�" in text:
            result["warning"] = "The file looks binary: the serial channel carries text only."
        return result

    def write_file(
        self,
        path: str,
        content: str,
        overwrite: bool = False,
        allow_outside_roots: bool = False,
    ) -> dict:
        path = normalize_path(path)
        self.policy.check_write(path, allow_outside_roots)
        if not content:
            raise BruceError("Cannot write an empty file: Bruce 1.17 ignores empty input.")
        if "\x00" in content:
            raise BruceError("Text only: null bytes cannot be sent over serial.")
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE:
            raise BruceError(f"File too large ({len(data)} bytes), limit {MAX_WRITE}.")
        lines = content.split("\n")
        if content.endswith("\n"):
            lines = lines[:-1]
        if any(line.rstrip("\r") == "EOF" for line in lines):
            raise BruceError("The file contains a line `EOF`: Bruce would treat it as the end of the transfer.")

        st = self._stat(path)
        if st is not None:
            if st["dir"]:
                raise BruceError(f"{path} is a folder")
            if not overwrite:
                raise BruceError(f"{path} already exists ({st['size']} bytes). Pass overwrite=true.")

        expected = data if content.endswith("\n") else data + b"\n"
        size_hint = len(expected) + len(lines) + 64
        res = self.link.command_with_payload(
            f"storage write {quote_arg(path)} {size_hint}", lines, timeout=30 + len(data) / 2000
        )
        if "File written" not in res.output:
            raise BruceError("Bruce did not confirm the write. Response: " + res.output.strip()[-300:])

        after = self._stat(path)
        result: dict[str, Any] = {"path": path, "bytes": len(expected), "verified": False}
        if not content.endswith("\n"):
            result["note"] = "Bruce appends a newline to every line, including the last."
        if after is None or after["size"] != len(expected):
            result["warning"] = (
                f"Size after write {after and after['size']} does not match the expected {len(expected)}."
            )
            return result
        if len(expected) <= MAX_CAT:
            back, _ = self.link.command_bytes(f"cat {quote_arg(path)}", timeout=10)
            if back.endswith(b"\r\n"):
                back = back[:-2]
            elif back.endswith(b"\n"):
                back = back[:-1]
            result["verified"] = back == expected
            if not result["verified"]:
                result["warning"] = "Read-back content does not match what was sent."
        else:
            result["verified"] = True
            result["note"] = (result.get("note", "") + " Only the size was verified (file larger than 4 KB).").strip()
        return result

    def make_dir(self, path: str, allow_outside_roots: bool = False) -> dict:
        path = normalize_path(path)
        self.policy.check_write(path, allow_outside_roots, what="Create folder")
        out = self._cmd(f"mkdir {quote_arg(path)}")
        if "Directory created" in out:
            return {"path": path, "created": True}
        if "already exists" in out:
            return {"path": path, "created": False, "note": "already exists"}
        raise BruceError("Could not create folder: " + out.strip())

    def delete(self, path: str, confirm: str = "") -> dict:
        path = normalize_path(path)
        if path == "/":
            raise PolicyError("The root cannot be deleted.")
        self.policy.check_destructive("Delete", confirm, f"DELETE {path}")
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} not found")
        cmd = "rmdir" if st["dir"] else "rm"
        out = self._cmd(f"{cmd} {quote_arg(path)}")
        ok = "removed" in out
        if not ok:
            raise BruceError(f"Bruce did not delete {path}: {out.strip()} (a folder must be empty)")
        return {"path": path, "deleted": True}

    def _js_preflight(self, code: str | None) -> list[str]:
        warnings: list[str] = []
        if code is None:
            if not self.policy.allow_tx:
                warnings.append("Script is larger than 4 KB: not checked for transmit calls (transmit/badusb).")
            return warnings
        if _BARE_PRINTLN.search(code):
            warnings.append(
                "Bruce 1.17 has no global println (ReferenceError). To print to serial "
                "use serial.println(...)."
            )
        es = es5_warnings(code)
        if es:
            warnings.append("Looks like non-ES5 code: " + ", ".join(es) + ". Bruce may fail to run the script.")
        if js_uses_tx(code) and not self.policy.allow_tx:
            raise PolicyError(
                "The script transmits over the air or USB (transmit/badusb). This is allowed only with "
                "BRUCE_MCP_ALLOW_TX=1 and only on your own hardware."
            )
        return warnings

    def _run_js(self, start_output: str, tail: bytes, wait_for: str | None, timeout: float) -> dict:
        text, found = self.link.collect(
            timeout, until=wait_for or None, idle=None if wait_for else 2.0, start=tail
        )
        result: dict[str, Any] = {"output": (start_output + text).strip("\n")}
        if wait_for:
            result["marker_found"] = found
            if not found:
                result["note"] = (
                    f"Marker {wait_for!r} did not arrive within {timeout} s. The script may still be running: "
                    "use read_output to read the rest, stop_js to stop it."
                )
        return result

    def run_js_file(self, path: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        self.policy.require_not_readonly("Run JS")
        path = normalize_path(path)
        st = self._stat(path)
        if st is None or st["dir"]:
            raise BruceError(f"Script {path} not found on the SD card")
        code = None
        if st["size"] <= MAX_CAT:
            code = self.read_file(path)["content"]
        warnings = self._js_preflight(code)
        res = self.link.command(f"js {quote_arg(path)}", timeout=5, prompt_anywhere=True)
        out = self._run_js(res.output, res.after_prompt, wait_for, timeout)
        out["path"] = path
        if warnings:
            out["warnings"] = warnings
        return out

    def run_js_buffer(self, code: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        self.policy.require_not_readonly("Run JS")
        if not code.strip():
            raise BruceError("Empty code")
        warnings = self._js_preflight(code)
        lines = code.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines = lines[:-1]
        size = len(code.encode("utf-8")) + len(lines) + 64
        res = self.link.command_with_payload(
            f"js run_from_buffer {size}", lines, timeout=15, prompt_anywhere=True
        )
        out = self._run_js(res.output, res.after_prompt, wait_for, timeout)
        if warnings:
            out["warnings"] = warnings
        return out

    def stop_js(self) -> dict:
        return {"output": self._cmd("js exit").strip()}

    def read_output(self, seconds: float = 3.0, until: str = "") -> dict:
        text, found = self.link.collect(seconds, until=until or None)
        out: dict[str, Any] = {"output": text}
        if until:
            out["marker_found"] = found
        return out

    def nav(self, button: str, times: int = 1, hold_ms: int = 1) -> dict:
        self.policy.require_not_readonly("Button presses")
        b = button.strip().lower()
        if b == "select":
            b = "sel"
        if b not in NAV_BUTTONS:
            raise BruceError(f"Unknown button {button!r}. Allowed: {', '.join(NAV_BUTTONS)}")
        times = max(1, min(int(times), 50))
        hold_ms = max(1, min(int(hold_ms), 5000))
        out = ""
        for _ in range(times):
            out = self._cmd(f"nav {b} {hold_ms}", timeout=5 + hold_ms / 1000)
        # Bruce prints the option list right after the press, before the menu task
        # redraws (seen on a real device: `active` was still the old item).
        # Give it a moment and ask again.
        time.sleep(NAV_SETTLE)
        try:
            menu = self.get_menu()
        except BruceError:
            menu = parse_options_list(out)
        return {"button": b, "times": times, "menu": menu}

    def get_menu(self) -> dict:
        out = self._cmd("optionsJSON")
        data = parse_options_json(out)
        if data is None:
            data = parse_options_list(self._cmd("options"))
        return data

    def select_menu(self, index: int) -> dict:
        self.policy.require_not_readonly("Menu selection")
        out = self._cmd(f"options {int(index)}")
        if "Selected option" not in out:
            raise BruceError("Item not selected: " + out.strip()[-300:])
        return {"selected": int(index), "output": out.strip()}

    def raw_command(self, command: str, timeout: float = 5.0, confirm: str = "") -> dict:
        command = command.strip()
        if not command:
            raise BruceError("Empty command")
        v = classify_command(command)
        if v.kind == FORBIDDEN:
            raise PolicyError(f"`{command}` is forbidden: {v.reason}.")
        if v.kind == USE_TOOL:
            raise PolicyError(f"`{command}` cannot go through raw_command: {v.reason}.")
        if v.kind == TX and not self.policy.allow_tx:
            raise PolicyError(
                f"`{command}`: {v.reason}. Transmit is allowed only with BRUCE_MCP_ALLOW_TX=1 "
                "and only on your own hardware."
            )
        if v.kind == DESTRUCTIVE:
            self.policy.check_destructive(f"`{command}` ({v.reason})", confirm, f"RUN {command}")
        elif self.policy.readonly and not _readonly_ok(command):
            raise PolicyError("The server is read-only: only read commands are allowed.")
        res = self.link.command(command, timeout=float(timeout))
        out: dict[str, Any] = {"command": command, "output": res.output.strip("\n")}
        if not res.prompt_seen:
            out["note"] = "The `# ` prompt did not arrive before the timeout: output may be incomplete."
        return out


_READONLY_PREFIXES = (
    "ls", "dir", "cat", "type", "storage list", "storage read", "storage stat", "storage md5",
    "storage crc32", "storage free", "md5", "crc32", "info", "free", "uptime", "date", "help",
    "optionsjson", "loader list", "i2c", "settings",
)


def _readonly_ok(cmd: str) -> bool:
    c = " ".join(cmd.lower().split())
    if c.startswith("settings ") and len(c.split()) > 2:
        return False
    return any(c == p or c.startswith(p + " ") for p in _READONLY_PREFIXES)


# ---------------------------------------------------------------- MCP glue
INSTRUCTIONS = """\
Control a LilyGo T-Embed CC1101 Plus running Bruce 1.17 over USB serial.
Rules: scripts must be ES5 (var, function; no let/const/=>/Promise).
Bruce 1.17 runs MicroQuickJS: there is no global println and console.log does not
reach USB serial. Print to serial with serial.println("...") (or require("serial")).
End the script with serial.println("__DONE__") so run_js_* knows it has finished.
read_file reads text only, up to 4 KB. Deletion, writes outside the allowed folders and
transmit (IR/Sub-GHz/BadUSB) are disabled until the owner enables them in the config.
Dangerous operations require confirm and the owner's explicit consent in chat; never
supply confirm on your own. Jammers are always forbidden.
"""


def _wrap(fn):
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (BruceError, PolicyError) as e:
            raise ToolError(str(e)) from e

    return call


def build_server(tools: BruceTools) -> Any:
    mcp = _Server("bruce", instructions=INSTRUCTIONS)
    ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    rw = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    danger = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)
    t = _wrap

    @mcp.tool(annotations=ro)
    def bruce_status() -> dict:
        """Port, safety mode and the device `info` output. Start here."""
        return t(tools.status)()

    @mcp.tool(annotations=ro)
    def list_ports() -> dict:
        """Serial ports that look like Bruce (Espressif VID 0x303A or /dev/cu.usbmodem*)."""
        return t(tools.list_ports)()

    @mcp.tool(annotations=ro)
    def list_dir(path: str = "/") -> dict:
        """SD folder contents: [{name, dir, size}]."""
        return t(tools.list_dir)(path)

    @mcp.tool(annotations=ro)
    def stat(path: str) -> dict:
        """Size, type and modification time of an SD file or folder."""
        return t(tools.stat)(path)

    @mcp.tool(annotations=ro)
    def read_file(path: str) -> dict:
        """Read a text file from the SD card (Bruce 1.17 serial returns at most 4096 bytes)."""
        return t(tools.read_file)(path)

    @mcp.tool(annotations=rw)
    def write_file(path: str, content: str, overwrite: bool = False, allow_outside_roots: bool = False) -> dict:
        """Write a text file to the SD card (text only, no `EOF` line).

        By default only into allowed folders (BRUCE_WRITE_ROOTS) and without overwriting.
        An existing file is overwritten only with overwrite=true.
        """
        return t(tools.write_file)(path, content, overwrite, allow_outside_roots)

    @mcp.tool(annotations=rw)
    def make_dir(path: str, allow_outside_roots: bool = False) -> dict:
        """Create a folder on the SD card (in allowed folders)."""
        return t(tools.make_dir)(path, allow_outside_roots)

    @mcp.tool(annotations=danger)
    def delete(path: str, confirm: str = "") -> dict:
        """Delete a file or an empty folder. Requires BRUCE_MCP_ALLOW_DESTRUCTIVE=1 and confirm="DELETE <path>".

        Ask the owner before calling.
        """
        return t(tools.delete)(path, confirm)

    @mcp.tool(annotations=rw)
    def run_js_file(path: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        """Run a JS script from the SD card and collect its serial.println() output until the wait_for marker or timeout.

        wait_for="" waits for 2 s of silence.
        """
        return t(tools.run_js_file)(path, wait_for, timeout)

    @mcp.tool(annotations=rw)
    def run_js_buffer(code: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        """Run ES5 code without writing to the SD card (js run_from_buffer) and collect the output.

        Print to serial with serial.println(...). Add serial.println("__DONE__") at the end.
        """
        return t(tools.run_js_buffer)(code, wait_for, timeout)

    @mcp.tool(annotations=rw)
    def stop_js() -> dict:
        """Stop the running JS script (js exit)."""
        return t(tools.stop_js)()

    @mcp.tool(annotations=ro)
    def read_output(seconds: float = 3.0, until: str = "") -> dict:
        """Read pending serial output (for example from a long-running script)."""
        return t(tools.read_output)(seconds, until)

    @mcp.tool(annotations=rw)
    def nav(button: str, times: int = 1, hold_ms: int = 1) -> dict:
        """Press a button: next, prev, up, down, sel, esc, nextpage, prevpage. Returns the menu after the press."""
        return t(tools.nav)(button, times, hold_ms)

    @mcp.tool(annotations=ro)
    def get_menu() -> dict:
        """Current on-screen menu: title, items and the selected item (optionsJSON)."""
        return t(tools.get_menu)()

    @mcp.tool(annotations=rw)
    def select_menu(index: int) -> dict:
        """Select an item of the current menu by its number n from get_menu."""
        return t(tools.select_menu)(index)

    @mcp.tool(annotations=danger)
    def raw_command(command: str, timeout: float = 5.0, confirm: str = "") -> dict:
        """Any Bruce serial CLI command (help, info, loader list, ir rx ...).

        Transmit (tx, badusb, tag writes) requires BRUCE_MCP_ALLOW_TX=1.
        Deletion, factory_reset, format and settings changes require
        BRUCE_MCP_ALLOW_DESTRUCTIVE=1 and confirm="RUN <command>". Jammers are forbidden.
        Almost any command except nav/options returns the device to the main menu.
        """
        return t(tools.raw_command)(command, timeout, confirm)

    return mcp


def make_tools_from_env() -> BruceTools:
    link = BruceLink(
        port=os.environ.get("BRUCE_PORT") or None,
        baudrate=int(os.environ.get("BRUCE_BAUD", "115200")),
        dtr=os.environ.get("BRUCE_DTR", "1").strip().lower() not in {"0", "false", "no", "off"},
    )
    return BruceTools(link, Policy.from_env())


def main() -> None:
    build_server(make_tools_from_env()).run()


if __name__ == "__main__":
    main()
