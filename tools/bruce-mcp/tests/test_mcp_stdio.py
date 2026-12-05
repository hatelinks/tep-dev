"""Start the real MCP server over stdio and talk to it with the MCP client."""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _attr(obj, *names):  # SDK 2.x uses snake_case, 1.x camelCase
    for n in names:
        try:
            return getattr(obj, n)
        except AttributeError:
            continue
    return None


def _payload(res):
    sc = _attr(res, "structured_content", "structuredContent")
    if sc:
        return sc.get("result", sc)
    return json.loads(res.content[0].text)


async def _session(port):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "bruce_mcp"],
        cwd=ROOT,
        env={**os.environ, "BRUCE_PORT": port, "PYTHONPATH": ROOT},
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            names = {t.name for t in tools.tools}
            listing = _payload(await s.call_tool("list_dir", {"path": "/scripts"}))
            denied = await s.call_tool("delete", {"path": "/scripts/hello.js", "confirm": "DELETE /scripts/hello.js"})
            wrote = _payload(await s.call_tool("write_file", {"path": "/scripts/m.js", "content": "serial.println(\"__DONE__\");\n"}))
            ran = _payload(await s.call_tool("run_js_file", {"path": "/scripts/m.js", "timeout": 5}))
            return names, listing, denied, wrote, ran


def test_stdio(dev):
    names, listing, denied, wrote, ran = asyncio.run(_session(dev.port))
    assert {"list_dir", "read_file", "write_file", "run_js_file", "run_js_buffer",
            "nav", "get_menu", "raw_command", "delete"} <= names
    assert listing["entries"][0]["name"] == "hello.js"
    assert _attr(denied, "is_error", "isError") and "BRUCE_MCP_ALLOW_DESTRUCTIVE" in denied.content[0].text
    assert wrote["verified"] is True
    assert ran["marker_found"] is True
    assert "/scripts/hello.js" in dev.files
