"""MCP server: drive a Bruce 1.17 device over USB serial.

Run:  bruce-mcp            (stdio transport, for Claude Desktop / Claude Code)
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
                f"Нет ответа на `{cmd}` за {timeout} с. Устройство занято (открыт диалог, "
                "идёт скрипт?) или порт не тот. Получено: " + res.output[-300:]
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
                raise BruceError(f"Папка {path} не найдена (или SD не смонтирована)")
            if not st["dir"]:
                raise BruceError(f"{path} это файл, а не папка")
        return {"path": path, "entries": entries}

    def stat(self, path: str) -> dict:
        path = normalize_path(path)
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} не найден")
        return {"path": path, **st}

    def read_file(self, path: str) -> dict:
        path = normalize_path(path)
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} не найден")
        if st["dir"]:
            raise BruceError(f"{path} это папка, используй list_dir")
        if st["size"] > MAX_CAT:
            # Bruce would show a blocking "File is too big" dialog on screen.
            raise BruceError(
                f"{path}: {st['size']} байт, а serial `cat` в Bruce 1.17 читает только до {MAX_CAT}. "
                "Большие файлы: Files → Mass Storage или WebUI."
            )
        if st["size"] == 0:
            return {"path": path, "size": 0, "content": ""}
        body, ok = self.link.command_bytes(f"cat {quote_arg(path)}", timeout=10)
        if not ok:
            raise BruceError(f"Не дождался конца вывода `cat {path}`")
        if body.endswith(b"\r\n"):
            body = body[:-2]
        elif body.endswith(b"\n"):
            body = body[:-1]
        text = body.decode("utf-8", errors="replace")
        result: dict[str, Any] = {"path": path, "size": st["size"], "content": text}
        if len(body) != st["size"]:
            result["warning"] = (
                f"Получено {len(body)} байт, а размер файла {st['size']}: возможна примесь логов "
                "или бинарные данные."
            )
        if "�" in text:
            result["warning"] = "Файл похож на бинарный: serial-канал отдаёт только текст."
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
            raise BruceError("Пустой файл записать нельзя: Bruce 1.17 игнорирует пустой ввод.")
        if "\x00" in content:
            raise BruceError("Только текст: нулевые байты по serial не передать.")
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE:
            raise BruceError(f"Слишком большой файл ({len(data)} байт), предел {MAX_WRITE}.")
        lines = content.split("\n")
        if content.endswith("\n"):
            lines = lines[:-1]
        if any(line.rstrip("\r") == "EOF" for line in lines):
            raise BruceError("В файле есть строка `EOF`: Bruce воспримет её как конец передачи.")

        st = self._stat(path)
        if st is not None:
            if st["dir"]:
                raise BruceError(f"{path} это папка")
            if not overwrite:
                raise BruceError(f"{path} уже существует ({st['size']} байт). Передай overwrite=true.")

        expected = data if content.endswith("\n") else data + b"\n"
        size_hint = len(expected) + len(lines) + 64
        res = self.link.command_with_payload(
            f"storage write {quote_arg(path)} {size_hint}", lines, timeout=30 + len(data) / 2000
        )
        if "File written" not in res.output:
            raise BruceError("Bruce не подтвердил запись. Ответ: " + res.output.strip()[-300:])

        after = self._stat(path)
        result: dict[str, Any] = {"path": path, "bytes": len(expected), "verified": False}
        if not content.endswith("\n"):
            result["note"] = "Bruce добавляет перевод строки в конец каждой строки, в том числе последней."
        if after is None or after["size"] != len(expected):
            result["warning"] = (
                f"Размер после записи {after and after['size']} не совпал с ожидаемым {len(expected)}."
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
                result["warning"] = "Содержимое после чтения не совпало с отправленным."
        else:
            result["verified"] = True
            result["note"] = (result.get("note", "") + " Проверен только размер (файл больше 4 КБ).").strip()
        return result

    def make_dir(self, path: str, allow_outside_roots: bool = False) -> dict:
        path = normalize_path(path)
        self.policy.check_write(path, allow_outside_roots, what="Создание папки")
        out = self._cmd(f"mkdir {quote_arg(path)}")
        if "Directory created" in out:
            return {"path": path, "created": True}
        if "already exists" in out:
            return {"path": path, "created": False, "note": "уже существует"}
        raise BruceError("Не удалось создать папку: " + out.strip())

    def delete(self, path: str, confirm: str = "") -> dict:
        path = normalize_path(path)
        if path == "/":
            raise PolicyError("Корень удалять нельзя.")
        self.policy.check_destructive("Удаление", confirm, f"DELETE {path}")
        st = self._stat(path)
        if st is None:
            raise BruceError(f"{path} не найден")
        cmd = "rmdir" if st["dir"] else "rm"
        out = self._cmd(f"{cmd} {quote_arg(path)}")
        ok = "removed" in out
        if not ok:
            raise BruceError(f"Bruce не удалил {path}: {out.strip()} (папка должна быть пустой)")
        return {"path": path, "deleted": True}

    def _js_preflight(self, code: str | None) -> list[str]:
        warnings: list[str] = []
        if code is None:
            if not self.policy.allow_tx:
                warnings.append("Скрипт больше 4 КБ: не проверен на передачу (transmit/badusb).")
            return warnings
        if _BARE_PRINTLN.search(code):
            warnings.append(
                "В Bruce 1.17 нет глобальной println (ReferenceError). Для вывода в serial "
                "используй serial.println(...)."
            )
        es = es5_warnings(code)
        if es:
            warnings.append("Похоже на не-ES5: " + ", ".join(es) + ". Bruce может не запустить скрипт.")
        if js_uses_tx(code) and not self.policy.allow_tx:
            raise PolicyError(
                "Скрипт передаёт в эфир/по USB (transmit/badusb). Это разрешено только при "
                "BRUCE_MCP_ALLOW_TX=1 и только на своём железе."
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
                    f"Маркер {wait_for!r} не пришёл за {timeout} с. Скрипт, возможно, ещё работает: "
                    "read_output чтобы дочитать, stop_js чтобы остановить."
                )
        return result

    def run_js_file(self, path: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        self.policy.require_not_readonly("Запуск JS")
        path = normalize_path(path)
        st = self._stat(path)
        if st is None or st["dir"]:
            raise BruceError(f"Скрипт {path} не найден на SD")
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
        self.policy.require_not_readonly("Запуск JS")
        if not code.strip():
            raise BruceError("Пустой код")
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
        self.policy.require_not_readonly("Нажатие кнопок")
        b = button.strip().lower()
        if b == "select":
            b = "sel"
        if b not in NAV_BUTTONS:
            raise BruceError(f"Кнопка {button!r} неизвестна. Можно: {', '.join(NAV_BUTTONS)}")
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
        self.policy.require_not_readonly("Выбор пункта меню")
        out = self._cmd(f"options {int(index)}")
        if "Selected option" not in out:
            raise BruceError("Пункт не выбран: " + out.strip()[-300:])
        return {"selected": int(index), "output": out.strip()}

    def raw_command(self, command: str, timeout: float = 5.0, confirm: str = "") -> dict:
        command = command.strip()
        if not command:
            raise BruceError("Пустая команда")
        v = classify_command(command)
        if v.kind == FORBIDDEN:
            raise PolicyError(f"`{command}` запрещена: {v.reason}.")
        if v.kind == USE_TOOL:
            raise PolicyError(f"`{command}` через raw_command нельзя: {v.reason}.")
        if v.kind == TX and not self.policy.allow_tx:
            raise PolicyError(
                f"`{command}`: {v.reason}. Передача разрешена только при BRUCE_MCP_ALLOW_TX=1 "
                "и только на своём железе."
            )
        if v.kind == DESTRUCTIVE:
            self.policy.check_destructive(f"`{command}` ({v.reason})", confirm, f"RUN {command}")
        elif self.policy.readonly and not _readonly_ok(command):
            raise PolicyError("Сервер в режиме только чтение: разрешены только команды чтения.")
        res = self.link.command(command, timeout=float(timeout))
        out: dict[str, Any] = {"command": command, "output": res.output.strip("\n")}
        if not res.prompt_seen:
            out["note"] = "Приглашение `# ` не пришло до таймаута: вывод может быть неполным."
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
Управление LilyGo T-Embed CC1101 Plus с прошивкой Bruce 1.17 по USB-serial.
Правила: скрипты только ES5 (var, function; без let/const/=>/Promise).
Bruce 1.17 работает на MicroQuickJS: глобальной println нет, console.log в USB-serial
не попадает. Печатай в serial через serial.println("...") (или require("serial")).
В конце скрипта печатай serial.println("__DONE__"), чтобы run_js_* знал, что он закончил.
read_file читает только текст до 4 КБ. Удаление, запись вне разрешённых папок и
передача (IR/Sub-GHz/BadUSB) выключены, пока владелец не включит их в конфиге.
Опасные операции требуют confirm и явного согласия владельца в чате; не подбирай
confirm сам без его согласия. Глушилки запрещены всегда.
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
        """Порт, режим защиты и вывод `info` устройства. Начинай с этого."""
        return t(tools.status)()

    @mcp.tool(annotations=ro)
    def list_ports() -> dict:
        """Serial-порты, похожие на Bruce (VID Espressif 0x303A или /dev/cu.usbmodem*)."""
        return t(tools.list_ports)()

    @mcp.tool(annotations=ro)
    def list_dir(path: str = "/") -> dict:
        """Содержимое папки на SD: [{name, dir, size}]."""
        return t(tools.list_dir)(path)

    @mcp.tool(annotations=ro)
    def stat(path: str) -> dict:
        """Размер, тип и время изменения файла или папки на SD."""
        return t(tools.stat)(path)

    @mcp.tool(annotations=ro)
    def read_file(path: str) -> dict:
        """Прочитать текстовый файл с SD (Bruce 1.17 по serial отдаёт не больше 4096 байт)."""
        return t(tools.read_file)(path)

    @mcp.tool(annotations=rw)
    def write_file(path: str, content: str, overwrite: bool = False, allow_outside_roots: bool = False) -> dict:
        """Записать текстовый файл на SD (только текст, без строки `EOF`).

        По умолчанию только в разрешённые папки (BRUCE_WRITE_ROOTS) и без перезаписи.
        Существующий файл перезаписывается только с overwrite=true.
        """
        return t(tools.write_file)(path, content, overwrite, allow_outside_roots)

    @mcp.tool(annotations=rw)
    def make_dir(path: str, allow_outside_roots: bool = False) -> dict:
        """Создать папку на SD (в разрешённых папках)."""
        return t(tools.make_dir)(path, allow_outside_roots)

    @mcp.tool(annotations=danger)
    def delete(path: str, confirm: str = "") -> dict:
        """Удалить файл или пустую папку. Нужны BRUCE_MCP_ALLOW_DESTRUCTIVE=1 и confirm="DELETE <path>".

        Спроси владельца перед вызовом.
        """
        return t(tools.delete)(path, confirm)

    @mcp.tool(annotations=rw)
    def run_js_file(path: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        """Запустить JS-скрипт с SD и собрать его serial.println() до маркера wait_for или таймаута.

        wait_for="" значит ждать 2 с тишины.
        """
        return t(tools.run_js_file)(path, wait_for, timeout)

    @mcp.tool(annotations=rw)
    def run_js_buffer(code: str, wait_for: str = "__DONE__", timeout: float = 30.0) -> dict:
        """Запустить ES5-код без записи на SD (js run_from_buffer) и собрать вывод.

        Печать в serial: serial.println(...). Добавь в конец serial.println("__DONE__").
        """
        return t(tools.run_js_buffer)(code, wait_for, timeout)

    @mcp.tool(annotations=rw)
    def stop_js() -> dict:
        """Остановить работающий JS-скрипт (js exit)."""
        return t(tools.stop_js)()

    @mcp.tool(annotations=ro)
    def read_output(seconds: float = 3.0, until: str = "") -> dict:
        """Дочитать фоновый вывод из serial (например, долгого скрипта)."""
        return t(tools.read_output)(seconds, until)

    @mcp.tool(annotations=rw)
    def nav(button: str, times: int = 1, hold_ms: int = 1) -> dict:
        """Нажать кнопку: next, prev, up, down, sel, esc, nextpage, prevpage. Возвращает меню после нажатия."""
        return t(tools.nav)(button, times, hold_ms)

    @mcp.tool(annotations=ro)
    def get_menu() -> dict:
        """Текущее меню на экране: заголовок, пункты и выделенный пункт (optionsJSON)."""
        return t(tools.get_menu)()

    @mcp.tool(annotations=rw)
    def select_menu(index: int) -> dict:
        """Выбрать пункт текущего меню по номеру n из get_menu."""
        return t(tools.select_menu)(index)

    @mcp.tool(annotations=danger)
    def raw_command(command: str, timeout: float = 5.0, confirm: str = "") -> dict:
        """Любая команда serial CLI Bruce (help, info, loader list, ir rx ...).

        Передача (tx, badusb, запись меток) требует BRUCE_MCP_ALLOW_TX=1.
        Удаление, factory_reset, format, изменение settings требуют
        BRUCE_MCP_ALLOW_DESTRUCTIVE=1 и confirm="RUN <command>". Глушилки запрещены.
        Почти любая команда, кроме nav/options, возвращает устройство в главное меню.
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
