---
title: bruce-mcp — MCP-сервер для Bruce 1.17 по USB-serial
device: LilyGo T-Embed CC1101 Plus
firmware: Bruce 1.17
status: протестирован на эмуляции serial-порта; на живом устройстве НЕ проверен
tags: [bruce, t-embed, mcp, serial, claude]
---

# bruce-mcp

Локальный MCP-сервер для Mac: Claude управляет T-Embed с Bruce 1.17 по USB-кабелю.
Читает и пишет файлы на SD, запускает JS-скрипты, нажимает кнопки и видит меню.
Wi-Fi, WebUI и Mass Storage не нужны.

> **Статус.** Протокол сверен с исходниками Bruce тега `1.17` (`serialcmds.cpp`,
> `storage_commands.cpp`, `interpreter_commands.cpp`, `util_commands.cpp`).
> Тесты (55 шт.) гоняют настоящий pyserial против эмулятора Bruce на псевдотерминале
> и полный MCP-обмен по stdio. **На живом устройстве не проверено.** Первый запуск
> делай по разделу «Первая проверка».

## Что умеет

| Инструмент | Что делает | Защита |
|---|---|---|
| `bruce_status` | порт, режим защиты, вывод `info` | чтение |
| `list_ports` | порты, похожие на Bruce | чтение |
| `list_dir(path)` | содержимое папки `[{name, dir, size}]` | чтение |
| `stat(path)` | размер, тип, время изменения | чтение |
| `read_file(path)` | текстовый файл **до 4096 байт** | чтение |
| `write_file(path, content, overwrite, allow_outside_roots)` | текстовый файл на SD, с проверкой обратным чтением | только разрешённые папки, без перезаписи по умолчанию |
| `make_dir(path)` | создать папку | только разрешённые папки |
| `delete(path, confirm)` | удалить файл или пустую папку | выключено по умолчанию + подтверждение |
| `run_js_file(path, wait_for, timeout)` | запустить скрипт с SD и собрать его `serial.println()` | блок передачи без флага |
| `run_js_buffer(code, wait_for, timeout)` | запустить код без записи на SD | блок передачи без флага |
| `stop_js` | `js exit` | |
| `read_output(seconds, until)` | дочитать фоновый вывод долгого скрипта | чтение |
| `nav(button, times, hold_ms)` | кнопки `next prev up down sel esc nextpage prevpage` | |
| `get_menu` | текущее меню: заголовок, пункты, выделенный | чтение |
| `select_menu(index)` | выбрать пункт по номеру | |
| `raw_command(command, timeout, confirm)` | любая команда serial CLI | классификатор, см. ниже |

## Установка (macOS)

Нужен Python 3.10+. Системный `python3` на Mac часто 3.9, поэтому проще через `uv`
(он сам скачает нужный Python):

```bash
brew install uv
cd ~/Claude/tep-dev/tools/bruce-mcp     # путь к клону репозитория
uv sync                                 # создаст .venv и поставит mcp + pyserial
uv run python -c "import bruce_mcp.server; print('ok')"   # проверка установки
```

Без uv: `python3.12 -m venv .venv && .venv/bin/pip install -e .`, команда сервера
тогда `.venv/bin/bruce-mcp`.

## Как найти порт устройства

1. Подключи T-Embed кабелем **с данными** (не только зарядным) и включи.
2. В Терминале:
   ```bash
   ls /dev/cu.usbmodem*
   ```
   Должно появиться что-то вроде `/dev/cu.usbmodem1101`. Если пусто: другой кабель
   или порт, устройство выключено, или включён режим Mass Storage.
   **В режиме Mass Storage serial-порта нет.** Нажми RST и дай устройству
   загрузиться в главное меню, не заходя в Mass Storage: порт появится
   (проверено на MacBook Air, `/dev/cu.usbmodem1101`).
3. Сравни списки до и после подключения, если портов несколько.
4. Сервер сам найдёт порт, если он один (по USB VID Espressif `0x303A` или по
   маске `/dev/cu.usbmodem*`). Если портов несколько, задай `BRUCE_PORT`.

Используй `cu.*`, а не `tty.*`. Порт может держать только одна программа: закрой
`screen`, `tio`, Arduino Serial Monitor, вкладку Web Serial перед запуском Claude.

## Подключение к Claude

### Claude Desktop

