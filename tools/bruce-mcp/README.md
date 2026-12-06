---
title: bruce-mcp, an MCP server for Bruce 1.17 over USB serial
device: LilyGo T-Embed CC1101 Plus
firmware: Bruce 1.17
status: tested against a serial emulator; NOT yet verified on a live device
tags: [bruce, t-embed, mcp, serial]
---

# bruce-mcp

A local MCP server for macOS that drives a T-Embed running Bruce 1.17 over a USB cable.
It reads and writes files on the SD card, runs JS scripts, presses buttons and reads the menu.
Wi-Fi, WebUI and Mass Storage are not needed.

> **Status.** The protocol was checked against the Bruce `1.17` tag sources
> (`serialcmds.cpp`, `storage_commands.cpp`, `interpreter_commands.cpp`, `util_commands.cpp`).
> The tests run real pyserial against a Bruce emulator on a pseudo-terminal, plus a full
> MCP exchange over stdio. **Not verified on a live device.** Follow
> "First check on the device" for the first run.

## Tools

| Tool | What it does | Guard |
|---|---|---|
| `bruce_status` | port, safety mode, `info` output | read |
| `list_ports` | ports that look like Bruce | read |
| `list_dir(path)` | folder contents `[{name, dir, size}]` | read |
| `stat(path)` | size, type, modification time | read |
| `read_file(path)` | text file **up to 4096 bytes** | read |
| `write_file(path, content, overwrite, allow_outside_roots)` | text file on SD, verified by read-back | allowed folders only, no overwrite by default |
| `make_dir(path)` | create a folder | allowed folders only |
| `delete(path, confirm)` | delete a file or empty folder | off by default + confirmation |
| `run_js_file(path, wait_for, timeout)` | run an SD script and collect its `serial.println()` | transmit blocked without a flag |
| `run_js_buffer(code, wait_for, timeout)` | run code without writing to SD | transmit blocked without a flag |
| `stop_js` | `js exit` | |
| `read_output(seconds, until)` | read background output of a long script | read |
| `nav(button, times, hold_ms)` | buttons `next prev up down sel esc nextpage prevpage` | |
| `get_menu` | current menu: title, items, selected item | read |
| `select_menu(index)` | select an item by number | |
| `raw_command(command, timeout, confirm)` | any serial CLI command | classifier, see below |

## Install (macOS)

Python 3.10+ is required. The system `python3` on a Mac is often 3.9, so `uv` is the
easiest way (it downloads the right Python):

```bash
brew install uv
cd path/to/tep-dev/tools/bruce-mcp
uv sync                                 # creates .venv, installs mcp + pyserial
uv run python -c "import bruce_mcp.server; print('ok')"   # check the install
```

Without uv: `python3.12 -m venv .venv && .venv/bin/pip install -e .`; the server
command is then `.venv/bin/bruce-mcp`.

## Find the device port

1. Connect the T-Embed with a **data** cable (not charge-only) and power it on.
2. In Terminal:
   ```bash
   ls /dev/cu.usbmodem*
   ```
   You should see something like `/dev/cu.usbmodem1101`. If nothing shows: try another
   cable or port, check that the device is on, and that Mass Storage mode is off.
   **There is no serial port in Mass Storage mode.** Press RST and let the device boot
   to the main menu without entering Mass Storage; the port then appears
   (verified on a MacBook Air, `/dev/cu.usbmodem1101`).
3. Compare the port lists before and after connecting if there are several.
4. The server finds the port itself when there is only one (by Espressif USB VID
   `0x303A` or the `/dev/cu.usbmodem*` mask). With several ports, set `BRUCE_PORT`.

Use `cu.*`, not `tty.*`. Only one program can hold the port: close `screen`, `tio`,
Arduino Serial Monitor and any Web Serial tab before starting the server.

## Connect an MCP client

Any MCP client that supports stdio servers works. The server command is:

```bash
uv --directory /absolute/path/to/tep-dev/tools/bruce-mcp run bruce-mcp
```

Typical JSON configuration (use absolute paths; find `uv` with `which uv`, on Apple
Silicon usually `/opt/homebrew/bin/uv`):

```json
{
  "mcpServers": {
    "bruce": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/absolute/path/to/tep-dev/tools/bruce-mcp", "run", "bruce-mcp"],
      "env": {
        "BRUCE_PORT": "/dev/cu.usbmodem1101"
      }
    }
  }
}
```

`BRUCE_PORT` can be dropped when there is a single port. Restart the client fully
after editing its configuration.

## Safety

By default the server is safe: it can read, write text into its own folders, run
scripts that do not transmit, and browse the menu. Everything else is enabled with
environment variables in the `env` block of the configuration.

| Variable | Default | What it allows |
|---|---|---|
| `BRUCE_WRITE_ROOTS` | `/scripts,/BruceJS,/infrared,/mcp` | folders where writing and folder creation are allowed |
| `BRUCE_MCP_READONLY=1` | off | forbids writes, JS runs and button presses; `raw_command` accepts read commands only |
| `BRUCE_MCP_ALLOW_DESTRUCTIVE=1` | off | `delete`, writes outside allowed folders, `rm/rmdir`, `factory_reset`, `format`, `settings` changes |
| `BRUCE_MCP_ALLOW_TX=1` | off | transmit: `ir tx*`, `subghz/rf tx*`, `badusb`, tag write/clone/emulate; JS scripts with `transmit`/`badusb` |
| `BRUCE_PORT` | auto-detect | port path |
| `BRUCE_BAUD` | `115200` | baud rate |
| `BRUCE_DTR=0` | DTR asserted | deassert DTR (only if something breaks with DTR asserted) |

Rules:

