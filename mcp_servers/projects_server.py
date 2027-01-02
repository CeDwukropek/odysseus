"""MCP server for the user's projects and tasks kept in the Obsidian vault (src/projects.py).

Typed operations instead of raw note edits, so the agent cannot break the format: every change keeps the
project note's checklist and the task notes in step, and refuses to overwrite a note edited in Obsidian
since it was read. Research runs in the background on the local model (src/projects_service.py).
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

from src import projects, vault

server = Server("projects")

_READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
STATE_ENUM = list(projects.STATE_CHARS)
STATUS_ENUM = list(projects.STATUSES)
ABOUT = ("Projekty i taski użytkownika z Obsidiana (Projekty/projekty_2025-2026). Statusy projektów: "
         "w_trakcie, do_rozwijania, cisza, zakonczony. Priorytet jak w pluginie Tasks: lowest, low, normal, medium, high, highest. Stany tasku: todo, in_progress, "
         "done, important, question (do ustalenia), cancelled. Daty RRRR-MM-DD (opcjonalnie HH:MM). "
         "Projekt i task wskazujesz nazwą albo id z projects_list / projects_get. Niektóre projekty (np. FRRR) "
         "mają podprojekty: podfoldery wypisane w polu subprojects, każdy z własnymi taskami i notatkami.")


def _s(desc: str, **extra) -> dict:
    return {"type": "string", "description": desc, **extra}


_SUB = _s("Podprojekt z pola subprojects, do którego task pasuje tematycznie; '' = dotyczy całego projektu. "
          "Wymagane, gdy projekt ma podprojekty. Nie zgaduj: przy wątpliwościach zapytaj użytkownika")
_TAGS = {"type": "array", "items": {"type": "string"}, "description": "Tagi bez #"}
_PRIO = {"type": "string", "enum": list(projects.PRIORITIES),
         "description": "Jak w pluginie Tasks: lowest, low, normal (brak), medium, high, highest"}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(name="projects_list", annotations=_READ,
             description="Projekty: lista projektów z postępem i najbliższym terminem, filtr po statusie i tagu. " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "properties": {
                 "status": _s("Opcjonalny status", enum=STATUS_ENUM), "tag": _s("Opcjonalny tag")}}),
        Tool(name="projects_get", annotations=_READ,
             description="Projekty: szczegóły projektu — cel, podprojekty, checklista (drzewo z sekcjami), taski z priorytetem "
                         "i terminem, notatki, niespójności. Użyj przed zmianami, żeby znać podprojekty, sekcje i taski. " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project"],
                          "properties": {"project": _s("Nazwa albo id projektu, może być nazwa podprojektu")}}),
        Tool(name="projects_tasks_due", annotations=_READ,
             description="Projekty: taski zaległe i z terminem w najbliższych dniach (projekty niezakończone). "
                         "Na pytania typu „co mam do zrobienia w tym tygodniu”.",
             inputSchema={"type": "object", "additionalProperties": False, "properties": {
                 "days": {"type": "integer", "minimum": 0, "maximum": 365, "description": "Ile dni do przodu, domyślnie 7"},
                 "include_undated": {"type": "boolean", "description": "Dołącz otwarte taski bez terminu"},
                 "status": _s("Tylko projekty o tym statusie", enum=STATUS_ENUM)}}),
        Tool(name="projects_create", annotations=_WRITE,
             description="Projekty: utwórz nowy projekt (folder + notatka z szablonu: Cel, Kluczowe założenia, Zakres obowiązków "
                         "z sekcjami, Notatki). " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["name"], "properties": {
                 "name": _s("Nazwa projektu (staje się nazwą folderu i notatki)"),
                 "status": _s("Domyślnie do_rozwijania", enum=STATUS_ENUM), "priority": _PRIO, "tags": _TAGS,
                 "start": _s("Data startu, domyślnie dziś"), "end": _s("Planowany koniec"),
                 "goal": _s("Cel projektu, po polsku, 1–3 zdania"),
                 "assumptions": {"type": "array", "items": {"type": "string"}, "description": "Kluczowe założenia"},
                 "sections": {"type": "array", "items": {"type": "string"},
                              "description": "Sekcje zakresu obowiązków, np. ['Elektronika', 'Oprogramowanie']"}}}),
        Tool(name="projects_update", annotations=_WRITE,
             description="Projekty: zmień parametry projektu — status, priorytet, tagi, daty startu/końca, cel. "
                         "Status 'zakonczony' tylko oznacza projekt; żeby zamknąć też wszystkie taski użyj projects_complete. " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project"], "properties": {
                 "project": _s("Nazwa albo id"), "status": _s("Nowy status", enum=STATUS_ENUM), "priority": _PRIO,
                 "tags": {**_TAGS, "description": "Zastępuje wszystkie tagi"}, "add_tags": _TAGS, "remove_tags": _TAGS,
                 "start": _s("Start, '' usuwa"), "end": _s("Koniec, '' usuwa"), "goal": _s("Nowy cel (zastępuje)")}}),
        Tool(name="projects_rename", annotations=_WRITE,
             description="Projekty: zmień nazwę projektu, np. popraw literówkę. Zmienia naraz folder, notatkę główną, pliki tasków "
                         "i wszystkie linki w vaulcie; status, terminy i taski zostają. Naprawia też projekt, w którym ręcznie "
                         "zmieniono nazwę samego folderu (wtedy project i name to ta sama, poprawna nazwa). "
                         "Nazwę tasku zmienia tasks_update.",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project", "name"], "properties": {
                 "project": _s("Obecna nazwa (jak w projects_list) albo id"), "name": _s("Nowa nazwa")}}),
        Tool(name="projects_complete", annotations=_WRITE,
             description="Projekty: zaproponuj zakończenie całego projektu — wszystkie taski i pozycje checklisty jako zrobione, "
                         "status zakonczony, data końca dziś (jeśli brak). Nic nie zmienia od razu: plan czeka na zatwierdzenie "
                         "w oknie „Porządki w vaulcie”. Użyj tylko, gdy użytkownik prosi o zakończenie projektu.",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project"],
                          "properties": {"project": _s("Nazwa albo id")}}),
        Tool(name="tasks_create", annotations=_WRITE,
             description="Projekty: dodaj task do projektu — tworzy notatkę tasku i dopisuje go do checklisty projektu "
                         "w wybranej sekcji (nowa sekcja, jeśli nie istnieje) albo pod zadaniem nadrzędnym. "
                         "Tagi domyślnie z projektu. " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project", "title"], "properties": {
                 "project": _s("Nazwa albo id projektu"), "subproject": _SUB, "title": _s("Krótka nazwa tasku"),
                 "section": _s("Sekcja checklisty, np. 'Bicopter'"), "parent": _s("Zadanie nadrzędne z checklisty"),
                 "priority": _PRIO, "due": _s("Termin"), "tags": _TAGS,
                 "description": _s("Opis, może mieć kilka linii"),
                 "criteria": {"type": "array", "items": {"type": "string"}, "description": "Kryteria ukończenia"},
                 "state": _s("Stan początkowy, domyślnie todo", enum=STATE_ENUM)}}),
        Tool(name="tasks_update", annotations=_WRITE,
             description="Projekty: edytuj dowolne parametry tasku — nazwa (zmienia też plik i linki), priorytet, termin, "
                         "tagi, stan, sekcja albo zadanie nadrzędne w checkliście, opis, kryteria, przeniesienie do podprojektu albo innego projektu. " + ABOUT,
             inputSchema={"type": "object", "additionalProperties": False, "required": ["task"], "properties": {
                 "task": _s("Nazwa albo id tasku"), "project": _s("Projekt, jeśli nazwa tasku nie jest jednoznaczna"),
                 "title": _s("Nowa nazwa"), "priority": _PRIO, "due": _s("Nowy termin, '' usuwa"),
                 "tags": {**_TAGS, "description": "Zastępuje wszystkie tagi"}, "add_tags": _TAGS, "remove_tags": _TAGS,
                 "state": _s("Nowy stan", enum=STATE_ENUM), "section": _s("Przenieś do sekcji"),
                 "parent": _s("Przenieś pod zadanie nadrzędne"), "description": _s("Nowy opis (zastępuje)"),
                 "criteria": {"type": "array", "items": {"type": "string"}, "description": "Nowe kryteria (zastępują)"},
                 "subproject": _s("Przenieś do podprojektu (z pola subprojects), '' = do głównego folderu projektu"),
                 "move_to_project": _s("Przenieś task do innego projektu; subproject wskazuje wtedy jego podprojekt")}}),
        Tool(name="tasks_complete", annotations=_WRITE,
             description="Projekty: oznacz task jako zrobiony (plik tasku i checklista projektu naraz).",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["task"], "properties": {
                 "task": _s("Nazwa albo id tasku"), "project": _s("Projekt, jeśli nazwa nie jest jednoznaczna")}}),
        Tool(name="projects_research", annotations=_WRITE,
             description="Projekty: uruchom w tle research tematu projektu na lokalnym modelu (PC z GPU budzi się sam). "
                         "Wynik trafi jako notatka '<Projekt> - research <data>' do folderu projektu, a proponowane taski "
                         "czekają na zatwierdzenie w oknie „Porządki w vaulcie”. Użytkownik dostanie powiadomienie push. "
                         "Tryb quick: kilka wyszukiwań, kilka minut; deep: wiele rund, do ~30 min. Zaproponuj research, "
                         "gdy projekt ma pusty cel albo jest do_rozwijania, ale uruchom dopiero na zgodę użytkownika.",
             inputSchema={"type": "object", "additionalProperties": False, "required": ["project"], "properties": {
                 "project": _s("Nazwa albo id projektu"), "mode": _s("quick albo deep, domyślnie quick", enum=["quick", "deep"]),
                 "focus": _s("Na czym się skupić, np. 'dobór silników i śmigieł'")}}),
        Tool(name="projects_research_status", annotations=_READ,
             description="Projekty: stan ostatnich researchy (w kolejce, w toku, gotowe, błąd).",
             inputSchema={"type": "object", "additionalProperties": False, "properties": {}}),
        Tool(name="projects_cleanup_propose", annotations=_WRITE,
             description="Projekty: przygotuj jednorazowe porządki (spłaszczenie folderów statusów, pole status, id, "
                         "priorytety 1–5, szablony, widoki Bases) jako plan do zatwierdzenia w oknie „Porządki w vaulcie”.",
             inputSchema={"type": "object", "additionalProperties": False, "properties": {
                 "invert_numeric": {"type": "boolean",
                                    "description": "true, jeśli w starych notatkach 1 oznaczało najwyższy priorytet"}}}),
    ]


def _notify(title: str, body: str, url: str = "/") -> None:
    try:
        from src import web_push
        web_push.send(title, body, url, "projects")
    except Exception:
        pass


def run(name: str, a: dict):
    if name == "projects_list":
        return {"projects": projects.list_projects(a.get("status"), a.get("tag"))}
    if name == "projects_get":
        return projects.project_details(a["project"])
    if name == "projects_tasks_due":
        return projects.tasks_due(int(a.get("days", 7)), bool(a.get("include_undated")), a.get("status"))
    if name == "projects_create":
        return projects.run("create_project", {k: a[k] for k in (
            "name", "status", "priority", "tags", "start", "end", "goal", "sections", "assumptions") if k in a})
    if name == "projects_update":
        return projects.run("update_project", a)
    if name == "projects_rename":
        from src import projects_service
        before = projects.find_project(a["project"], projects.load_all()).name
        res = projects.run("rename_project", {"project": a["project"], "name": a["name"]})
        projects_service.rename_in_settings({before, res["old_name"]}, res["project"])
        res["written"] = len(res["written"])  # dozens of paths would only fill a small model's context
        return res
    if name == "projects_complete":
        # Always a plan: an "allow" given earlier in the chat covers every tool, and a model once closed a project unasked.
        res = projects.run("complete_project", {"project": a["project"]}, propose=True)
        if not res.get("pending"):
            return {**res, "message": "Projekt był już zamknięty, nic nie zmieniono."}
        _notify(f"Zamknąć projekt {res['project']}?", f"Do odhaczenia: {len(res['closed_tasks'])}. Zatwierdź albo odrzuć.", "/vault")
        return {"pending": True, "plan_id": res["plan_id"], "project": res["project"], "tasks_to_close": res["closed_tasks"],
                "message": "Plan czeka w oknie „Porządki w vaulcie”. Projekt NIE jest jeszcze zamknięty."}
    if name == "tasks_create":
        return projects.run("create_task", a)
    if name == "tasks_update":
        return projects.run("update_task", a)
    if name == "tasks_complete":
        return projects.run("set_task_state", {"task": a["task"], "state": "done", "project": a.get("project")})
    if name == "projects_research":
        from src import projects_service
        job = projects_service.enqueue_research(a["project"], a.get("mode") or "quick", a.get("focus") or "")
        return {"queued": True, "job_id": job["id"], "project": job["project"],
                "message": "Research czeka w kolejce; PC z GPU obudzi się sam. Dam znać powiadomieniem."}
    if name == "projects_research_status":
        from src import projects_service
        return {"jobs": projects_service.research_jobs(10)}
    if name == "projects_cleanup_propose":
        plan = projects.propose_cleanup(bool(a.get("invert_numeric")))
        _notify("Porządki w projektach", plan["reason"], "/vault")
        return {"pending": True, "plan_id": plan["id"], "edits": len(plan.get("edits") or []),
                "moves": len(plan["moves"]), "report": plan.get("report"),
                "message": "Plan czeka w oknie „Porządki w vaulcie”. Nic jeszcze nie zmieniono."}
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
        result = {"error": f"Operacja na projektach nie powiodła się: {type(exc).__name__}: {exc}"[:300]}
    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False, default=str))]


async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