Файл `~/Library/Application Support/Claude/claude_desktop_config.json`
(Claude → Settings → Developer → Edit Config). Пути абсолютные; путь к `uv` узнай
командой `which uv` (на Apple Silicon обычно `/opt/homebrew/bin/uv`):

```json
{
  "mcpServers": {
    "bruce": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/Users/ИМЯ/Claude/tep-dev/tools/bruce-mcp", "run", "bruce-mcp"],
      "env": {
        "BRUCE_PORT": "/dev/cu.usbmodem1101"
      }
    }
  }
}
```

`BRUCE_PORT` можно убрать, если порт один. Перезапусти Claude Desktop полностью
(⌘Q). Инструменты появятся в меню инструментов чата.

### Claude Code

```bash
claude mcp add bruce --scope user \
  -e BRUCE_PORT=/dev/cu.usbmodem1101 \
  -- uv --directory /Users/ИМЯ/Claude/tep-dev/tools/bruce-mcp run bruce-mcp
claude mcp list
```

## Защита

По умолчанию сервер безопасен: можно читать, писать текст в свои папки,
запускать скрипты без передачи и листать меню. Всё остальное включается
переменными окружения в блоке `env` конфига.

| Переменная | По умолчанию | Что разрешает |
|---|---|---|
| `BRUCE_WRITE_ROOTS` | `/scripts,/BruceJS,/infrared,/claude` | папки, куда можно писать и где создавать папки |
| `BRUCE_MCP_READONLY=1` | выкл. | полный запрет записи, запуска JS, кнопок; `raw_command` только команды чтения |
| `BRUCE_MCP_ALLOW_DESTRUCTIVE=1` | выкл. | `delete`, запись вне разрешённых папок, `rm/rmdir`, `factory_reset`, `format`, изменение `settings` |
| `BRUCE_MCP_ALLOW_TX=1` | выкл. | передача: `ir tx*`, `subghz/rf tx*`, `badusb`, запись/клон/эмуляция меток; JS-скрипты с `transmit`/`badusb` |
| `BRUCE_PORT` | автопоиск | путь к порту |
| `BRUCE_BAUD` | `115200` | скорость |
| `BRUCE_DTR=0` | DTR поднят | опустить DTR (только если с поднятым DTR что-то не работает) |

Правила:

- **Запись вне разрешённых папок** нужна двойная: `BRUCE_MCP_ALLOW_DESTRUCTIVE=1`
  в конфиге и `allow_outside_roots=true` в вызове. Так, например, защищён `bruce.conf`.
- **Перезапись** существующего файла только с `overwrite=true`.
- **Удаление и опасные команды** требуют `BRUCE_MCP_ALLOW_DESTRUCTIVE=1` и строку
  подтверждения в вызове: `confirm="DELETE /путь"` для `delete`,
  `confirm="RUN <команда>"` для `raw_command`. Claude получает инструкцию
  спрашивать тебя перед такими вызовами.
- **Глушилки** (`jam*`) заблокированы всегда, без флагов (красная зона в Швейцарии).
- `storage write`, `storage ymodem` и `js run_from_buffer` через `raw_command`
  нельзя: они ломают протокол, для них есть `write_file` и `run_js_buffer`.
- Запуск скриптов (`js <файл>`, `run`, `interpreter`) через `raw_command` тоже
  закрыт: только `run_js_file`, где есть проверка на передачу. `js exit` можно.
- Проверка JS на передачу эвристическая (ищет `transmit`, `badusb`, `.emulate`) и
  работает только для скриптов до 4 КБ: больший файл сервер прочитать не может и
  предупредит об этом. Это защита от случайности, а не песочница.

Юридические рамки: `docs/07-legal-lucerne.md`. Передача (ИК, Sub-GHz, BadUSB,
эмуляция меток) только на своём железе или с письменного разрешения.

## Как писать скрипты для Claude

- Строго ES5: `var`, `function`; без `let/const`, `=>`, шаблонных строк,
  `Promise`, `async/await`, `setTimeout`. Сервер предупреждает, если видит такое.
- **Печать в serial: `serial.println(...)`.** Bruce 1.17 работает на движке
  MicroQuickJS: глобальной `println` нет (будет `ReferenceError`), а `console.log`
  уходит в UART, а не в USB-serial. Проверено на живом устройстве и по
  `mqjs_stdlib.c` тега 1.17. Сервер предупреждает, если видит голую `println(`.
