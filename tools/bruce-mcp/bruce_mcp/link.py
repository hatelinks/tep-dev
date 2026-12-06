"""Low-level serial link to the Bruce CLI.

Protocol facts (Bruce 1.17, src/core/serialcmds.cpp and serial_commands/*):

* The CLI reads one line per command (``readStringUntil('\\n')``).
* For every line it prints ``COMMAND: <line>``, then the command output,
  then the prompt ``"# "`` (no newline after it).
* ``storage write`` and ``js run_from_buffer`` print
  ``Reading input data from serial buffer until EOF`` and then read lines
  until a line that is exactly ``EOF`` or 5 s of silence.
* JS scripts run in their own task: the prompt comes right away, the
  script's ``serial.println()`` output arrives later.
"""

from __future__ import annotations

import glob
import os
import threading
import time
from dataclasses import dataclass

import serial
from serial.tools import list_ports

PROMPT = b"# "
ECHO_PREFIX = b"COMMAND: "
PAYLOAD_READY = b"Reading input data from serial buffer until EOF"
ESPRESSIF_VID = 0x303A


class BruceError(RuntimeError):
    """Any failure talking to the device, with a human-readable message."""


@dataclass
class CommandResult:
    command: str
    output: str          # text printed by the command (echo and prompt removed)
    prompt_seen: bool    # False means we stopped on timeout
    raw: bytes           # everything that was read, for debugging
    after_prompt: bytes = b""  # async output that arrived after the prompt (JS)


def find_ports() -> list[str]:
    """Candidate serial ports for a Bruce device, best first."""
    found: list[str] = []
    for p in list_ports.comports():
        if p.vid == ESPRESSIF_VID:
            dev = p.device
            # On macOS prefer the call-out device (cu.*) over tty.*
            if dev.startswith("/dev/tty.") and os.path.exists(dev.replace("/dev/tty.", "/dev/cu.", 1)):
                dev = dev.replace("/dev/tty.", "/dev/cu.", 1)
            if dev not in found:
                found.append(dev)
    for dev in sorted(glob.glob("/dev/cu.usbmodem*")):
        if dev not in found:
            found.append(dev)
    return found


def quote_arg(arg: str) -> str:
    """Quote an argument for SimpleCLI if it has spaces."""
    if any(c in arg for c in "\r\n\"\x00"):
        raise BruceError(f"Invalid characters in argument: {arg!r}")
    return f'"{arg}"' if " " in arg or "\t" in arg else arg


