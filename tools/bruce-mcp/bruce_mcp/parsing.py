"""Parsers for Bruce 1.17 CLI output."""

from __future__ import annotations

import json
import re


def parse_ls(text: str) -> list[dict]:
    """`ls` prints `name\\t<DIR>` or `name\\t<size>` per entry."""
    entries = []
    for line in text.splitlines():
        if "\t" not in line:
            continue
        name, _, rest = line.rpartition("\t")
        rest = rest.strip()
        name = name.rstrip("\t")
        if not name:
            continue
        if rest == "<DIR>":
            entries.append({"name": name, "dir": True, "size": None})
        elif rest.isdigit():
            entries.append({"name": name, "dir": False, "size": int(rest)})
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    return entries


_STAT_SIZE = re.compile(r"Size:\s*(\d+)\s+(directory|regular file)")
_STAT_MTIME = re.compile(r"Modify:\s*(\d+)")


def parse_stat(text: str) -> dict | None:
    m = _STAT_SIZE.search(text)
    if not m:
        return None
    mt = _STAT_MTIME.search(text)
    return {
        "size": int(m.group(1)),
        "dir": m.group(2) == "directory",
        "mtime": int(mt.group(1)) if mt else None,
    }


_OPT_LINE = re.compile(r"^([> ])(\d+) - (.*)$")


def parse_options_list(text: str) -> dict:
    """Output of `options` / `nav`: `Actual Menu: X` then `>0 - Label` lines."""
    title = None
    options = []
    active = None
    for line in text.splitlines():
        if line.startswith("Actual Menu:"):
            title = line.split(":", 1)[1].strip()
            options = []  # nav may print the list more than once; keep the last
            active = None
            continue
        m = _OPT_LINE.match(line.rstrip("\r"))
        if m:
            n = int(m.group(2))
            options.append({"n": n, "label": m.group(3)})
            if m.group(1) == ">":
                active = n
    return {"menu_title": title, "options": options, "active": active}


_JSON_OPT = re.compile(r'\{"n":(\d+),"label":"(.*?)"\}(?=,\{"n":|\])', re.S)


def parse_options_json(text: str) -> dict | None:
    """`optionsJSON` (labels are not escaped by Bruce, so fall back to regex)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    blob = text[start : end + 1]
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        pass
    data: dict = {"options": [{"n": int(n), "label": lab} for n, lab in _JSON_OPT.findall(blob)]}
    for key in ("menu", "menu_title"):
        m = re.search(r'"%s":"(.*?)",' % key, blob)
        if m:
            data[key] = m.group(1)
    for key in ("width", "height", "active"):
        m = re.search(r'"%s":\s*(\d+)' % key, blob)
        if m:
            data[key] = int(m.group(1))
    return data
