"""Subject notes for the schedule agent: read-only, inside the owner's root, synthetic notes only."""
import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.schedule_bridge import run_schedule_agent
from src.schedule_notes import SubjectNotes, configured_roots, notes_root


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "Uczelnia"
    (root / "Sem3" / "MUD").mkdir(parents=True)
    (root / "Sem3" / "Bazy danych").mkdir(parents=True)
    (root / ".obsidian").mkdir()
    (root / "Sem3" / "MUD" / "2026-10-20.md").write_text(
        "# Laboratorium 3\nTransmitancja układu drugiego rzędu.\n## Do oddania\nSprawozdanie nr 3.\n", encoding="utf-8")
    (root / "Sem3" / "Bazy danych" / "normalizacja.md").write_text("# Normalizacja\nTrzecia postać normalna.\n", encoding="utf-8")
    (root / ".obsidian" / "secret.md").write_text("transmitancja", encoding="utf-8")
    (root / "Sem3" / "MUD" / "plik.pdf").write_text("transmitancja", encoding="utf-8")
    outside = tmp_path / "private.md"
    outside.write_text("transmitancja poza notatkami", encoding="utf-8")
    os.symlink(outside, root / "Sem3" / "MUD" / "link.md")
    return root


def test_roots_are_per_owner(monkeypatch, vault):
    monkeypatch.setenv("SCHEDULE_NOTES_ROOTS", f"emil={vault}, other=/nonexistent")
    assert configured_roots() == {"emil": str(vault), "other": "/nonexistent"}
    assert notes_root("emil") == vault.resolve()
    assert notes_root("other") is None
    assert notes_root("someone") is None


def test_search_uses_the_subject_link_and_skips_hidden_symlinked_and_non_markdown(vault):
    notes = SubjectNotes(vault.resolve(), [{"subject": "Modelowanie układów dynamicznych", "folder": "Sem3/MUD"}])
    result = notes.search("transmitancja", subject="Modelowanie układów dynamicznych")
    assert result["folder"] == "Sem3/MUD"
    assert [hit["path"] for hit in result["results"]] == ["Sem3/MUD/2026-10-20.md"]
    assert result["results"][0]["heading"] == "Laboratorium 3"
    assert "note" not in result


def test_unlinked_subject_falls_back_to_a_matching_folder_or_initials(vault):
    notes = SubjectNotes(vault.resolve())
    assert notes.search("normalna", subject="Bazy danych")["folder"] == "Sem3/Bazy danych"
    assert notes.search("sprawozdanie", subject="Modelowanie układów dynamicznych")["folder"] == "Sem3/MUD"
    whole = notes.search("normalna", subject="Fizyka")
    assert whole["folder"] == "." and "note" in whole and whole["total"] == 1


def test_read_stays_inside_the_root(vault):
    notes = SubjectNotes(vault.resolve())
    assert "Sprawozdanie" in notes.read("Sem3/MUD/2026-10-20.md")["content"]
    for path in ["../private.md", "Sem3/MUD/link.md", ".obsidian/secret.md", "/etc/passwd", "Sem3/MUD/plik.pdf"]:
        with pytest.raises(HTTPException):
            notes.read(path)


def test_bad_links_are_ignored(vault):
    notes = SubjectNotes(vault.resolve(), [{"subject": "X", "folder": "../.."}, {"subject": "Y", "folder": "nope"}])
    assert notes.links == {}


def test_agent_runs_notes_tools_locally_and_never_sends_them_to_the_gateway(vault):
    sent, turns = [], iter([
        [{"name": "notes_search", "arguments": json.dumps({"query": "sprawozdanie", "subject": "MUD"})}],
        [{"name": "notes_read", "arguments": json.dumps({"path": "Sem3/MUD/2026-10-20.md"})}],
        []])
    seen = []
    async def completion(endpoint, messages, tools, sid):
        assert {tool["function"]["name"] for tool in tools} == {"schedule_find_event", "notes_search", "notes_read"}
        seen.append(messages[-1])
        return {"content": "Sprawozdanie nr 3 (Sem3/MUD/2026-10-20.md)", "calls": next(turns)}
    async def request(body):
        sent.append(body)
        return {}
    body = SimpleNamespace(faculty="TEST", groups={}, intent="auto", message="Co mam oddać z MUD?")
    identity = {"tools": [{"name": "schedule.find_event", "description": "find", "inputSchema": {}}]}
    result = run(run_schedule_agent(body, identity, SimpleNamespace(request=request), {}, [], "s",
                                    completion=completion, notes=SubjectNotes(vault.resolve())))
    assert sent == []
    assert "Sprawozdanie nr 3" in seen[-1]["content"] and seen[-1]["role"] == "tool"
    assert "2026-10-20.md" in result["output"]


def test_without_notes_the_agent_has_no_notes_tools():
    async def completion(endpoint, messages, tools, sid):
        assert all(not tool["function"]["name"].startswith("notes_") for tool in tools)
        assert "notes_search" not in messages[0]["content"]
        return {"content": "OK", "calls": []}
    body = SimpleNamespace(faculty="TEST", groups={}, intent="auto", message="Hej")
    identity = {"tools": [{"name": "schedule.find_event", "description": "find", "inputSchema": {}}]}
    run(run_schedule_agent(body, identity, SimpleNamespace(request=None), {}, [], "s", completion=completion))