- **Writing outside the allowed folders** needs both `BRUCE_MCP_ALLOW_DESTRUCTIVE=1`
  in the configuration and `allow_outside_roots=true` in the call. This protects
  `bruce.conf`, for example.
- **Overwriting** an existing file needs `overwrite=true`.
- **Deletion and dangerous commands** need `BRUCE_MCP_ALLOW_DESTRUCTIVE=1` and a
  confirmation string in the call: `confirm="DELETE /path"` for `delete`,
  `confirm="RUN <command>"` for `raw_command`. The client is instructed to ask the
  owner before such calls.
- **Jammers** (`jam*`) are always blocked, with no flag (illegal in Switzerland).
- `storage write`, `storage ymodem` and `js run_from_buffer` are not allowed through
  `raw_command`: they break the protocol; use `write_file` and `run_js_buffer`.
- Running scripts (`js <file>`, `run`, `interpreter`) through `raw_command` is also
  blocked: use `run_js_file`, which checks for transmit calls. `js exit` is allowed.
- The JS transmit check is heuristic (it looks for `transmit`, `badusb`, `.emulate`)
  and only works for scripts up to 4 KB: a larger file cannot be read by the server,
  which warns about it. This guards against accidents; it is not a sandbox.

Transmitting (IR, Sub-GHz, BadUSB, tag emulation) is for your own hardware or with
written permission only.

## Writing scripts

- Strict ES5: `var`, `function`; no `let/const`, `=>`, template strings, `Promise`,
  `async/await`, `setTimeout`. The server warns when it sees them.
- **Print to serial with `serial.println(...)`.** Bruce 1.17 runs MicroQuickJS: there
  is no global `println` (it raises `ReferenceError`), and `console.log` goes to the
  UART, not USB serial. Verified on a live device and in `mqjs_stdlib.c` of tag 1.17.
  The server warns when it sees a bare `println(`.
- End the script with `serial.println("__DONE__");`. Then `run_js_*` returns the output
  at once instead of waiting for the timeout. Set your own marker with `wait_for`;
  `wait_for=""` means "return after 2 s of silence".
- The script runs in a separate Bruce task. If it is long, `run_js_*` returns what has
  arrived so far and `read_output` reads the rest. Stop it with `stop_js`.
- `run_js_buffer` runs the code with `/scripts` as the current folder (as in Bruce 1.17).

## Bruce 1.17 serial limits

- `read_file` reads at most **4096 bytes** (`SAFE_STACK_BUFFER_SIZE`). The server checks
  the size first: for a larger file Bruce would show a "File is too big" dialog on the
  screen and wait for a key press. For large and binary files use Files → Mass Storage.
- `write_file` is text only. Bruce appends `\n` to every line, including the last. A
  line that is exactly `EOF` ends the transfer, so the server rejects it. An empty
  file cannot be written.
- Almost any command except `nav` and `options` returns the device to the main menu
  (this is how Bruce works). Browse menus with `nav` and `select_menu`.
- After a key press `nav` waits 0.3 s and re-reads the menu: Bruce prints the item list
  before redrawing, so it still shows the old selection.
- Right after a JS script ends, Bruce spends a couple of seconds closing the
  interpreter; a command sent at that moment may get no reply within 5 s. Just repeat it.
- Paths with spaces are passed in quotes (SimpleCLI). Verified on the emulator only.
- Serial is unavailable while Mass Storage is on.

## First check on the device

1. Close anything that holds the port. Power on the T-Embed, main menu on screen.
2. Call `bruce_status`. Expected: `info` output with the version.
   In version 0.1.0 the device rebooted when the port was opened (DTR dropped before
   RTS). Now DTR stays asserted and the first command is retried after boot if needed.
3. Call `list_dir /`. Then create `/mcp/test.txt` with the text `hello` and read it back.
4. Run via `run_js_buffer`: `serial.println("hi"); serial.println("__DONE__");`.
5. Call `get_menu`, then `nav next` twice.

If something is wrong, keep the error text from the tool: it contains a piece of the raw reply.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "Device not found" | data cable, `ls /dev/cu.usbmodem*`; after Mass Storage press RST and do not enter it |
| "Cannot open ... Resource busy" | close `screen`/`tio`/Arduino IDE; in Terminal run `lsof /dev/cu.usbmodem*` |
| Device reboots on connect | the server waits for boot and retries the first command; if that gets in the way, try `BRUCE_DTR=0` |
| "No response to ... within N s" | a dialog is open or a script is running: `nav esc` or `stop_js`, then retry |
| Truncated write of a large file | slow down sending: `BruceLink(chunk_delay=0.02)` in code |
| Tools not visible in the client | check the JSON, absolute paths, `which uv`, and the client's MCP log |

## Development and tests

```bash
uv sync --extra test
uv run pytest -q
```

`tests/fake_bruce.py` emulates the Bruce 1.17 serial CLI on a pseudo-terminal
(`COMMAND:` echo, CRLF, `# ` prompt, line intake until `EOF`, asynchronous JS output).
`tests/test_mcp_stdio.py` starts the server as a subprocess and calls the tools
through an MCP client. The code is compatible with MCP Python SDK 1.x (`FastMCP`)
and 2.x (`MCPServer`); the tests pass on both.

## Code layout

- `bruce_mcp/link.py`: port, command sending, waiting for `# `, EOF protocol, JS output collection.
- `bruce_mcp/safety.py`: path normalization, policy, command classifier, ES5 hints.
- `bruce_mcp/parsing.py`: parsing of `ls`, `storage stat`, `options`, `optionsJSON`.
- `bruce_mcp/server.py`: tool logic (`BruceTools`) and MCP registration.
