"""MCP server for the user's Obsidian vault (synced by Syncthing, mounted at /app/obsidian).

Read, search and write notes directly. Moving or renaming is only *proposed*: the plan waits
in the "Porządki w vaulcie" window until the user approves it, and the user gets a push.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from src import vault

server = Server("obsidian-vault")

LAYOUT = (
    "Vault layout: Inbox/ (new, unsorted files), Uczelnia/Sem3/ (current semester, one folder per course), "
    "Uczelnia/Archiwum/ (past semesters), Projekty/projekty_2025-2026/ (projects, tasks, deadlines; "
    "a project folder may hold subproject folders, e.g. Projects/FRRR/Website: a note about one subproject goes there), "
    "Nauka/ (self-study, e.g. Cybersecurity), Dokumenty/ (documents), Notes/. Paths are relative to the vault root."
)
_READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}


def _path_prop(desc="Vault-relative path, e.g. 'Uczelnia/Sem3'"):
    return {"type": "string", "description": desc}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(name="vault_tree", annotations=_READ,
             description="Notatki Obsidian: pokaż foldery i pliki w notatkach. List folders and files of the user's Obsidian notes. " + LAYOUT,
             inputSchema={"type": "object", "additionalProperties": False, "properties": {
                 "path": _path_prop("Folder to list, '' = vault root"),
                 "depth": {"type": "integer", "minimum": 1, "maximum": 4, "description": "Levels to show, default 2"}}}),
        Tool(name="vault_read", annotations=_READ,
             description="Notatki Obsidian: przeczytaj notatkę. Read one note (markdown or other text file) from the user's Obsidian vault.",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["path"],
                          "properties": {"path": _path_prop("Note path, e.g. 'Uczelnia/Sem3/Metrologia elektryczna/Karta przedmiotu.md'")}}),
        Tool(name="vault_search", annotations=_READ,
             description="Notatki Obsidian: znajdź w notatkach. Find notes in the user's Obsidian vault that contain a phrase (case-insensitive) or have it in the file name.",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
                 "query": {"type": "string"}, "path": _path_prop("Optional folder to search in")}}),
        Tool(name="vault_write", annotations=_WRITE,
             description=("Notatki Obsidian: dopisz do notatki, utwórz albo uzupełnij notatkę. Create a note, append to one, or overwrite one (.md only) in the user's Obsidian vault. "
                          "Prefer 'append' for adding to existing notes and vault_edit for changing text inside one; "
                          "use 'overwrite' only when rewriting a note the "
                          "user asked you to rewrite. Write in Polish, Obsidian markdown, [[wikilinks]] by note name. " + LAYOUT),
             inputSchema={"type": "object", "additionalProperties": False, "required": ["path", "content"], "properties": {
                 "path": _path_prop("Note path ending in .md"),
                 "content": {"type": "string"},
                 "mode": {"type": "string", "enum": ["create", "append", "overwrite"], "description": "Default append"}}}),
        Tool(name="vault_edit", annotations=_WRITE,
             description=("Notatki Obsidian: popraw, zmień, uaktualnij fragment notatki. Replace one exact fragment of a note "
                          "(.md) with new text; empty new_text deletes it. Read the note with vault_read first and copy "
                          "old_text exactly, with enough context to occur once. Prefer this over vault_write overwrite "
                          "for changes inside a note; use vault_write append to add at the end. " + LAYOUT),
             inputSchema={"type": "object", "additionalProperties": False, "required": ["path", "old_text", "new_text"],
                          "properties": {"path": _path_prop("Note path ending in .md"),
                                         "old_text": {"type": "string", "description": "Exact current text to replace"},
                                         "new_text": {"type": "string", "description": "Replacement text ('' deletes)"}}}),
        Tool(name="vault_propose_moves", annotations=_WRITE,
             description=("Notatki Obsidian: uporządkuj, posprzątaj, przenieś pliki z Inbox notatek do folderów (nie poczta). Propose moving or renaming files/folders in the vault, e.g. sorting Inbox/ into the right course or "
                          "project. Nothing moves now: the user reviews the plan in the 'Porządki w vaulcie' window and approves "
                          "or rejects it. Tell the user a plan is waiting. Destination paths must not exist yet. " + LAYOUT),
             inputSchema={"type": "object", "additionalProperties": False, "required": ["moves", "reason"], "properties": {
                 "moves": {"type": "array", "maxItems": 100, "items": {
                     "type": "object", "additionalProperties": False, "required": ["from", "to"],
                     "properties": {"from": {"type": "string"}, "to": {"type": "string"}}}},
                 "reason": {"type": "string", "description": "One sentence in Polish: why these moves"}}}),
    ]


def _notify(plan: dict) -> None:
    try:
        from src.ntfy_push import ntfy_configured, push_ntfy
        if ntfy_configured():
            push_ntfy("Porządki w vaulcie", f"Agent proponuje {len(plan['moves'])} przenosin: {plan['reason']}\n"
                      "Zatwierdź w Odysseusie: okno „Porządki w vaulcie” (/vault).", tags="file_folder", priority="default")
    except Exception:
        pass  # the plan is stored either way; the window shows it


def run(name: str, a: dict):
    if name == "vault_tree":
        return {"entries": vault.tree(a.get("path", ""), int(a.get("depth") or 2))}
    if name == "vault_read":
        return {"path": a["path"], "content": vault.read(a["path"])}
    if name == "vault_search":
        return {"hits": vault.search(a["query"], a.get("path", ""))}
    if name == "vault_write":
        return vault.write(a["path"], a["content"], a.get("mode") or "append")
    if name == "vault_edit":
        return vault.edit(a["path"], a["old_text"], a["new_text"])
    if name == "vault_propose_moves":
        plan = vault.propose(a.get("moves") or [], a.get("reason", ""))
        _notify(plan)
        return {"pending": True, "plan_id": plan["id"], "moves": len(plan["moves"]),
                "message": "Plan czeka na zatwierdzenie w oknie „Porządki w vaulcie”. Nic jeszcze nie przeniesiono."}
    raise ValueError(f"Unknown tool: {name}")


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = await asyncio.to_thread(run, name, arguments or {})
    except (vault.VaultError, KeyError) as exc:
        result = {"error": str(exc)}
    except ValueError:
        raise
    except Exception as exc:
        result = {"error": f"Operacja na vaulcie nie powiodła się: {type(exc).__name__}"}
    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]


async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