class BruceLink:
    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 115200,
        settle: float = 0.25,
        chunk_size: int = 64,
        chunk_delay: float = 0.005,
        dtr: bool = True,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.settle = settle
        self.chunk_size = chunk_size
        self.chunk_delay = chunk_delay
        self.dtr = dtr
        self._ser: serial.Serial | None = None
        self._opened_at = 0.0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ port
    @property
    def connected_port(self) -> str | None:
        return self._ser.port if self._ser and self._ser.is_open else None

    def _resolve_port(self) -> str:
        if self.port:
            return self.port
        ports = find_ports()
        if not ports:
            raise BruceError(
                "Device not found. Connect the T-Embed over USB (data cable), "
                "close screen/Arduino Monitor and check `ls /dev/cu.usbmodem*`. "
                "You can set the port explicitly: BRUCE_PORT=/dev/cu.usbmodemXXXX."
            )
        if len(ports) > 1:
            raise BruceError(
                "Several ports found: " + ", ".join(ports) + ". Set the right one in BRUCE_PORT."
            )
        return ports[0]

    def open(self) -> None:
        with self._lock:
            if self._ser and self._ser.is_open:
                return
            port = self._resolve_port()
            s = serial.Serial()
            s.port = port
            s.baudrate = self.baudrate
            s.timeout = 0.05
            s.write_timeout = 3
            s.rtscts = False
            s.dsrdtr = False
            # ESP32-S3 USB-Serial-JTAG resets the chip in the state DTR=0, RTS=1.
            # macOS raises both lines on open and pyserial then sets DTR before RTS,
            # so DTR=False would pass through exactly that state (a reboot was seen
            # on a real T-Embed). Keep DTR high and drop only RTS (BRUCE_DTR=0 to undo).
            s.dtr = self.dtr
            s.rts = False
            try:
                s.open()
            except (serial.SerialException, OSError) as e:
                raise BruceError(
                    f"Cannot open {port}: {e}. The port is held by another program "
                    "(screen, Arduino IDE, tio) or the device is in Mass Storage mode."
                ) from e
            self._ser = s
            self._opened_at = time.monotonic()
            # On macOS opening the port can reset the ESP32-S3 (seen on a real
            # T-Embed): wait until the boot log goes quiet before the first command.
            self._drain(quiet=0.8, max_time=8.0)

    def close(self) -> None:
        with self._lock:
            if self._ser:
                try:
                    self._ser.close()
                finally:
                    self._ser = None

    def _io(self) -> serial.Serial:
        if not self._ser or not self._ser.is_open:
            self.open()
        assert self._ser is not None
        return self._ser

    # --------------------------------------------------------------- raw io
    def _drain(self, quiet: float = 0.1, max_time: float = 1.0) -> bytes:
        """Throw away pending input (old logs, leftovers of earlier scripts)."""
        ser = self._io()
        junk = bytearray()
        end = time.monotonic() + max_time
        last = time.monotonic()
        while time.monotonic() < end:
            chunk = ser.read(4096)
            if chunk:
                junk += chunk
                last = time.monotonic()
            elif time.monotonic() - last >= quiet:
                break
        return bytes(junk)

    def _write(self, data: bytes) -> None:
        ser = self._io()
        for i in range(0, len(data), self.chunk_size):
            ser.write(data[i : i + self.chunk_size])
            ser.flush()
            if self.chunk_delay:
                time.sleep(self.chunk_delay)

    def _read_until(self, done, timeout: float, buf: bytearray | None = None) -> tuple[bytearray, bool]:
        """Read until done(buf) is true and the line has been quiet for `settle`."""
        ser = self._io()
        buf = bytearray() if buf is None else buf
        end = time.monotonic() + timeout
        last = time.monotonic()
        while time.monotonic() < end:
            chunk = ser.read(4096)
            now = time.monotonic()
            if chunk:
                buf += chunk
                last = now
                continue
            if done(buf) and now - last >= self.settle:
                return buf, True
        return buf, done(buf)

    @staticmethod
    def _after_echo(buf: bytes, cmd: str) -> tuple[bytes, bool]:
        """Return the bytes after the `COMMAND: <cmd>` echo line."""
        marker = ECHO_PREFIX + cmd.encode()
        idx = buf.find(marker)
        if idx < 0:
            idx = buf.find(ECHO_PREFIX)
        if idx < 0:
            return bytes(buf), False
        nl = buf.find(b"\n", idx)
        if nl < 0:
            return b"", True
        return bytes(buf[nl + 1 :]), True

    @staticmethod
    def _has_prompt(buf: bytes, cmd: str, anywhere: bool = False) -> bool:
        body, echoed = BruceLink._after_echo(buf, cmd)
        if not echoed:
            return False
        return PROMPT in body if anywhere else body.endswith(PROMPT)

    def _finish(self, buf: bytes, cmd: str, ok: bool, anywhere: bool) -> CommandResult:
        body, _ = self._after_echo(buf, cmd)
        tail = b""
        if anywhere and PROMPT in body:
            body, tail = body.split(PROMPT, 1)
        else:
            body = self._strip_prompt(body)
        text = _text(body)
        text = text.replace(PAYLOAD_READY.decode() + "\n", "", 1)
        return CommandResult(cmd, text, ok, bytes(buf), tail)

    @staticmethod
    def _strip_prompt(body: bytes) -> bytes:
        return body[: -len(PROMPT)] if body.endswith(PROMPT) else body

    # ------------------------------------------------------------- commands
    def command(self, cmd: str, timeout: float = 5.0, prompt_anywhere: bool = False) -> CommandResult:
        res = self._command_once(cmd, timeout, prompt_anywhere)
        if not res.prompt_seen and time.monotonic() - self._opened_at < 20:
            # Probably the device was still booting after the port opened: retry once.
            with self._lock:
                self._drain(quiet=0.8, max_time=8.0)
            res = self._command_once(cmd, timeout, prompt_anywhere)
        return res

    def _command_once(self, cmd: str, timeout: float, prompt_anywhere: bool) -> CommandResult:
        """Send one CLI line and return its output.

        prompt_anywhere=True is for JS: the script's own output may follow the
        prompt immediately, so we stop at the first prompt and hand the rest
        back in `after_prompt`.
        """
        if "\n" in cmd or "\r" in cmd:
            raise BruceError("The command must be a single line")
        with self._lock:
            try:
                self._drain()
                self._write(cmd.encode() + b"\n")
                buf, ok = self._read_until(lambda b: self._has_prompt(b, cmd, prompt_anywhere), timeout)
            except (serial.SerialException, OSError) as e:
                self.close()
                raise BruceError(f"Lost connection to the device: {e}") from e
            return self._finish(bytes(buf), cmd, ok, prompt_anywhere)

    def command_bytes(self, cmd: str, timeout: float = 5.0) -> tuple[bytes, bool]:
        """Like command() but returns the undecoded body (for `cat`)."""
        res = self.command(cmd, timeout)
        body, _ = self._after_echo(res.raw, cmd)
        return self._strip_prompt(body), res.prompt_seen

    def command_with_payload(
        self, cmd: str, lines: list[str], timeout: float = 15.0, prompt_anywhere: bool = False
    ) -> CommandResult:
        """Commands that read lines until `EOF` (storage write, js run_from_buffer)."""
        for line in lines:
            if line.rstrip("\r") == "EOF":
                raise BruceError("A line equal to `EOF` would end the transfer. Change it.")
        with self._lock:
            try:
                self._drain()
                self._write(cmd.encode() + b"\n")
                buf, ready = self._read_until(lambda b: PAYLOAD_READY in b, timeout=4.0)
                if not ready:
                    raise BruceError(
                        "The device did not enter data-receive mode (no "
                        "'Reading input data...' line). Response: " + _text(bytes(buf))[-300:]
                    )
                payload = "".join(line + "\n" for line in lines) + "EOF\n"
                self._write(payload.encode("utf-8"))
                buf, ok = self._read_until(lambda b: self._has_prompt(b, cmd, prompt_anywhere), timeout, buf)
            except (serial.SerialException, OSError) as e:
                self.close()
                raise BruceError(f"Lost connection to the device: {e}") from e
            return self._finish(bytes(buf), cmd, ok, prompt_anywhere)

    def collect(
        self,
        seconds: float,
        until: str | None = None,
        idle: float | None = None,
        start: bytes = b"",
    ) -> tuple[str, bool]:
        """Collect asynchronous output (JS scripts) for up to `seconds`.

        Stops early when `until` appears, or after `idle` seconds of silence
        (only once at least something was received). Returns (text, marker_found).
        """
        with self._lock:
            ser = self._io()
            buf = bytearray(start)
            marker = until.encode() if until else None
            end = time.monotonic() + seconds
            last = time.monotonic()
            got_any = bool(buf.strip())
            while time.monotonic() < end:
                if marker and marker in buf:
                    break
                chunk = ser.read(4096)
                now = time.monotonic()
                if chunk:
                    buf += chunk
                    last = now
                    got_any = True
                elif idle is not None and got_any and now - last >= idle:
                    break
            found = bool(marker and marker in buf)
            return _text(bytes(buf)), found


def _text(b: bytes) -> str:
    return b.decode("utf-8", errors="replace").replace("\r\n", "\n")
