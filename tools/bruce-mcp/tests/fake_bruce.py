"""A fake Bruce 1.17 serial CLI on a pseudo-terminal, for tests without hardware.

It mimics what the real firmware prints (see serialcmds.cpp, storage_commands.cpp,
util_commands.cpp, interpreter_commands.cpp at tag 1.17): `COMMAND: <line>` echo,
command output with CRLF line endings, then the prompt `# `.
"""

from __future__ import annotations

import os
import re
import select
import threading
import time
import tty


class FakeBruce:
    def __init__(self) -> None:
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        tty.setraw(self.master)
        self.port = os.ttyname(self.slave)
        self.files: dict[str, bytes] = {"/scripts/hello.js": b'serial.println("hi");\nserial.println("__DONE__");\n'}
        self.dirs: set[str] = {"/", "/scripts"}
        self.commands: list[str] = []
        self.menu = ("Main Menu", ["WiFi", "BLE", "RF", "RFID", "IR", "Files"], 0)
        self._buf = b""
        self.booting_until = 0.0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def reboot(self, seconds: float) -> None:
        """Simulate the reset that happens when macOS opens the port."""
        self.booting_until = time.monotonic() + seconds
        self.println("ESP-ROM:esp32s3-20210327")
        self.println("rst:0x15 (USB_UART_CHIP_RESET),boot:0x2b (SPI_FAST_FLASH_BOOT)")

    # --------------------------------------------------------------- io
    def close(self) -> None:
        self._stop.set()
        self._t.join(timeout=2)
        os.close(self.master)
        os.close(self.slave)

    def out(self, s: str | bytes) -> None:
        if isinstance(s, str):
            s = s.encode()
        os.write(self.master, s)

    def println(self, s: str = "") -> None:
        self.out(s + "\r\n")

    def _fill(self, timeout: float) -> bool:
        r, _, _ = select.select([self.master], [], [], timeout)
        if r:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                return False
            self._buf += data
            return True
        return False

    def read_line(self, timeout: float) -> str | None:
        """Stream.readStringUntil('\\n') with a timeout (keeps '\\r')."""
        end = time.monotonic() + timeout
        while b"\n" not in self._buf:
            left = end - time.monotonic()
            if left <= 0 or self._stop.is_set():
                return None
            self._fill(min(left, 0.05))
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("utf-8", errors="replace")

    def _run(self) -> None:
        while not self._stop.is_set():
            line = self.read_line(0.1)
            if line is None:
                continue
            if time.monotonic() < self.booting_until:
                self.println("[  830][E][vfs_api.cpp:24] open(): does not start with /")
                continue  # still booting: the CLI task is not up yet
            self.commands.append(line)
            self.println("COMMAND: " + line)
            after = self.handle(line.strip())
            self.out("# ")
            if after:
                after()

    # ------------------------------------------------------- payload read
    def read_payload(self, limit: int) -> str:
        self.println("Reading input data from serial buffer until EOF")
        buf = ""
        last = time.monotonic()
        while True:
            line = self.read_line(0.05)
            if line is None:
                if time.monotonic() - last > 5:
                    break
                continue
            last = time.monotonic()
            if line == "EOF":
                break
            if len(buf) + len(line) + 2 > limit:
                break
            buf += line + "\n"
        return buf

    # ------------------------------------------------------------ commands
    def handle(self, line: str):  # noqa: C901 - it's a fake CLI
        args = _split(line)
        if not args:
            return None
        c = args[0]
        if c == "storage" and len(args) > 1:
            c, args = "storage " + args[1], args[1:]
        p = _abs(args[1]) if len(args) > 1 else ""

        if c in ("info",):
            self.println("Bruce Version: 1.17 (fake)")
            self.println("Board: lilygo-t-embed-cc1101")
        elif c in ("ls", "storage list"):
            if p not in self.dirs:
                return None
            names = set()
            for d in self.dirs:
                if d != p and os.path.dirname(d) == p:
                    names.add((os.path.basename(d), None))
            for f, data in self.files.items():
                if os.path.dirname(f) == p:
                    names.add((os.path.basename(f), len(data)))
            for name, size in sorted(names, key=lambda x: x[0]):
                self.println(f"{name}\t<DIR>" if size is None else f"{name}\t{size}")
        elif c == "storage stat":
            if p in self.dirs:
                self.println("File: " + p)
                self.out("Size: 0\t\tdirectory\r\n")
                self.println("Modify: 1700000000")
            elif p in self.files:
                self.println("File: " + p)
                self.out(f"Size: {len(self.files[p])}\t\tregular file\r\n")
                self.println("Modify: 1700000000")
        elif c in ("cat", "type", "storage read"):
            if p in self.files:
                data = self.files[p]
                self.out((b"" if len(data) > 4096 else data) + b"\r\n")
        elif c == "storage write":
            size = int(args[2]) if len(args) > 2 else 0
            size = max(size, 4096) + 2
            txt = self.read_payload(size)
            if txt:
                self.files[p] = txt.encode()
                self.dirs.add(os.path.dirname(p))
                self.println("File written: " + p)
        elif c in ("mkdir", "md", "storage mkdir"):
            if p in self.dirs:
                self.println("Directory already exists")
            else:
                self.dirs.add(p)
                self.println("Directory created")
        elif c in ("rm", "del", "storage remove"):
            if p in self.files:
                del self.files[p]
                self.println("File removed")
            else:
                self.println("File does not exist")
        elif c in ("rmdir", "storage rmdir"):
            if p in self.dirs:
                self.dirs.discard(p)
                self.println("Directory removed")
            else:
                self.println("Directory does not exist")
        elif c in ("js", "run"):
            sub = args[1] if len(args) > 1 else ""
            if sub == "exit":
                return None
            if sub == "run_from_buffer":
                size = int(args[2]) if len(args) > 2 else 0
                code = self.read_payload(size + 2)
                return self._script(code)
            path = _abs(args[2] if sub == "run_from_file" else sub)
            code = self.files.get(path, b"").decode()
            return self._script(code)
        elif c in ("nav", "navigate"):
            title, opts, cur = self.menu
            b = args[1] if len(args) > 1 else ""
            if b == "next":
                cur = (cur + 1) % len(opts)
                self.println("Next Pressed")
            elif b == "prev":
                cur = (cur - 1) % len(opts)
                self.println("Prev Pressed")
            elif b in ("sel", "select"):
                self.println("Select Pressed")
                title, opts, cur = opts[cur], ["Sub A", "Sub B"], 0
            elif b == "esc":
                self.println("Esc Pressed")
                title, opts, cur = "Main Menu", ["WiFi", "BLE", "RF", "RFID", "IR", "Files"], 0
            else:
                self.println('Unknown command, use: \n"nav Next"')
                return None
            self.menu = (title, opts, cur)
            self.out("and Released after 12ms")
            self._options_list()
        elif c in ("options", "option"):
            n = int(args[1]) if len(args) > 1 and args[1].lstrip("-").isdigit() else -1
            title, opts, cur = self.menu
            if 0 <= n < len(opts):
                self.println(f"Selected option {n}: {opts[n]}")
            self._options_list()
        elif c == "optionsJSON":
            title, opts, cur = self.menu
            items = ",".join('{"n":%d,"label":"%s"}' % (i, o) for i, o in enumerate(opts))
            self.println(
                '{"width":320, "height":170,"menu":"main_menu","menu_title":"%s", "options":[%s], "active":%d}'
                % (title, items, cur)
            )
        elif c == "help":
            self.println("Available commands: ...")
        else:
            self.println(f'ERROR: Command not found "{line}"')
        return None

    def _options_list(self) -> None:
        title, opts, cur = self.menu
        self.println("")
        self.println("Actual Menu: " + title)
        self.println("Options available: ")
        for i, o in enumerate(opts):
            self.println((">" if i == cur else " ") + f"{i} - {o}")

    def _script(self, code: str):
        # Bruce 1.17 = MicroQuickJS: only serial.println reaches USB serial,
        # a bare println() is a ReferenceError.
        calls = re.findall(r'((?:serial\.)?)println\("([^"]*)"\)', code)

        def run() -> None:
            time.sleep(0.05)  # script task starts a bit after the prompt
            for prefix, m in calls:
                if not prefix:
                    self.println("ReferenceError: variable 'println' is not defined")
                    return
                self.println(m)
                time.sleep(0.02)

        return run


def _split(line: str) -> list[str]:
    return [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', line)]


def _abs(p: str) -> str:
    p = p.strip()
    return p if p.startswith("/") else "/" + p