- В конце скрипта: `serial.println("__DONE__");`. Тогда `run_js_*` вернёт вывод сразу,
  а не по таймауту. Свой маркер задаётся параметром `wait_for`; `wait_for=""`
  значит «вернуть после 2 с тишины».
- Скрипт работает в отдельной задаче Bruce. Если он долгий, `run_js_*` вернёт
  то, что успело прийти, а остальное дочитает `read_output`. Остановить: `stop_js`.
- `run_js_buffer` запускает код с папкой `/scripts` как текущей (так в Bruce 1.17).

## Ограничения Bruce 1.17 по serial

- `read_file` только до **4096 байт** (`SAFE_STACK_BUFFER_SIZE`). Сервер сначала
  смотрит размер: на большой файл Bruce показал бы на экране диалог «File is too
  big», который ждёт нажатия. Большие и бинарные файлы: Files → Mass Storage.
- `write_file` только текст. Bruce дописывает `\n` в конец каждой строки, в том
  числе последней. Строка ровно `EOF` обрывает передачу, сервер такое не пропустит.
  Пустой файл записать нельзя.
- Почти любая команда, кроме `nav` и `options`, после выполнения возвращает
  устройство в главное меню (так устроен Bruce). Листай меню через `nav` и `select_menu`.
- `nav` после нажатия ждёт 0,3 с и заново читает меню: Bruce печатает список
  пунктов до перерисовки, и в нём ещё старое выделение (видно на устройстве).
- Сразу после конца JS-скрипта Bruce пару секунд закрывает интерпретатор; команда
  в этот момент может не получить ответа за 5 с. Просто повтори её.
- Пути с пробелами передаются в кавычках (SimpleCLI). Проверено только на эмуляторе.
- Пока включён Mass Storage, serial недоступен.

## Первая проверка на устройстве

1. Закрой всё, что держит порт. Включи T-Embed, главное меню на экране.
2. Спроси Claude: «вызови bruce_status». Ожидается вывод `info` с версией.
   В версии 0.1.0 устройство перезагружалось при открытии порта (DTR опускался
   раньше RTS). Теперь DTR держится поднятым, а первая команда при необходимости
   повторяется после загрузки.
3. «Покажи list_dir /». Затем «создай /claude/test.txt с текстом hello и прочитай».
4. «Запусти через run_js_buffer: `serial.println("hi"); serial.println("__DONE__");`».
5. «get_menu», потом «nav next 2 раза».

Если что-то не так, пришли текст ошибки из инструмента: в ней есть кусок сырого ответа.

## Неполадки

| Симптом | Что делать |
|---|---|
| «Устройство не найдено» | кабель с данными, `ls /dev/cu.usbmodem*`; если был Mass Storage, нажать RST и не входить в него |
| «Не удалось открыть … Resource busy» | закрыть `screen`/`tio`/Arduino IDE; в Терминале `lsof /dev/cu.usbmodem*` |
| Устройство перезагружается при подключении | сервер сам ждёт конца загрузки и повторяет первую команду; если мешает, попробовать `BRUCE_DTR=0` |
| «Нет ответа на … за N с» | на экране открыт диалог или идёт скрипт: `nav esc` или `stop_js`, повтори |
| Обрезанная запись большого файла | уменьшить скорость отправки: в коде `BruceLink(chunk_delay=0.02)` |
| Инструменты не видны в Claude Desktop | проверить JSON, абсолютные пути, `which uv`, лог `~/Library/Logs/Claude/mcp-server-bruce.log` |

## Разработка и тесты

```bash
uv sync --extra test
uv run pytest -q
```

`tests/fake_bruce.py` эмулирует serial CLI Bruce 1.17 на псевдотерминале
(эхо `COMMAND:`, CRLF, приглашение `# `, приём строк до `EOF`, асинхронный вывод
JS). `tests/test_mcp_stdio.py` запускает сервер как подпроцесс и вызывает
инструменты через MCP-клиент. Код совместим с MCP Python SDK 1.x (`FastMCP`)
и 2.x (`MCPServer`); тесты проходят на обоих.

## Устройство кода

- `bruce_mcp/link.py`: порт, отправка команд, ожидание `# `, протокол с `EOF`, сбор вывода JS.
- `bruce_mcp/safety.py`: нормализация путей, политика, классификатор команд, ES5-подсказки.
- `bruce_mcp/parsing.py`: разбор `ls`, `storage stat`, `options`, `optionsJSON`.
- `bruce_mcp/server.py`: логика инструментов (`BruceTools`) и регистрация в MCP.
