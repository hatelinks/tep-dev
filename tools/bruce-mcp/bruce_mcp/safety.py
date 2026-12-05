"""Guard rails: paths, command classification, ES5 hints.

Policy (see README):
* Writes go only into BRUCE_WRITE_ROOTS (default /scripts, /BruceJS, /infrared, /claude).
  Writing elsewhere needs allow_outside_roots=True AND BRUCE_MCP_ALLOW_DESTRUCTIVE=1.
* Delete / rmdir / factory_reset / format need BRUCE_MCP_ALLOW_DESTRUCTIVE=1
  AND a confirm string that repeats the operation.
* Radio/IR/USB transmit commands need BRUCE_MCP_ALLOW_TX=1 (yellow zone:
  only your own hardware).
* Jammers are never allowed (red zone in Switzerland).
* BRUCE_MCP_READONLY=1 disables every write, script run and button press.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field


class PolicyError(PermissionError):
    pass


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Policy:
    write_roots: list[str] = field(default_factory=lambda: ["/scripts", "/BruceJS", "/infrared", "/claude"])
    readonly: bool = False
    allow_destructive: bool = False
    allow_tx: bool = False

    @classmethod
    def from_env(cls) -> "Policy":
        roots_env = os.environ.get("BRUCE_WRITE_ROOTS")
        p = cls(
            readonly=_env_flag("BRUCE_MCP_READONLY"),
            allow_destructive=_env_flag("BRUCE_MCP_ALLOW_DESTRUCTIVE"),
            allow_tx=_env_flag("BRUCE_MCP_ALLOW_TX"),
        )
        if roots_env is not None:
            p.write_roots = [normalize_path(r) for r in roots_env.split(",") if r.strip()]
        return p

    def describe(self) -> dict:
        return {
            "write_roots": self.write_roots,
            "readonly": self.readonly,
            "allow_destructive": self.allow_destructive,
            "allow_tx": self.allow_tx,
        }

    # ---------------------------------------------------------------- checks
    def require_not_readonly(self, what: str) -> None:
        if self.readonly:
            raise PolicyError(f"{what}: сервер запущен в режиме только чтение (BRUCE_MCP_READONLY=1).")

    def in_roots(self, path: str) -> bool:
        for root in self.write_roots:
            if root == "/" or path == root or path.startswith(root.rstrip("/") + "/"):
                return True
        return False

    def check_write(self, path: str, allow_outside_roots: bool, what: str = "Запись") -> None:
        self.require_not_readonly(what)
        if self.in_roots(path):
            return
        if not allow_outside_roots:
            raise PolicyError(
                f"{what} в {path} запрещена: путь вне разрешённых папок {self.write_roots}. "
                "Положи файл в разрешённую папку или передай allow_outside_roots=true "
                "(нужен также BRUCE_MCP_ALLOW_DESTRUCTIVE=1)."
            )
        if not self.allow_destructive:
            raise PolicyError(
                f"{what} вне разрешённых папок требует запуска сервера с BRUCE_MCP_ALLOW_DESTRUCTIVE=1."
            )

    def check_destructive(self, what: str, confirm: str, expected: str) -> None:
        self.require_not_readonly(what)
        if not self.allow_destructive:
            raise PolicyError(
                f"{what}: опасная операция выключена. Запусти сервер с BRUCE_MCP_ALLOW_DESTRUCTIVE=1."
            )
        if confirm.strip() != expected:
            raise PolicyError(
                f"{what}: нужно подтверждение. Передай confirm=\"{expected}\" "
                "(только после явного согласия владельца)."
            )


# --------------------------------------------------------------------- paths
_BAD_PATH_CHARS = re.compile(r"[\x00-\x1f\"]")


def normalize_path(path: str) -> str:
    """Absolute, normalised SD path. Rejects `..`, quotes and control chars."""
    if path is None or not str(path).strip():
        raise PolicyError("Пустой путь")
    p = str(path).strip().replace("\\", "/")
    if _BAD_PATH_CHARS.search(p):
        raise PolicyError(f"Недопустимые символы в пути: {path!r}")
    if any(part == ".." for part in p.split("/")):
        raise PolicyError(f"`..` в пути запрещено: {path!r}")
    if not p.startswith("/"):
        p = "/" + p
    p = posixpath.normpath(p)
    if p.startswith("//"):
        p = "/" + p.lstrip("/")
    return p


# ------------------------------------------------------- command classifier
SAFE = "safe"
TX = "tx"
DESTRUCTIVE = "destructive"
FORBIDDEN = "forbidden"
USE_TOOL = "use_tool"


@dataclass
class Verdict:
    kind: str
    reason: str = ""


# Order matters: first match wins. Patterns are matched against the
# lower-cased, whitespace-collapsed command line.
_RULES: list[tuple[str, str, str]] = [
    # red zone: never
    (r"\bjam", FORBIDDEN, "глушилки запрещены в Швейцарии (красная зона)"),
    # protocol commands that would desync the bridge
    (r"^storage (write|ymodem)\b", USE_TOOL, "используй инструмент write_file (протокол с EOF)"),
    (r"^(js|run|interpret|interpreter) run_from_buffer\b", USE_TOOL, "используй run_js_buffer"),
    (r"^(js|run|interpret|interpreter) exit$", SAFE, ""),
    (r"^(js|run|interpret|interpreter)\b", USE_TOOL,
     "запуск JS только через run_js_file (там проверка на передачу)"),
    # destructive
    (r"^factory_reset\b", DESTRUCTIVE, "сброс к заводским настройкам"),
    (r"\bformat\b", DESTRUCTIVE, "форматирование"),
    (r"^(rm|del|rmdir)\b", DESTRUCTIVE, "удаление"),
    (r"^storage (remove|rmdir)\b", DESTRUCTIVE, "удаление"),
    (r"^settings \S+ \S", DESTRUCTIVE, "изменение настроек"),
    (r"^(rfid|nfc) (erase|write|clone)\b", TX, "запись/клон метки"),
    (r"^(rfid|nfc) (emulate|emul)", TX, "эмуляция метки"),
    # transmit (yellow zone)
    (r"^(subghz|rf) (tx|txp|tx_from_file|tx_raw)\b", TX, "передача Sub-GHz"),
    (r"^ir (tx|tx_raw|tx_from_file)\b", TX, "передача ИК"),
    (r"^(bu|badusb)\b", TX, "BadUSB"),
    (r"\bdeauth", TX, "Wi-Fi deauth"),
    (r"^(webui)\b", SAFE, ""),
    (r"^(reboot|poweroff|sleep)\b", SAFE, ""),
]


def classify_command(cmd: str) -> Verdict:
    line = " ".join(cmd.strip().lower().split())
    for pattern, kind, reason in _RULES:
        if re.search(pattern, line):
            return Verdict(kind, reason)
    return Verdict(SAFE)


# ------------------------------------------------------------ JS heuristics
_ES6_HINTS = [
    (re.compile(r"=>"), "arrow-функции (=>)"),
    (re.compile(r"\blet\s"), "let"),
    (re.compile(r"\bconst\s"), "const"),
    (re.compile(r"`"), "шаблонные строки (`)"),
    (re.compile(r"\b(async|await)\b"), "async/await"),
    (re.compile(r"\bPromise\b"), "Promise"),
    (re.compile(r"\bsetTimeout\b"), "setTimeout"),
    (re.compile(r"\bclass\s+\w"), "class"),
    (re.compile(r"Object\.entries"), "Object.entries"),
]

_TX_JS = re.compile(r"transmit|badusb|\.emulate", re.IGNORECASE)


def es5_warnings(code: str) -> list[str]:
    stripped = re.sub(r"//[^\n]*", "", code)
    stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.S)
    return [name for rx, name in _ES6_HINTS if rx.search(stripped)]


def js_uses_tx(code: str) -> bool:
    return bool(_TX_JS.search(code))
