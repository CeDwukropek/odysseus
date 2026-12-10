"""MCP server for tailnet preview links: https://<server>:<port> on the user's own devices -> an app on the host.

Relays to the host's preview-link API (PREVIEW_LINK_URL, Bearer PREVIEW_LINK_TOKEN). The host script holds
every rule (tailnet only, ports 8440-8499, protected entries, no databases) and pushes each change to ntfy.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

server = Server("preview-links")

_READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
_PORT = {"type": "integer", "minimum": 8440, "maximum": 8499, "description": "Tailnet port of the link, 8440-8499"}
_NAME = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$",
         "description": "Project the link is for, e.g. the repo or folder name 'frrr-auto-contract'"}
RULES = ("Links are tailnet only (the user's own devices, never the internet), ports 8440-8499. "
         "name null = nobody named the link yet. "
         "Entries marked 'chroniony' or 'poza pulą' cannot be changed.")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(name="preview_links_list", annotations=_READ,
             description=("Linki podglądu: pokaż linki do aplikacji na serwerze, czy jest preview projektu. "
                          "List tailnet preview links: url, port, target (local app), name, status. Use it to answer "
                          "'is there a preview for X'. Show the user the returned for_user text as is: it holds the "
                          "clickable links. " + RULES),
             inputSchema={"type": "object", "additionalProperties": False, "properties": {}}),
        Tool(name="preview_link_add", annotations=_WRITE,
             description=("Linki podglądu: utwórz link do aplikacji na serwerze. Create a tailnet preview link "
                          "https://<server>:<port> -> 127.0.0.1:<target>. The app must already listen on <target> on the host. "
                          "Pick a free port in 8440-8499 (check preview_links_list first) and name it after the project. "
                          "Give the user the returned URL. " + RULES),
             inputSchema={"type": "object", "additionalProperties": False, "required": ["port", "target", "name"], "properties": {
                 "port": _PORT, "name": _NAME,
                 "target": {"type": "integer", "minimum": 1024, "maximum": 65535, "description": "Local port the app listens on"}}}),
        Tool(name="preview_link_label", annotations=_WRITE,
             description="Linki podglądu: nazwij istniejący link (do jakiego projektu jest). Name an existing preview link. " + RULES,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["port", "name"],
                          "properties": {"port": _PORT, "name": _NAME}}),
        Tool(name="preview_link_remove", annotations=_WRITE,
             description="Linki podglądu: usuń link do aplikacji. Remove a tailnet preview link by its port. " + RULES,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["port"], "properties": {"port": _PORT}}),
    ]


def _api(body: dict | None = None) -> dict:
    url, token = os.getenv("PREVIEW_LINK_URL", ""), os.getenv("PREVIEW_LINK_TOKEN", "")
    if not url or not token:
        return {"error": "Linki podglądu nie są skonfigurowane (brak PREVIEW_LINK_URL / PREVIEW_LINK_TOKEN)."}
    req = urllib.request.Request(url.rstrip("/") + "/api", headers={"Authorization": "Bearer " + token},
                                 data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:  # 4xx/5xx carry the host script's reason
        try:
            return json.load(exc)
        except ValueError:
            return {"error": f"HTTP {exc.code}"}


def for_user(links: list) -> str:
    """Ready-to-paste Markdown: a small model copies this, but rebuilt the URLs as http://<server>:port."""
    lines = []
    for link in links:
        if "url" not in link:
            continue
        note = {"protected": " (chroniony)", "outside pool": " (poza pulą)"}.get(link.get("status"), "")
        lines.append(f"- [{link.get('name') or 'bez nazwy'}]({link['url']}) → {link.get('target', '')}{note}")
    return "\n".join(lines)


def run(name: str, a: dict) -> dict:
    if name == "preview_links_list":
        result = _api()
        if isinstance(result.get("links"), list):
            result["for_user"] = for_user(result["links"])
        return result
    if name == "preview_link_add":
        return _api({"action": "add", "port": a["port"], "target": a["target"], "name": a["name"]})
    if name == "preview_link_label":
        return _api({"action": "label", "port": a["port"], "name": a["name"]})
    if name == "preview_link_remove":
        return _api({"action": "rm", "port": a["port"]})
    raise ValueError(f"Unknown tool: {name}")


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = await asyncio.to_thread(run, name, arguments or {})
    except KeyError as exc:
        result = {"error": f"Brak argumentu {exc}"}
    except ValueError:
        raise
    except Exception as exc:
        result = {"error": f"Serwis linków nie odpowiada: {type(exc).__name__}"}
    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]


async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
