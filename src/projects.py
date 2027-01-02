"""Projects and tasks kept as notes in the Obsidian vault (Projekty/projekty_2025-2026/Projects).

The vault stays the only source of truth; nothing is stored in a database. Layout:
  Projects/<Projekt>/<Projekt>.md          project note: frontmatter + checklist "Zakres obowiązków"
  Projects/<Projekt>/<Projekt> - <task>.md  one note per task (frontmatter: priority, due, done, project, ...)
  Projects/<Projekt>/<Podprojekt>/...       subproject: a subfolder with its own tasks and notes; the checklist
                                            stays in the project note
The older layout with status folders (Projects/0_W TRAKCIE/<Projekt>/) is still read, so tools work before
and after the one-off cleanup that flattens it.

Every write is computed first as a list of file changes, each pinned to the text it was computed from.
Applying re-reads each file and refuses the whole batch if Obsidian changed one in the meantime, so a
note edited on the phone a second ago is never overwritten. The same changes can instead be stored as a
vault plan for the user to approve (src/vault.py).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import yaml

from src import vault

ROOT_REL = "Projekty/projekty_2025-2026"
PROJECTS_REL = ROOT_REL + "/Projects"
TEMPLATES_REL = ROOT_REL + "/Templates"
INDEX_REL = ROOT_REL + "/Indeks tasków.md"
TODO_REL = ROOT_REL + "/Globalna To Do lista.md"

STATUSES = {"w_trakcie": "W trakcie", "do_rozwijania": "Do rozwijania", "cisza": "Cisza", "zakonczony": "Zakończony"}
LEGACY_FOLDERS = {"0_W TRAKCIE": "w_trakcie", "0_DO ROZWIJANIA": "do_rozwijania", "0_CISZA": "cisza",
                  "0_ZAKOŃCZONE": "zakonczony"}
# Words of the Obsidian Tasks plugin, lowest first ("normal" = no priority, below "medium" as in Tasks).
PRIORITIES = ("lowest", "low", "normal", "medium", "high", "highest")
PRIORITY_LABELS = {"lowest": "najniższy", "low": "niski", "normal": "normalny", "medium": "średni", "high": "wysoki",
                   "highest": "najwyższy"}
DEFAULT_PRIORITY = "normal"
# Old notes also used numbers; read as 5 = highest unless the cleanup is told otherwise.
NUMERIC_PRIORITY = {1: "lowest", 2: "low", 3: "normal", 4: "high", 5: "highest"}
NUMERIC_PRIORITY_INVERTED = {1: "highest", 2: "high", 3: "normal", 4: "low", 5: "lowest"}
# Checkbox characters used in the vault; "state" is how tools name them.
STATES = {" ": "todo", "x": "done", "X": "done", "/": "in_progress", "!": "important", "?": "question", "-": "cancelled"}
STATE_CHARS = {"todo": " ", "done": "x", "in_progress": "/", "important": "!", "question": "?", "cancelled": "-"}
STATE_LABELS = {"todo": "do zrobienia", "done": "zrobione", "in_progress": "w toku", "important": "ważne",
                "question": "do ustalenia", "cancelled": "anulowane"}
SCOPE_HEADING = "Zakres obowiązków"

_CHECK = re.compile(r"^(?P<indent>[ \t]*)[-*] \[(?P<c>.)\] ?(?P<text>.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
_INLINE_FIELD = re.compile(r"\s*\[(\w[\w ]*)::\s*([^\]]*)\]")
_BAD_NAME = re.compile(r'[\\/:*?"<>|#^\[\]]')


class ProjectError(vault.VaultError):
    pass


# ---------------------------------------------------------------- frontmatter

def split_note(text: str) -> tuple[str, list[str], str, str]:
    """-> (bom, frontmatter lines without the --- fences, body, newline). Notes without frontmatter get []."""
    bom = "﻿" if text.startswith("﻿") else ""
    text = text[len(bom):]
    # Some notes mix endings (frontmatter with \n, body with \r\n): split on \r\n only when it is used throughout.
    crlf = text.count("\r\n")
    nl = "\r\n" if crlf and crlf == text.count("\n") else "\n"
    lines = text.split(nl)
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return bom, lines[1:i], nl.join(lines[i + 1:]), nl
    return bom, [], text, nl


def join_note(bom: str, fm: list[str], body: str, nl: str) -> str:
    if not fm:
        return bom + body
    return bom + nl.join(["---", *fm, "---"]) + nl + body


def parse_frontmatter(fm: list[str]) -> dict:
    if not fm:
        return {}
    try:
        data = yaml.safe_load("\n".join(fm))
    except yaml.YAMLError:
        data = None
    if isinstance(data, dict):
        return data
    out = {}  # broken YAML (e.g. a stray tab): keep the simple "key: value" lines
    for line in fm:
        m = re.match(r"^([\w][\w ]*):\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"') or None
    return out


def _fm_blocks(fm: list[str]) -> list[tuple[str | None, list[str]]]:
    """Top-level keys with their continuation lines (list items, indented values)."""
    blocks: list[tuple[str | None, list[str]]] = []
    for line in fm:
        m = re.match(r"^([^\s#][^:]*):(\s|$)", line)
        if m and not line.startswith("- "):
            blocks.append((m.group(1), [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            blocks.append((None, [line]))
    return blocks


def _yaml_scalar(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    s = str(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?", s):
        return s
    if s == "" or re.search(r"[:#\[\]{}\"',&*!|>%@`]", s) or s.strip() != s or s.lower() in (
            "true", "false", "null", "yes", "no", "~") or re.fullmatch(r"[-+]?\d+(\.\d+)?", s):
        return json.dumps(s, ensure_ascii=False)
    return s


def _render_key(key: str, value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [f"{key}:"] + [f"  - {_yaml_scalar(v)}" for v in value]
    rendered = _yaml_scalar(value)
    return [f"{key}: {rendered}" if rendered else f"{key}:"]


def set_frontmatter(fm: list[str], updates: dict, order: tuple[str, ...] = ()) -> list[str]:
    """Change some keys, keep every other line (unknown keys, comments) exactly as it was."""
    blocks = _fm_blocks(fm)
    keys = [k for k, _ in blocks]
    for key, value in updates.items():
        new = _render_key(key, value)
        if key in keys:
            blocks[keys.index(key)] = (key, new)
        else:
            # New keys go after the closest earlier key of `order`, else at the end.
            pos = len(blocks)
            if key in order:
                for prev in reversed(order[:order.index(key)]):
                    if prev in keys:
                        pos = keys.index(prev) + 1
                        break
                else:
                    pos = 0
            blocks.insert(pos, (key, new))
            keys.insert(pos, key)
    return [line for _, lines in blocks for line in lines]


# ---------------------------------------------------------------- model

def parse_priority(value, inverted: bool = False) -> str | None:
    """A Tasks word ('high'), or a legacy number mapped to one; None when empty or unknown."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    table = NUMERIC_PRIORITY_INVERTED if inverted else NUMERIC_PRIORITY
    if isinstance(value, (int, float)):
        return table.get(max(1, min(5, int(value))))
    s = str(value).strip().lower()
    if s.isdigit():
        return table.get(max(1, min(5, int(s))))
    s = {"none": "normal", "średni": "medium", "wysoki": "high", "niski": "low", "najwyższy": "highest",
         "najniższy": "lowest", "normalny": "normal"}.get(s, s)
    return s if s in PRIORITIES else None


def prank(priority: str | None) -> int:
    """Sort/filter weight: lowest=1 … highest=6; missing counts as normal."""
    return PRIORITIES.index(priority) + 1 if priority in PRIORITIES else PRIORITIES.index(DEFAULT_PRIORITY) + 1


def parse_date(value) -> str | None:
    """'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM'; anything else -> None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M")
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip().strip('"')
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{1,2}):(\d{2}))?(?::\d{2})?", s)
    if not m:
        return None
    try:
        date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return m.group(1) + (f"T{int(m.group(2)):02d}:{m.group(3)}" if m.group(2) else "")


def _tags(value) -> list[str]:
    if not value:
        return []
    items = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
    out = []
    for t in items:
        t = str(t or "").strip().lstrip("#")
        if t and t not in out:
            out.append(t)
    return out


def _link_target(value) -> str:
    m = _LINK.search(str(value or ""))
    return (m.group(1) if m else str(value or "")).strip()


def stable_id(kind: str, key: str) -> str:
    return hashlib.sha1(f"{kind}:{key}".encode()).hexdigest()[:8]


def clean_item_text(text: str) -> tuple[str, str | None, dict]:
    """Checklist line -> (display name, link target or None, inline fields)."""
    fields = {m.group(1).strip(): m.group(2).strip() for m in _INLINE_FIELD.finditer(text)}
    text = _INLINE_FIELD.sub("", text)
    link = None
    m = _LINK.search(text)
    if m:
        link = m.group(1).strip()
        text = _LINK.sub(lambda x: (x.group(2) or x.group(1)), text)
    text = re.sub(r"\s+[📅🔥⏳🛫✅].*$", "", text)
    return text.strip(), link, fields


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _section_key(s: str) -> str:
    return _norm(re.sub(r"^\d+[.)]?\s*", "", s or ""))


@dataclass
class Item:
    """One checkbox in the project's checklist."""
    line: int
    indent: str
    char: str
    text: str
    name: str
    link: str | None
    section: str
    parent: "Item | None" = None
    children: list = field(default_factory=list)

    @property
    def state(self) -> str:
        return STATES.get(self.char, "todo")


@dataclass
class Task:
    id: str
    path: str
    title: str
    project: str
    meta: dict
    done: bool
    priority: str | None
    due: str | None
    tags: list[str]
    section: str
    parent: str
    item: Item | None = None
    subproject: str = ""

    @property
    def state(self) -> str:
        if self.item is not None:
            st = self.item.state
            if st == "done" or not self.done:
                return st
        return "done" if self.done else "todo"

    def summary(self, full: bool = False) -> dict:
        out = {"id": self.id, "title": self.title, "project": self.project, "state": self.state,
               "priority": self.priority, "due": self.due, "tags": self.tags, "path": self.path}
        if self.subproject:
            out["subproject"] = self.subproject
        if self.section:
            out["section"] = self.section
        if self.parent:
            out["parent"] = self.parent
        if full:
            out["frontmatter_done"] = self.done
        return out


@dataclass
class Project:
    id: str
    name: str
    dir: str
    note: str | None
    meta: dict
    status: str
    status_from_folder: bool
    priority: str | None
    tags: list[str]
    start: str | None
    end: str | None
    done: bool
    goal: str
    items: list[Item]
    tasks: list[Task]
    notes: list[str]
    subprojects: list[str] = field(default_factory=list)

    def progress(self) -> tuple[int, int]:
        states = [t.state for t in self.tasks] or [i.state for i in self.items]
        states = [s for s in states if s != "cancelled"]
        return sum(s == "done" for s in states), len(states)

    def summary(self) -> dict:
        done, total = self.progress()
        due = sorted(t.due for t in self.tasks if t.due and t.state != "done")
        out = {"id": self.id, "name": self.name, "status": self.status, "status_label": STATUSES.get(self.status),
               "priority": self.priority, "tags": self.tags, "start": self.start, "end": self.end,
               "progress": f"{done}/{total}", "next_due": due[0] if due else None, "note": self.note}
        if self.subprojects:
            out["subprojects"] = self.subprojects
        return out


def _read_text(abs_path: str) -> str:
    with open(abs_path, encoding="utf-8", newline="") as f:
        return f.read()


def parse_checklist(body: str) -> list[Item]:
    items: list[Item] = []
    section = ""
    stack: list[tuple[int, Item]] = []
    in_code = False
    for n, raw in enumerate(body.replace("\r\n", "\n").split("\n")):
        if raw.lstrip().startswith("```"):
            in_code = not in_code
        if in_code:
            continue
        h = _HEADING.match(raw)
        if h:
            title = h.group(2).strip()
            section = title if _norm(title) != _norm(SCOPE_HEADING) else ""
            stack = []
            continue
        m = _CHECK.match(raw)
        if not m:
            continue
        width = len(m.group("indent").replace("\t", "    "))
        name, link, _ = clean_item_text(m.group("text"))
        if not name:
            continue  # the template's empty "- [ ] " placeholder
        item = Item(n, m.group("indent"), m.group("c"), m.group("text"), name, link, section)
        while stack and stack[-1][0] >= width:
            stack.pop()
        if stack:
            item.parent = stack[-1][1]
            stack[-1][1].children.append(item)
        stack.append((width, item))
        items.append(item)
    return items


def _body_section(body: str, heading: str) -> str:
    lines = body.replace("\r\n", "\n").split("\n")
    out, inside, level = [], False, 0
    for line in lines:
        h = _HEADING.match(line)
        if h:
            if inside and len(h.group(1)) <= level:
                break
            if _norm(h.group(2)) == _norm(heading):
                inside, level = True, len(h.group(1))
                continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def _project_dirs(root: str) -> list[tuple[str, str | None]]:
    """(vault-relative project dir, legacy status or None)."""
    base = vault.resolve(PROJECTS_REL, root)
    if not os.path.isdir(base):
        return []
    out = []
    for name in sorted(os.listdir(base)):
        path = os.path.join(base, name)
        if name.startswith(".") or not os.path.isdir(path):
            continue
        if name in LEGACY_FOLDERS:
            for sub in sorted(os.listdir(path)):
                if not sub.startswith(".") and os.path.isdir(os.path.join(path, sub)):
                    out.append((f"{PROJECTS_REL}/{name}/{sub}", LEGACY_FOLDERS[name]))
        else:
            out.append((f"{PROJECTS_REL}/{name}", None))
    return out


def load_project(rel_dir: str, legacy_status: str | None = None, root: str | None = None) -> Project:
    root = os.path.realpath(root or vault.VAULT_ROOT)
    name = rel_dir.rsplit("/", 1)[-1]
    abs_dir = vault.resolve(rel_dir, root, must_exist=True)
    note_rel = f"{rel_dir}/{name}.md"
    meta, body = {}, ""
    if os.path.isfile(os.path.join(abs_dir, name + ".md")):
        _, fm, body, _ = split_note(_read_text(os.path.join(abs_dir, name + ".md")))
        meta = parse_frontmatter(fm)
    else:
        note_rel = None
    raw_status = str(meta.get("status") or "").strip().lower()
    status = raw_status if raw_status in STATUSES else (legacy_status or "do_rozwijania")
    items = parse_checklist(body)
    # Tasks: "<Projekt> - x.md" next to the note, or any note below that links back with project: [[Projekt]].
    tasks, notes, subprojects = [], [], set()
    prefix = name + " - "
    for dirpath, _, files in vault._walk(abs_dir):
        for fname in files:
            if not fname.endswith(".md") or (dirpath == abs_dir and fname == name + ".md"):
                continue
            abs_path = os.path.join(dirpath, fname)
            rel = vault._rel(abs_path, root)
            try:
                _, fm, tbody, _ = split_note(_read_text(abs_path))
            except (OSError, UnicodeDecodeError):
                continue
            tmeta = parse_frontmatter(fm)
            linked = _norm(_link_target(tmeta.get("project"))) == _norm(name)
            inner = os.path.relpath(dirpath, abs_dir).split(os.sep)
            subproject = "" if inner[0] == "." else inner[0]
            # Plain note folders (e.g. "Pojęcia") are not subprojects: one holds the project's own files or <folder>.md.
            if subproject and (linked or fname.startswith(prefix) or (len(inner) == 1 and fname == subproject + ".md")):
                subprojects.add(subproject)
            if not (linked or (dirpath == abs_dir and fname.startswith(prefix))):
                notes.append(rel)
                continue
            stem = fname[:-3]
            title = stem[len(prefix):] if stem.startswith(prefix) else stem
            section = parent = ""
            for line in tbody.replace("\r\n", "\n").split("\n")[:40]:
                if line.startswith("Sekcja:"):
                    section = line.split(":", 1)[1].strip()
                elif line.startswith("Zadanie nadrzędne:"):
                    parent = line.split(":", 1)[1].strip()
            tid = str(tmeta.get("id") or "") or stable_id("task", f"{name}/{stem}")
            tasks.append(Task(tid, rel, title, name, tmeta, tmeta.get("done") is True, parse_priority(tmeta.get("priority")),
                              parse_date(tmeta.get("due")), _tags(tmeta.get("tags")), section, parent,
                              subproject=subproject))
    by_stem = {_norm(t.path.rsplit("/", 1)[-1][:-3]): t for t in tasks}
    by_title = {}
    for t in tasks:
        by_title.setdefault(_norm(t.title), t)
    for item in items:
        t = by_stem.get(_norm(item.link or "")) or by_title.get(_norm(item.name))
        if t is not None and t.item is None:
            t.item = item
            t.section = t.section or item.section
            if item.parent and not t.parent:
                t.parent = item.parent.name
    pid = str(meta.get("id") or "") or stable_id("project", name)
    return Project(pid, name, rel_dir, note_rel, meta, status, raw_status not in STATUSES,
                   parse_priority(meta.get("priority")), _tags(meta.get("tags")),
                   parse_date(meta.get("start date")), parse_date(meta.get("end date")), meta.get("done") is True,
                   _body_section(body, "Cel"), items, tasks, notes, sorted(subprojects))


def load_all(root: str | None = None) -> list[Project]:
    return [load_project(d, legacy, root) for d, legacy in _project_dirs(root or vault.VAULT_ROOT)]


def find_project(ref: str, projects: list[Project]) -> Project:
    ref_n = _norm(_link_target(ref))
    for p in projects:
        if ref_n in (p.id, _norm(p.name)):
            return p
    hits = [p for p in projects if ref_n and ref_n in _norm(p.name)]
    if len(hits) == 1:
        return hits[0]
    owners = [p for p in projects if ref_n in {_norm(s) for s in p.subprojects}]
    if owners:
        raise ProjectError(f"„{ref}” to podprojekt w: {', '.join(p.name for p in owners)}. Ta operacja działa na całym "
                           "projekcie; taski podprojektu zmieniaj przez tasks_create / tasks_update.")
    names = ", ".join(p.name + (f" (podprojekty: {', '.join(p.subprojects)})" if p.subprojects else "")
                      for p in (hits or projects))
    raise ProjectError(f"Nie znam projektu „{ref}”. {'Pasuje kilka' if hits else 'Dostępne'}: {names}")


def find_place(ref: str, projects: list[Project]) -> tuple[Project, str | None]:
    """Like find_project, but the name of a subproject also works -> (its project, subproject).
    Only for reading and placing tasks: completing "Aplikacja urlopowa" must not complete all of FRRR."""
    ref_n = _norm(_link_target(ref))
    if not any(ref_n in (p.id, _norm(p.name)) for p in projects):
        hits = [(p, s) for p in projects for s in p.subprojects if ref_n in (_norm(s), _norm(f"{p.name}/{s}"))]
        if len(hits) == 1:
            return hits[0]
    return find_project(ref, projects), None


def pick_subproject(p: Project, subproject: str | None, root: str) -> str:
    """Folder name inside the project, "" = the project's own folder. Leaving it out is refused when the project
    has subprojects, so a task never lands in the main folder just because nobody thought about it."""
    folders = [d.name for d in os.scandir(vault.resolve(p.dir, root)) if d.is_dir() and not d.name.startswith(".")]
    if subproject is None:
        if p.subprojects:
            raise ProjectError(f"{p.name} ma podprojekty: {', '.join(p.subprojects)}. Podaj subproject: jeden z nich albo "
                               "'' (pusty), jeśli task dotyczy całego projektu. Nic nie zapisałem.")
        return ""
    if not subproject.strip():
        return ""
    for name in folders:
        if _norm(name) == _norm(subproject):
            return name
    raise ProjectError(f"{p.name} nie ma podprojektu „{subproject}”. Dostępne: {', '.join(p.subprojects) or 'brak'}.")


def subproject_section(p: Project, subproject: str) -> str:
    """Checklist section its tasks already use (often named differently than the folder), else the folder name."""
    used = [t.section for t in p.tasks if t.subproject == subproject and t.section]
    return max(used, key=used.count) if subproject and used else subproject


def find_task(ref: str, projects: list[Project], project: str | None = None) -> tuple[Project, Task]:
    pool = [find_place(project, projects)[0]] if project else projects
    ref_n = _norm(_link_target(ref))
    exact, partial = [], []
    for p in pool:
        for t in p.tasks:
            stem = _norm(t.path.rsplit("/", 1)[-1][:-3])
            if ref_n in (t.id, _norm(t.title), stem):
                exact.append((p, t))
            elif ref_n and ref_n in _norm(t.title):
                partial.append((p, t))
    hits = exact or partial
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ProjectError(f"Nie znalazłem tasku „{ref}”" + (f" w projekcie {project}" if project else "") +
                           ". Sprawdź projects_get.")
    raise ProjectError("Pasuje kilka tasków: " + "; ".join(f"{t.title} ({p.name}, id {t.id})" for p, t in hits[:10]) +
                       ". Podaj id albo projekt.")


# ---------------------------------------------------------------- queries

def _today() -> str:
    return date.today().isoformat()


def list_projects(status: str | None = None, tag: str | None = None, root: str | None = None) -> list[dict]:
    out = []
    for p in load_all(root):
        if status and p.status != status:
            continue
        if tag and _norm(tag) not in {_norm(t) for t in p.tags}:
            continue
        out.append(p.summary())
    order = list(STATUSES)
    out.sort(key=lambda s: (order.index(s["status"]), -prank(s["priority"]), s["name"]))
    return out


def project_details(ref: str, root: str | None = None) -> dict:
    p, subproject = find_place(ref, load_all(root))
    tree = []

    def walk(item: Item, depth: int):
        task = next((t for t in p.tasks if t.item is item), None)
        row = {"name": item.name, "state": item.state, "depth": depth}
        if item.section:
            row["section"] = item.section
        if task:
            row.update(task_id=task.id, priority=task.priority, due=task.due)
        tree.append(row)
        for child in item.children:
            walk(child, depth + 1)

    for item in p.items:
        if item.parent is None:
            walk(item, 0)
    loose = [t.summary() for t in p.tasks if t.item is None]
    out = {**p.summary(), "goal": p.goal, "checklist": tree, "tasks": [t.summary() for t in p.tasks],
           "notes": p.notes}
    if subproject:
        out["asked_subproject"] = subproject
    if loose:
        out["tasks_not_in_checklist"] = [t["title"] for t in loose]
    issues = check_consistency(p)
    if issues:
        out["issues"] = issues
    return out


def check_consistency(p: Project) -> list[str]:
    issues = []
    if p.note is None:
        issues.append("Projekt nie ma notatki głównej.")
    if p.status_from_folder:
        issues.append("Status wynika z folderu, brak pola status.")
    for t in p.tasks:
        if t.item is not None and (t.item.state == "done") != t.done:
            issues.append(f"„{t.title}”: done={t.done} w pliku, a w checkliście [{t.item.char}].")
        if t.item is None and p.note:
            issues.append(f"„{t.title}”: brak w checkliście projektu.")
        if t.meta.get("due") not in (None, "") and t.due is None:
            issues.append(f"„{t.title}”: nieczytelna data due={t.meta.get('due')!r}.")
    return issues


def tasks_due(days: int = 7, include_undated: bool = False, status: str | None = None,
              root: str | None = None) -> dict:
    today = _today()
    limit = date.fromordinal(date.today().toordinal() + max(0, days)).isoformat()
    overdue, upcoming, undated = [], [], []
    for p in load_all(root):
        if p.status == "zakonczony" or (status and p.status != status):
            continue
        for t in p.tasks:
            if t.state in ("done", "cancelled"):
                continue
            s = t.summary()
            if not t.due:
                if include_undated:
                    undated.append(s)
            elif t.due[:10] < today:
                overdue.append(s)
            elif t.due[:10] <= limit:
                upcoming.append(s)
    key = lambda s: (s["due"] or "", -prank(s["priority"]))
    out = {"today": today, "overdue": sorted(overdue, key=key), "upcoming": sorted(upcoming, key=key)}
    if include_undated:
        out["undated"] = sorted(undated, key=lambda s: -prank(s["priority"]))
    return out


# ---------------------------------------------------------------- changes

@dataclass
class Change:
    path: str                 # vault-relative
    before: str | None        # None = new file
    after: str | None         # None = no content change (pure move)
    move_to: str | None = None
    note: str = ""

    def as_edit(self) -> dict:
        return {"path": self.path, "before_sha": sha(self.before) if self.before is not None else None,
                "content": self.after, "note": self.note, "diff": short_diff(self.before, self.after)}


def short_diff(before: str | None, after: str | None, limit: int = 24) -> str:
    if after is None:
        return ""
    if before is None:
        return "(nowy plik)\n" + "\n".join(after.splitlines()[:limit])
    lines = [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
             if not l.startswith(("---", "+++", "@@"))]
    return "\n".join(lines[:limit]) + ("\n…" if len(lines) > limit else "")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Batch:
    """Collects changes; the same file can be changed several times in one batch."""

    def __init__(self, root: str | None = None):
        self.root = os.path.realpath(root or vault.VAULT_ROOT)
        self.changes: dict[str, Change] = {}
        self.moves: list[tuple[str, str]] = []

    def text(self, rel: str) -> str | None:
        if rel in self.changes:
            return self.changes[rel].after
        path = vault.resolve(rel, self.root)
        return _read_text(path) if os.path.isfile(path) else None

    def put(self, rel: str, after: str, note: str = ""):
        if rel in self.changes:
            ch = self.changes[rel]
            ch.after = after
            if note and note not in ch.note:
                ch.note = f"{ch.note}; {note}" if ch.note else note
            return
        path = vault.resolve(rel, self.root)
        before = _read_text(path) if os.path.isfile(path) else None
        if before == after:
            return
        self.changes[rel] = Change(rel, before, after, note=note)

    def edits(self) -> list[dict]:
        return [c.as_edit() for c in self.changes.values() if c.after != c.before]

    def apply(self) -> list[str]:
        """Check every file first, then write all; refuses the whole batch on any conflict."""
        for c in self.changes.values():
            path = vault.resolve(c.path, self.root)
            current = _read_text(path) if os.path.isfile(path) else None
            if current != c.before:
                raise ProjectError(f"Plik {c.path} zmienił się w międzyczasie (pewnie edycja w Obsidianie). "
                                   "Nic nie zapisałem, spróbuj jeszcze raz.")
        for src, dst in self.moves:
            if os.path.exists(vault.resolve(dst, self.root)):
                raise ProjectError(f"Cel już istnieje: {dst}")
        written = []
        for c in self.changes.values():
            if c.after is None or c.after == c.before:
                continue
            write_atomic(vault.resolve(c.path, self.root), c.after)
            written.append(c.path)
        for src, dst in self.moves:
            os.makedirs(os.path.dirname(vault.resolve(dst, self.root)), exist_ok=True)
            os.replace(vault.resolve(src, self.root), vault.resolve(dst, self.root))
            written.append(f"{src} → {dst}")
        return written


def write_atomic(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


# ---------------------------------------------------------------- note editing helpers

TASK_ORDER = ("id", "priority", "aliases", "tags", "done", "due", "project", "completed")
PROJECT_ORDER = ("id", "status", "priority", "aliases", "tags", "done", "start date", "end date")


def _update_fm_text(text: str, updates: dict, order: tuple) -> str:
    bom, fm, body, nl = split_note(text)
    if not fm:
        fm = []
    return join_note(bom, set_frontmatter(fm, updates, order), body, nl)


def _set_checkbox(text: str, line_no: int, char: str | None = None, new_text: str | None = None) -> str:
    bom, fm, body, nl = split_note(text)
    lines = body.split(nl)
    m = _CHECK.match(lines[line_no].rstrip("\r"))
    if not m:
        raise ProjectError("Checklista projektu zmieniła się w trakcie, spróbuj jeszcze raz.")
    lines[line_no] = f"{m.group('indent')}- [{char if char is not None else m.group('c')}] " + (
        new_text if new_text is not None else m.group("text"))
    return join_note(bom, fm, nl.join(lines), nl)


def _item_label(project: str, title: str) -> str:
    return f"[[{project} - {title}|{title}]]"


def _subtree_end(lines: list[str], line_no: int) -> int:
    """Index after the last line belonging to the checkbox at line_no (its nested items)."""
    m = _CHECK.match(lines[line_no])
    width = len(m.group("indent").replace("\t", "    "))
    i = line_no + 1
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            break
        cm = _CHECK.match(line)
        lead = len(line) - len(line.lstrip(" \t"))
        if cm and len(cm.group("indent").replace("\t", "    ")) <= width:
            break
        if not cm and len(line[:lead].replace("\t", "    ")) <= width:
            break
        i += 1
    return i


def _insert_item(text: str, project: str, title: str, section: str | None, parent: Item | None,
                 char: str = " ") -> str:
    """Add "- [ ] [[P - title|title]]" under the parent item, at the end of a section, or in a new section."""
    bom, fm, body, nl = split_note(text)
    lines = body.split(nl)
    label = _item_label(project, title)
    if parent is not None:
        indent = parent.indent + ("\t" if "\t" in parent.indent or not parent.indent else "  ")
        if parent.children:
            indent = parent.children[0].indent
        at = _subtree_end(lines, parent.line)
        lines.insert(at, f"{indent}- [{char}] {label}")
        return join_note(bom, fm, nl.join(lines), nl)
    sec_key = _section_key(section or "")
    heads = [(i, _HEADING.match(l)) for i, l in enumerate(lines)]
    heads = [(i, h) for i, h in heads if h]
    target = None
    for i, h in heads:
        if sec_key and _section_key(h.group(2)) == sec_key:
            target = (i, len(h.group(1)))
            break
    if target is None:
        scope = next(((i, len(h.group(1))) for i, h in heads if _norm(h.group(2)) == _norm(SCOPE_HEADING)), None)
        if not sec_key and scope is not None:
            target = scope
        else:
            # New section inside "Zakres obowiązków" (created when missing), numbered like the others.
            if scope is None:
                notes_at = next((i for i, h in heads if _norm(h.group(2)) == "notatki"), len(lines))
                lines[notes_at:notes_at] = ["## " + SCOPE_HEADING, ""]
                heads = [(i, _HEADING.match(l)) for i, l in enumerate(lines)]
                heads = [(i, h) for i, h in heads if h]
                scope = next((i, len(h.group(1))) for i, h in heads if _norm(h.group(2)) == _norm(SCOPE_HEADING))
            end = next((i for i, h in heads if i > scope[0] and len(h.group(1)) <= scope[1]), len(lines))
            subs = [h for i, h in heads if scope[0] < i < end and len(h.group(1)) == scope[1] + 1]
            num = f"{len(subs) + 1}. " if all(re.match(r"\d+\.", h.group(2)) for h in subs) else ""
            while end > scope[0] + 1 and not lines[end - 1].strip():
                end -= 1
            block = ["", "#" * (scope[1] + 1) + f" {num}{section or 'Do sklasyfikowania'}", "", f"- [{char}] {label}"]
            lines[end:end] = block
            return join_note(bom, fm, nl.join(lines), nl)
    start, level = target
    end = next((i for i, h in heads if i > start and len(h.group(1)) <= level), len(lines))
    # After the last checkbox of the section (subsections of a scope heading count as its end).
    sub = next((i for i, h in heads if start < i < end), end)
    last = None
    for i in range(start + 1, sub):
        if _CHECK.match(lines[i]):
            last = i
    if last is not None:
        while last + 1 < sub and _CHECK.match(lines[last + 1]):
            last += 1
        if re.fullmatch(r"\s*- \[ \]\s*", lines[last]):
            lines[last] = f"- [{char}] {label}"  # the template's empty "- [ ] " placeholder
            return join_note(bom, fm, nl.join(lines), nl)
        at = last + 1
    else:
        at = start + 1
        if at >= len(lines) or lines[at].strip():
            lines.insert(at, "")
        at += 1
    lines.insert(at, f"- [{char}] {label}")
    return join_note(bom, fm, nl.join(lines), nl)


def _remove_item(text: str, item: Item) -> tuple[str, list[str]]:
    """Remove the checkbox (and its nested lines); returns the new text and the removed lines."""
    bom, fm, body, nl = split_note(text)
    lines = body.split(nl)
    end = _subtree_end(lines, item.line)
    removed = lines[item.line:end]
    del lines[item.line:end]
    return join_note(bom, fm, nl.join(lines), nl), removed


def _task_body(project: str, title: str, section: str, parent: str, description: str, criteria: list[str],
               char: str = " ") -> str:
    lines = [f"# {title}", "", f"Projekt: [[{project}]]"]
    if section:
        lines.append(f"Sekcja: {section}")
    if parent:
        lines.append(f"Zadanie nadrzędne: {parent}")
    lines += ["", "## Zadanie", "", f"- [{char}] {title}", "", "## Opis", ""]
    lines += [f"- {l}" if not l.startswith(("-", "#", ">")) else l for l in (description or "").splitlines() if l.strip()] or ["- "]
    lines += ["", "## Kryteria ukończenia", ""]
    lines += [f"- [ ] {c}" for c in criteria if c.strip()] or ["- [ ] "]
    lines += ["", "## Źródło", "", f"- Plik: [[{project}]]", ""]
    return "\n".join(lines)


def _replace_section(body: str, heading: str, new_lines: list[str], nl: str) -> str:
    lines = body.split(nl)
    for i, line in enumerate(lines):
        h = _HEADING.match(line)
        if h and _norm(h.group(2)) == _norm(heading):
            end = next((j for j in range(i + 1, len(lines)) if (hh := _HEADING.match(lines[j])) and
                        len(hh.group(1)) <= len(h.group(1))), len(lines))
            lines[i + 1:end] = ["", *new_lines, ""]
            return nl.join(lines)
    while lines and not lines[-1].strip():
        lines.pop()
    lines += ["", f"## {heading}", "", *new_lines, ""]
    return nl.join(lines)


def _set_body_line(body: str, prefix: str, value: str, nl: str, after: str = "Projekt:") -> str:
    lines = body.split(nl)
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            if value:
                lines[i] = f"{prefix} {value}"
            else:
                del lines[i]
            return nl.join(lines)
    if value:
        at = next((i + 1 for i, l in enumerate(lines) if l.startswith(after)), None)
        if at is None:
            at = next((i + 1 for i, l in enumerate(lines) if l.startswith("Projekt:")), 0)
        lines.insert(at, f"{prefix} {value}")
    return nl.join(lines)


def _valid_name(name: str, what: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())
    if not name or len(name) > 120:
        raise ProjectError(f"Podaj nazwę {what} (do 120 znaków).")
    if _BAD_NAME.search(name) or name.startswith("."):
        raise ProjectError(f"Nazwa {what} nie może zawierać znaków \\ / : * ? \" < > | # ^ [ ]")
    return name


def _valid_status(status: str) -> str:
    s = (status or "").strip().lower().replace(" ", "_")
    s = {"w trakcie": "w_trakcie", "zakończony": "zakonczony", "zakonczone": "zakonczony"}.get(s, s)
    if s not in STATUSES:
        raise ProjectError(f"Nieznany status „{status}”. Dozwolone: {', '.join(STATUSES)}")
    return s


def _valid_priority(value) -> str:
    p = parse_priority(value)
    if p is None:
        raise ProjectError("Priorytet: lowest, low, normal, medium, high albo highest (jak w pluginie Tasks).")
    return p


def _valid_date(value, what: str) -> str | None:
    if value in (None, ""):
        return None
    d = parse_date(value)
    if d is None:
        raise ProjectError(f"{what}: podaj datę jako RRRR-MM-DD (opcjonalnie z godziną HH:MM).")
    return d


def _new_id(kind: str, key: str, taken: set[str]) -> str:
    i, out = 0, stable_id(kind, key)
    while out in taken:
        i += 1
        out = stable_id(kind, f"{key}#{i}")
    return out


# ---------------------------------------------------------------- operations

def op_create_project(batch: Batch, projects: list[Project], name: str, status: str = "do_rozwijania",
                      priority=None, tags=None, start=None, end=None, goal: str = "", sections=None,
                      assumptions=None) -> dict:
    name = _valid_name(name, "projektu")
    if any(_norm(p.name) == _norm(name) for p in projects):
        raise ProjectError(f"Projekt „{name}” już istnieje.")
    status = _valid_status(status)
    rel_dir = f"{PROJECTS_REL}/{name}"
    if batch.text(f"{rel_dir}/{name}.md") is not None or os.path.exists(vault.resolve(rel_dir, batch.root)):
        raise ProjectError(f"Folder {rel_dir} już istnieje.")
    pid = _new_id("project", name, {p.id for p in projects})
    fm = set_frontmatter([], {
        "id": pid, "status": status, "priority": _valid_priority(priority) if priority not in (None, "") else DEFAULT_PRIORITY,
        "tags": _tags(tags), "done": status == "zakonczony",
        "start date": _valid_date(start, "Start") or _today(), "end date": _valid_date(end, "Koniec")})
    body = [f"# {name}", "", "## Cel", ""]
    body += [f"- {l.lstrip('- ')}" for l in (goal or "").splitlines() if l.strip()] or ["- "]
    body += ["", "## Kluczowe założenia", ""]
    body += [f"- {a}" for a in (assumptions or []) if str(a).strip()] or ["- "]
    body += ["", "## " + SCOPE_HEADING, ""]
    for i, sec in enumerate(sections or ["Do sklasyfikowania"], 1):
        body += [f"### {i}. {sec}", "", "- [ ] ", ""]
    body += ["## Notatki", "", "- ", ""]
    batch.put(f"{rel_dir}/{name}.md", join_note("", fm, "\n".join(body), "\n"), "nowy projekt")
    return {"project": name, "id": pid, "path": f"{rel_dir}/{name}.md"}


def op_create_task(batch: Batch, projects: list[Project], project: str, title: str, section: str = "",
                   parent: str = "", priority=None, due=None, tags=None, description: str = "",
                   criteria=None, state: str = "todo", subproject: str | None = None) -> dict:
    p, named = find_place(project, projects)
    title = _valid_name(title, "tasku")
    subproject = pick_subproject(p, subproject or named or subproject, batch.root)
    stem = f"{p.name} - {title}"
    rel = "/".join(x for x in (p.dir, subproject, f"{stem}.md") if x)
    if batch.text(rel) is not None or any(_norm(t.title) == _norm(title) for t in p.tasks):
        raise ProjectError(f"Task „{title}” już jest w projekcie {p.name}.")
    if state not in STATE_CHARS:
        raise ProjectError(f"Nieznany stan „{state}”. Dozwolone: {', '.join(STATE_CHARS)}")
    parent_item = None
    if parent:
        cands = [i for i in p.items if _norm(i.name) == _norm(_link_target(parent)) or _norm(i.link or "") == _norm(parent)]
        if not cands:
            raise ProjectError(f"W checkliście {p.name} nie ma zadania nadrzędnego „{parent}”.")
        parent_item = cands[0]
        section = section or parent_item.section
        parent = parent_item.name
    section = section or subproject_section(p, subproject)
    tid = _new_id("task", f"{p.name}/{stem}", {t.id for pp in projects for t in pp.tasks})
    fm = set_frontmatter([], {
        "id": tid, "priority": _valid_priority(priority) if priority not in (None, "") else (p.priority or DEFAULT_PRIORITY),
        "tags": _tags(tags) if tags is not None else p.tags, "done": state == "done",
        "due": _valid_date(due, "Termin"), "project": f"[[{p.name}]]"})
    batch.put(rel, join_note("", fm, _task_body(p.name, title, section, parent, description,
                                                [str(c) for c in (criteria or [])], STATE_CHARS[state]), "\n"), "nowy task")
    if p.note:
        note_text = batch.text(p.note)
        # Re-parse: an earlier change in this batch may have moved the lines.
        cur = parse_checklist(split_note(note_text)[2])
        pi = next((i for i in cur if parent_item and i.line == parent_item.line), None) if parent_item else None
        if parent_item and pi is None:
            pi = next((i for i in cur if i.name == parent_item.name), None)
        batch.put(p.note, _insert_item(note_text, p.name, title, section, pi, STATE_CHARS[state]), "checklista")
    return {"task": title, "id": tid, "project": p.name, "subproject": subproject, "path": rel}


def _current_item(batch: Batch, p: Project, task: Task) -> Item | None:
    if not p.note or task.item is None:
        return None
    cur = parse_checklist(split_note(batch.text(p.note))[2])
    stem = _norm(task.path.rsplit("/", 1)[-1][:-3])
    return next((i for i in cur if _norm(i.link or "") == stem), None) or next(
        (i for i in cur if _norm(i.name) == _norm(task.title)), None)


def _set_task_file_checkbox(text: str, title: str, char: str, new_title: str | None = None) -> str:
    bom, fm, body, nl = split_note(text)
    lines = body.split(nl)
    inside = False
    for i, line in enumerate(lines):
        h = _HEADING.match(line)
        if h:
            inside = _norm(h.group(2)) == "zadanie"
            continue
        m = _CHECK.match(line)
        if inside and m:
            name = clean_item_text(m.group("text"))[0]
            if _norm(name) == _norm(title):
                rest = m.group("text")[len(name):] if m.group("text").startswith(name) else ""
                lines[i] = f"{m.group('indent')}- [{char}] {new_title or name}{rest}"
                break
    return join_note(bom, fm, nl.join(lines), nl)


def op_set_task_state(batch: Batch, projects: list[Project], task: str, state: str, project: str | None = None) -> dict:
    p, t = find_task(task, projects, project)
    if state not in STATE_CHARS:
        raise ProjectError(f"Nieznany stan „{state}”. Dozwolone: {', '.join(STATE_CHARS)}")
    char = STATE_CHARS[state]
    updates = {"done": state == "done"}
    text = batch.text(t.path)
    meta = parse_frontmatter(split_note(text)[1])
    if state == "done":
        updates["completed"] = meta.get("completed") and parse_date(meta.get("completed")) or _today()
    elif "completed" in meta:
        updates["completed"] = None
    text = _update_fm_text(text, updates, TASK_ORDER)
    batch.put(t.path, _set_task_file_checkbox(text, t.title, char), STATE_LABELS[state])
    item = _current_item(batch, p, t)
    if item is not None:
        batch.put(p.note, _set_checkbox(batch.text(p.note), item.line, char), f"„{t.title}”: {STATE_LABELS[state]}")
    return {"task": t.title, "project": p.name, "state": state}


def op_update_task(batch: Batch, projects: list[Project], task: str, project: str | None = None,
                   **fields) -> dict:
    """fields: title, priority, due, tags, add_tags, remove_tags, section, parent, description, criteria,
    state, move_to_project, subproject (in the target project when moving)."""
    p, t = find_task(task, projects, project)
    changed = []
    target, named = find_place(fields["move_to_project"], projects) if fields.get("move_to_project") else (p, None)
    subproject = fields.get("subproject")
    if subproject is None:
        subproject = named
    if target.id != p.id or subproject is not None:
        subproject = pick_subproject(target, subproject, batch.root)
    if target.id == p.id and subproject not in (None, t.subproject):
        if subproject and not fields.get("section") and not fields.get("parent"):
            fields["section"] = subproject_section(p, subproject)
    elif target.id == p.id:
        subproject = None  # already there
    if fields.get("state"):
        op_set_task_state(batch, projects, t.id, fields["state"], p.name)
        changed.append("stan")
    text = batch.text(t.path)
    bom, fm, body, nl = split_note(text)
    updates = {}
    if "priority" in fields and fields["priority"] not in (None, ""):
        updates["priority"] = _valid_priority(fields["priority"])
    if "due" in fields:
        updates["due"] = _valid_date(fields["due"], "Termin")
    tags = list(t.tags)
    if fields.get("tags") is not None:
        tags = _tags(fields["tags"])
    for tag in _tags(fields.get("add_tags")):
        if tag not in tags:
            tags.append(tag)
    remove = {_norm(x) for x in _tags(fields.get("remove_tags"))}
    tags = [x for x in tags if _norm(x) not in remove]
    if tags != t.tags:
        updates["tags"] = tags
    if updates:
        fm = set_frontmatter(fm, updates, TASK_ORDER)
        changed += list(updates)
    if fields.get("description") is not None:
        desc = [f"- {l}" if not l.lstrip().startswith(("-", "#", ">", "*")) else l
                for l in str(fields["description"]).splitlines() if l.strip()] or ["- "]
        body = _replace_section(body, "Opis", desc, nl)
        changed.append("opis")
    if fields.get("criteria") is not None:
        crit = [f"- [ ] {c}" for c in fields["criteria"] if str(c).strip()] or ["- [ ] "]
        body = _replace_section(body, "Kryteria ukończenia", crit, nl)
        changed.append("kryteria")
    batch.put(t.path, join_note(bom, fm, body, nl), ", ".join(changed))

    # Placement in the checklist: section / parent.
    if (fields.get("section") or fields.get("parent")) and p.note:
        item = _current_item(batch, p, t)
        note_text = batch.text(p.note)
        removed = []
        if item is not None:
            note_text, removed = _remove_item(note_text, item)
        char = item.char if item is not None else STATE_CHARS[t.state]
        cur = parse_checklist(split_note(note_text)[2])
        parent_item = None
        section = fields.get("section") or ""
        if fields.get("parent"):
            parent_item = next((i for i in cur if _norm(i.name) == _norm(_link_target(fields["parent"]))), None)
            if parent_item is None:
                raise ProjectError(f"W checkliście {p.name} nie ma zadania „{fields['parent']}”.")
            section = parent_item.section
        note_text = _insert_item(note_text, p.name, t.title, section, parent_item, char)
        if len(removed) > 1:  # keep the task's own sub-items under it
            cur = parse_checklist(split_note(note_text)[2])
            new_item = next(i for i in cur if _norm(i.name) == _norm(t.title))
            b2, f2, body2, nl2 = split_note(note_text)
            lines = body2.split(nl2)
            base = len(removed[0]) - len(removed[0].lstrip(" \t"))
            sub = [new_item.indent + l[base:] for l in removed[1:]]
            lines[new_item.line + 1:new_item.line + 1] = sub
            note_text = join_note(b2, f2, nl2.join(lines), nl2)
        batch.put(p.note, note_text, f"„{t.title}” przeniesiony w checkliście")
        tb, tf, tbody, tnl = split_note(batch.text(t.path))
        tbody = _set_body_line(tbody, "Sekcja:", section, tnl)
        tbody = _set_body_line(tbody, "Zadanie nadrzędne:", parent_item.name if parent_item else "", tnl, after="Sekcja:")
        batch.put(t.path, join_note(tb, tf, tbody, tnl))
        changed.append("miejsce w checkliście")

    if fields.get("title") and _norm(fields["title"]) != _norm(t.title):
        new_title = _valid_name(fields["title"], "tasku")
        rename_task(batch, p, t, new_title)
        changed.append("nazwa")
    if target.id != p.id:
        move_task(batch, projects, p, t, target, subproject)
        changed.append("projekt")
    elif subproject is not None:
        src = next((dst for s, dst in batch.moves if s == t.path), t.path)  # renamed in the same call
        dst = "/".join(x for x in (p.dir, subproject, src.rsplit("/", 1)[-1]) if x)
        if src == t.path:
            _queue_move(batch, src, dst)
        else:
            batch.moves[batch.moves.index((t.path, src))] = (t.path, dst)
            batch.changes[t.path].move_to = dst
        changed.append("podprojekt")
    if not changed:
        raise ProjectError("Nie podano nic do zmiany.")
    return {"task": fields.get("title") or t.title, "project": p.name, "changed": changed}


def _rewrite_name_links(batch: Batch, old_stem: str, new_stem: str, new_alias: str | None, scope_rel: str):
    """[[old_stem]] / [[old_stem|x]] -> new name in every note under scope_rel."""
    pat = re.compile(r"\[\[" + re.escape(old_stem) + r"(?=[\]|#])")
    for dirpath, _, files in vault._walk(vault.resolve(scope_rel, batch.root)):
        for fname in files:
            if not fname.endswith(".md"):
                continue
            rel = vault._rel(os.path.join(dirpath, fname), batch.root)
            text = batch.text(rel)
            if text and pat.search(text):
                batch.put(rel, pat.sub("[[" + new_stem, text), "linki")


def rename_task(batch: Batch, p: Project, t: Task, new_title: str):
    old_stem = t.path.rsplit("/", 1)[-1][:-3]
    new_stem = f"{p.name} - {new_title}"
    new_rel = t.path.rsplit("/", 1)[0] + f"/{new_stem}.md"
    if batch.text(new_rel) is not None:
        raise ProjectError(f"Plik {new_rel} już istnieje.")
    item = _current_item(batch, p, t)
    text = batch.text(t.path)
    bom, fm, body, nl = split_note(text)
    body = re.sub(r"^# .*$", f"# {new_title}", body, count=1, flags=re.M)
    text = _set_task_file_checkbox(join_note(bom, fm, body, nl), t.title, STATE_CHARS[t.state], new_title)
    _rewrite_name_links(batch, old_stem, new_stem, new_title, ROOT_REL)
    if item is not None:
        note = batch.text(p.note)
        cur = parse_checklist(split_note(note)[2])
        item = next((i for i in cur if i.line == item.line), item)
        batch.put(p.note, _set_checkbox(note, item.line, None, _item_label(p.name, new_title)), "nazwa tasku")
    # The rename: new file with the content, old file emptied by a move.
    batch.put(t.path, text, "nazwa")
    _queue_move(batch, t.path, new_rel)


def _queue_move(batch: Batch, src: str, dst: str):
    ch = batch.changes.get(src)
    if ch is not None:
        ch.move_to = dst
    batch.moves.append((src, dst))


def move_task(batch: Batch, projects: list[Project], p: Project, t: Task, target: Project, subproject: str = ""):
    if any(_norm(x.title) == _norm(t.title) for x in target.tasks):
        raise ProjectError(f"Projekt {target.name} ma już task „{t.title}”.")
    item = _current_item(batch, p, t)
    char = item.char if item is not None else STATE_CHARS[t.state]
    if item is not None:
        note, _ = _remove_item(batch.text(p.note), item)
        batch.put(p.note, note, f"„{t.title}” przeniesiony do {target.name}")
    text = _update_fm_text(batch.text(t.path), {"project": f"[[{target.name}]]"}, TASK_ORDER)
    bom, fm, body, nl = split_note(text)
    body = body.replace(f"[[{p.name}]]", f"[[{target.name}]]")
    section = subproject_section(target, subproject)
    body = _set_body_line(body, "Sekcja:", section, nl)
    body = _set_body_line(body, "Zadanie nadrzędne:", "", nl)
    old_stem = t.path.rsplit("/", 1)[-1][:-3]
    new_stem = f"{target.name} - {t.title}"
    new_rel = "/".join(x for x in (target.dir, subproject, f"{new_stem}.md") if x)
    batch.put(t.path, join_note(bom, fm, body, nl), f"przeniesiony do {target.name}")
    _queue_move(batch, t.path, new_rel)
    _rewrite_name_links(batch, old_stem, new_stem, t.title, ROOT_REL)
    if target.note:
        batch.put(target.note, _insert_item(batch.text(target.note), target.name, t.title, section, None, char), "checklista")


def op_update_project(batch: Batch, projects: list[Project], project: str, **fields) -> dict:
    """fields: status, priority, tags, add_tags, remove_tags, start, end, goal."""
    p = find_project(project, projects)
    note = p.note or f"{p.dir}/{p.name}.md"
    text = batch.text(note)
    if text is None:
        text = join_note("", [], f"# {p.name}\n\n## Cel\n\n- \n\n## {SCOPE_HEADING}\n\n## Notatki\n\n- \n", "\n")
    updates = {}
    if fields.get("status"):
        updates["status"] = _valid_status(fields["status"])
        updates["done"] = updates["status"] == "zakonczony"
        if updates["done"] and not p.end:
            updates["end date"] = _today()
    if fields.get("priority") not in (None, ""):
        updates["priority"] = _valid_priority(fields["priority"])
    tags = list(p.tags)
    if fields.get("tags") is not None:
        tags = _tags(fields["tags"])
    for tag in _tags(fields.get("add_tags")):
        if tag not in tags:
            tags.append(tag)
    remove = {_norm(x) for x in _tags(fields.get("remove_tags"))}
    tags = [x for x in tags if _norm(x) not in remove]
    if tags != p.tags:
        updates["tags"] = tags
    if "start" in fields:
        updates["start date"] = _valid_date(fields["start"], "Start")
    if "end" in fields:
        updates["end date"] = _valid_date(fields["end"], "Koniec")
    if not p.meta.get("id"):
        updates["id"] = p.id
    bom, fm, body, nl = split_note(text)
    if updates:
        fm = set_frontmatter(fm, updates, PROJECT_ORDER)
    if fields.get("goal") is not None:
        body = _replace_section(body, "Cel", [f"- {l.lstrip('- ')}" for l in str(fields["goal"]).splitlines()
                                              if l.strip()] or ["- "], nl)
    if not updates and fields.get("goal") is None:
        raise ProjectError("Nie podano nic do zmiany.")
    batch.put(note, join_note(bom, fm, body, nl), "projekt")
    return {"project": p.name, "changed": [k for k in updates if k != "id"] + (["cel"] if fields.get("goal") is not None else [])}


def op_rename_project(batch: Batch, projects: list[Project], project: str, name: str) -> dict:
    """Folder, project note, "<Projekt> - *.md" files, and links to them in the whole vault."""
    p = find_project(project, projects)
    name = _valid_name(name, "projektu")
    if any(_norm(x.name) == _norm(name) for x in projects if x.dir != p.dir):
        raise ProjectError(f"Projekt „{name}” już istnieje.")
    top = vault.resolve(p.dir, batch.root)
    old = p.name
    if not p.note:
        # The folder was renamed by hand: its note, the only one here with a project status, still has the old name.
        named = [f[:-3] for f in sorted(os.listdir(top)) if f.endswith(".md") and not f.startswith(".")
                 and parse_frontmatter(split_note(batch.text(f"{p.dir}/{f}"))[1]).get("status") in STATUSES]
        if len(named) > 1:
            raise ProjectError(f"W folderze {p.name} kilka notatek wygląda na główną: {', '.join(named)}. Nic nie zmieniłem.")
        old = named[0] if named else old
    stems = {p.name: name, old: name}
    files = []
    for dirpath, _, names in vault._walk(top):
        for fname in names:
            stem, ext = os.path.splitext(fname)
            if (stem == old and dirpath == top and ext == ".md") or stem.startswith(old + " - "):
                stems[stem] = name + stem[len(old):]
                files.append((vault._rel(os.path.join(dirpath, fname), batch.root), stems[stem] + ext))

    def relink(m):
        parts = [stems.get(x, stems[x[:-3]] + ".md" if x.endswith(".md") and x[:-3] in stems else x)
                 for x in m.group(1).split("/")]
        alias = name if m.group(3) == old else m.group(3)
        return f"[[{'/'.join(parts)}{m.group(2) or ''}" + (f"|{alias}" if alias is not None else "") + "]]"

    for dirpath, _, names in vault._walk(batch.root):
        for fname in names:
            if fname.endswith(".md"):
                rel = vault._rel(os.path.join(dirpath, fname), batch.root)
                try:
                    text = batch.text(rel)
                except (OSError, UnicodeDecodeError):
                    continue
                batch.put(rel, re.sub(r"\[\[([^\]|#]+)(#[^\]|]*)?(?:\|([^\]]*))?\]\]", relink, text), "linki")
    note = f"{p.dir}/{old}.md"
    text = batch.text(note)
    if text is not None:
        text = re.sub(rf"^# {re.escape(old)}[ \t]*(?=\r?$)", lambda _: f"# {name}", text, count=1, flags=re.M)
        if not parse_frontmatter(split_note(text)[1]).get("id"):
            text = _update_fm_text(text, {"id": p.id}, PROJECT_ORDER)  # the fallback id comes from the name
        batch.put(note, text, "nazwa")
    for rel, new in files:
        dst = f"{rel.rsplit('/', 1)[0]}/{new}"
        if dst != rel:
            _queue_move(batch, rel, dst)
    if name != p.name:
        _queue_move(batch, p.dir, f"{p.dir.rsplit('/', 1)[0]}/{name}")
    if not batch.moves:
        raise ProjectError(f"Projekt już nazywa się „{name}”.")
    return {"project": name, "old_name": old, "id": p.id, "renamed_files": sum(r.rsplit("/", 1)[-1] != n for r, n in files)}


def op_complete_project(batch: Batch, projects: list[Project], project: str) -> dict:
    p = find_project(project, projects)
    closed = []
    for t in p.tasks:
        if t.state == "cancelled":
            continue
        if t.state != "done" or not t.done:  # ticked in the checklist but not yet in its own note counts too
            op_set_task_state(batch, projects, t.id, "done", p.name)
            if t.state != "done":
                closed.append(t.title)
    if p.note:
        # Checklist lines without their own task file get ticked too.
        text = batch.text(p.note)
        for item in parse_checklist(split_note(text)[2]):
            if item.state not in ("done", "cancelled") and item.name:
                text = _set_checkbox(text, item.line, "x")
                if not any(_norm(item.name) == _norm(c) for c in closed):
                    closed.append(item.name)
        batch.put(p.note, text, "wszystko odhaczone")
    op_update_project(batch, projects, p.name, status="zakonczony", end=p.end or _today())
    return {"project": p.name, "status": "zakonczony", "closed_tasks": closed}


# ---------------------------------------------------------------- generated overviews

def _fmt_inline(t: Task) -> str:
    parts = []
    if t.priority:
        parts.append(f"[priority:: {t.priority}]")
    if t.due:
        parts.append(f"[due:: {t.due}]")
    return ("  " + "  ".join(parts)) if parts else ""


def render_index(projects: list[Project]) -> str:
    lines = ["# Indeks tasków", "", f"Generowane przez Odysseusa: {datetime.now().strftime('%Y-%m-%d %H:%M')}. "
             "Zmiany wprowadzaj w notatkach projektów albo przez agenta.", ""]
    for p in sorted(projects, key=lambda x: (list(STATUSES).index(x.status), x.name)):
        if p.status == "zakonczony" or not (p.items or p.tasks):
            continue
        lines += [f"## [[{p.name}]] · {STATUSES[p.status]}", ""]
        by_item = {id(t.item): t for t in p.tasks if t.item is not None}

        def walk(item: Item, depth: int):
            t = by_item.get(id(item))
            label = f"[[{t.path.rsplit('/', 1)[-1][:-3]}|{t.title}]]" if t else item.name
            lines.append("  " * depth + f"- [{item.char}] {label}" + (_fmt_inline(t) if t else ""))
            for c in item.children:
                walk(c, depth + 1)

        for item in p.items:
            if item.parent is None and item.name:
                walk(item, 0)
        for t in p.tasks:
            if t.item is None:
                lines.append(f"- [{STATE_CHARS[t.state]}] [[{t.path.rsplit('/', 1)[-1][:-3]}|{t.title}]]{_fmt_inline(t)}")
        lines.append("")
    return "\n".join(lines)


def render_todo(projects: list[Project]) -> str:
    lines = ["# Globalna To Do lista", "", f"Generowane przez Odysseusa: {datetime.now().strftime('%Y-%m-%d %H:%M')}.", ""]
    dated, undated = {}, []
    for p in projects:
        if p.status in ("zakonczony", "cisza"):
            continue
        for t in p.tasks:
            if t.state in ("done", "cancelled"):
                continue
            where = p.name + (f" / {t.section}" if t.section else "")
            prio = f" 🔥 {t.priority}" if t.priority else ""
            row = f"- [{STATE_CHARS[t.state]}] [[{t.path.rsplit('/', 1)[-1][:-3]}|{t.title}]]"
            if t.due:
                dated.setdefault(t.due[:10], []).append((-prank(t.priority), f"{row} 📅 {t.due}{prio} — {where}"))
            else:
                undated.append((-prank(t.priority), f"{row}{prio} — {where}"))
    today = _today()
    for day in sorted(dated):
        lines += [f"## {day}" + (" (zaległe)" if day < today else " (dziś)" if day == today else ""), ""]
        lines += [r for _, r in sorted(dated[day])] + [""]
    if undated:
        lines += ["## Bez deadline'u", ""] + [r for _, r in sorted(undated)] + [""]
    return "\n".join(lines)


def refresh_overviews(root: str | None = None) -> list[str]:
    """Rewrite the two generated notes when their content (ignoring the timestamp) changed."""
    projects = load_all(root)
    out = []
    for rel, text in ((INDEX_REL, render_index(projects)), (TODO_REL, render_todo(projects))):
        path = vault.resolve(rel, root)
        old = _read_text(path) if os.path.isfile(path) else ""
        strip = lambda s: re.sub(r"Generowane przez Odysseusa: [^.]*\.", "", s)
        if strip(old) != strip(text):
            write_atomic(path, text)
            out.append(rel)
    return out


# ---------------------------------------------------------------- one-off cleanup

def _template_texts() -> dict[str, str]:
    project = "\n".join([
        "---", "id:", "status: do_rozwijania", "priority: normal", "aliases:", "tags:", "done: false",
        'start date: "{{date}}"', "end date:", "---", "", "# {{title}}", "", "## Cel", "", "- ", "",
        "## Kluczowe założenia", "", "- ", "", "## " + SCOPE_HEADING, "", "### 1. Do sklasyfikowania", "", "- [ ] ", "",
        "## Notatki", "", "- ", ""])
    task = "\n".join([
        "---", "id:", "priority: normal", "aliases:", "tags:", "done: false", "due:", 'project: "[[{{project}}]]"', "---", "",
        "# {{title}}", "", "Projekt: [[{{project}}]]", "Sekcja: {{section}}", "", "## Zadanie", "", "- [ ] {{title}}", "",
        "## Opis", "", "- ", "", "## Kryteria ukończenia", "", "- [ ] ", "", "## Źródło", "", "- Plik: [[{{project}}]]", ""])
    basic = "\n".join([
        "---", "priority: normal", "aliases:", "tags:", "done: false", 'start date: "{{date}}"', "end date:", "---",
        "### " + SCOPE_HEADING, "#### 1. ", "- [ ] ", ""])
    return {f"{TEMPLATES_REL}/Project Template.md": project, f"{TEMPLATES_REL}/Task Template.md": task,
            f"{TEMPLATES_REL}/Basic To Do Template.md": basic}


def _bases() -> dict[str, str]:
    tasks = """formulas:
  waga: if(priority == "highest", 6, if(priority == "high", 5, if(priority == "medium", 4, if(priority == "low", 2, if(priority == "lowest", 1, 3)))))
  dni do terminu: if(due, (date(due) - today()).days.round(), "")
views:
  - type: table
    name: Aktywne wg projektu
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - project
        - done != true
    groupBy:
      property: project
      direction: ASC
    order:
      - file.name
      - priority
      - due
      - formula.dni do terminu
    sort:
      - property: formula.waga
        direction: DESC
      - property: due
        direction: ASC
  - type: table
    name: Wg priorytetu
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - project
        - done != true
    groupBy:
      property: formula.waga
      direction: DESC
    order:
      - file.name
      - project
      - due
    sort:
      - property: due
        direction: ASC
  - type: table
    name: Wszystkie taski
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - project
    groupBy:
      property: project
      direction: ASC
    order:
      - file.name
      - priority
      - due
      - done
      - completed
"""
    projects = """formulas:
  waga: if(priority == "highest", 6, if(priority == "high", 5, if(priority == "medium", 4, if(priority == "low", 2, if(priority == "lowest", 1, 3)))))
views:
  - type: table
    name: Projekty wg statusu
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - status
    groupBy:
      property: status
      direction: ASC
    order:
      - file.name
      - priority
      - tags
      - start date
      - end date
    sort:
      - property: formula.waga
        direction: DESC
  - type: cards
    name: W trakcie
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - status == "w_trakcie"
    order:
      - file.name
      - priority
      - end date
"""
    deadlines = """formulas:
  waga: if(priority == "highest", 6, if(priority == "high", 5, if(priority == "medium", 4, if(priority == "low", 2, if(priority == "lowest", 1, 3)))))
  dni do terminu: if(due, (date(due) - today()).days.round(), "")
views:
  - type: table
    name: Najbliższe terminy
    filters:
      and:
        - file.inFolder("Projekty/projekty_2025-2026/Projects")
        - project
        - due
        - done != true
    order:
      - file.name
      - project
      - due
      - formula.dni do terminu
      - priority
    sort:
      - property: due
        direction: ASC
"""
    return {f"{ROOT_REL}/DB/Tasks.base": tasks, f"{ROOT_REL}/DB/Projekty.base": projects,
            f"{ROOT_REL}/DB/Deadlines.base": deadlines}


def cleanup_plan(root: str | None = None, invert_numeric: bool = False) -> dict:
    """The one-off cleanup as edits (+ the flattening moves). Nothing is written here.
    Priorities become Tasks-plugin words. Old numeric ones are read as 5 = highest, or as 1 = highest
    (the old Bases view sorted ascending) when invert_numeric is set."""
    root = os.path.realpath(root or vault.VAULT_ROOT)
    batch = Batch(root)
    projects = load_all(root)
    report = {"numeric": 0, "ids": 0, "status": 0, "done_sync": [], "missing_notes": [], "tags": {},
              "loose": [], "checklist_missing": []}
    tag_count: dict[str, int] = {}
    for p in projects:
        note = p.note or f"{p.dir}/{p.name}.md"
        text = batch.text(note)
        if text is None:
            report["missing_notes"].append(p.name)
            others = ", ".join(f"[[{n.rsplit('/', 1)[-1][:-3]}]]" for n in p.notes[:10])
            body = f"# {p.name}\n\n## Cel\n\n- \n\n## {SCOPE_HEADING}\n\n### 1. Do sklasyfikowania\n\n- [ ] \n\n## Notatki\n\n- {others}\n"
            text = join_note("", ["priority: normal", "tags:", "done: false", "start date:", "end date:"], body, "\n")
        updates = {"id": p.id}
        if p.status_from_folder:
            updates["status"] = p.status
            report["status"] += 1
        raw = p.meta.get("priority")
        word = parse_priority(raw, invert_numeric)
        if raw not in (None, "") and word != raw:
            updates["priority"] = word or DEFAULT_PRIORITY
            report["numeric" if isinstance(raw, int) else "priority_fixed"] = report.get(
                "numeric" if isinstance(raw, int) else "priority_fixed", 0) + 1
        if p.status == "zakonczony" and p.meta.get("done") is not True:
            updates["done"] = True
        if not p.meta.get("id"):
            report["ids"] += 1
        batch.put(note, _update_fm_text(text, updates, PROJECT_ORDER), "id/status/priorytet")
        for tag in p.tags:
            tag_count[tag] = tag_count.get(tag, 0) + 1
        for t in p.tasks:
            tu = {"id": t.id}
            raw = t.meta.get("priority")
            word = parse_priority(raw, invert_numeric)
            if raw not in (None, "") and word != raw:
                tu["priority"] = word or DEFAULT_PRIORITY
                report["numeric" if isinstance(raw, int) else "priority_fixed"] = report.get(
                    "numeric" if isinstance(raw, int) else "priority_fixed", 0) + 1
            if not t.meta.get("id"):
                report["ids"] += 1
            batch.put(t.path, _update_fm_text(batch.text(t.path), tu, TASK_ORDER), "id/priorytet")
            if t.item is not None and (t.item.state == "done") != t.done:
                # The checklist is what the user ticks in Obsidian; it wins.
                report["done_sync"].append(f"{p.name}: {t.title} → {'zrobione' if t.item.state == 'done' else 'niezrobione'}")
                batch.put(t.path, _update_fm_text(batch.text(t.path), {"done": t.item.state == "done"}, TASK_ORDER))
            if t.item is None and p.note:
                report["checklist_missing"].append(f"{p.name}: {t.title}")
            for tag in t.tags:
                tag_count[tag] = tag_count.get(tag, 0) + 1
    for rel, text in {**_template_texts(), **_bases()}.items():
        batch.put(rel, text, "szablon" if "Template" in rel else "widok Bases")
    moves = []
    for p in projects:
        if "/0_" in p.dir:
            moves.append({"from": p.dir, "to": f"{PROJECTS_REL}/{p.name}"})
    base = vault.resolve(PROJECTS_REL, root)
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if name.endswith(".md"):
            report["loose"].append(f"{PROJECTS_REL}/{name}")
    report["tags"] = dict(sorted(tag_count.items(), key=lambda kv: -kv[1]))
    report["invert_numeric"] = invert_numeric
    return {"edits": batch.edits(), "moves": moves, "remove_dirs": [f"{PROJECTS_REL}/{d}" for d in LEGACY_FOLDERS],
            "report": report}


def propose_cleanup(invert_numeric: bool = False, root: str | None = None) -> dict:
    plan = cleanup_plan(root, invert_numeric)
    r = plan["report"]
    reason = (f"Porządki w projektach: {len(plan['moves'])} projektów do Projects/<nazwa>/, pole status, id, "
              f"priorytety liczbowe → słowa Tasks ({r['numeric']}, "
              + ("1 = highest" if invert_numeric else "5 = highest") + "), szablony i widoki Bases")
    return vault.propose(plan["moves"], reason, root=root, edits=plan["edits"], remove_dirs=plan["remove_dirs"],
                         report=r, kind="projects-cleanup")


# ---------------------------------------------------------------- entry points used by tools

def run(op: str, args: dict, *, propose: bool = False, root: str | None = None) -> dict:
    """Compute an operation, then apply it (default) or store it as a plan for the user to approve."""
    ops = {"create_project": op_create_project, "create_task": op_create_task, "update_task": op_update_task,
           "set_task_state": op_set_task_state, "update_project": op_update_project,
           "complete_project": op_complete_project, "rename_project": op_rename_project}
    if op not in ops:
        raise ProjectError(f"Nieznana operacja: {op}")
    root = os.path.realpath(root or vault.VAULT_ROOT)
    batch = Batch(root)
    result = ops[op](batch, load_all(root), **args)
    if not batch.changes and not batch.moves:
        return {**result, "written": []}
    if propose:
        kind = f"{op}:{result.get('project')}"
        plan = vault.propose([{"from": s, "to": d} for s, d in batch.moves], args.get("reason") or _describe(op, result),
                             root=root, edits=batch.edits(), kind=kind)
        for old in vault.list_plans():  # a model repeating the call must not pile up plans
            if old.get("status") == "pending" and old.get("kind") == kind and old["id"] != plan["id"]:
                vault.reject_plan(old["id"])
        return {**result, "pending": True, "plan_id": plan["id"]}
    written = batch.apply()
    try:
        refresh_overviews(root)
    except Exception:  # the overview is a convenience; the task itself is saved
        pass
    return {**result, "written": written}


def _describe(op: str, result: dict) -> str:
    return {"create_task": f"Nowy task „{result.get('task')}” w {result.get('project')}",
            "create_project": f"Nowy projekt „{result.get('project')}”",
            "complete_project": f"Zamknięcie projektu {result.get('project')}, do odhaczenia "
                                f"({len(result.get('closed_tasks') or [])}): " + "; ".join(result.get("closed_tasks") or [])}.get(op, f"{op}: {result}")[:500]


def signature(root: str | None = None) -> str:
    """Cheap fingerprint of the projects folder (paths + mtimes) to notice edits made in Obsidian."""
    root = os.path.realpath(root or vault.VAULT_ROOT)
    h = hashlib.sha1()
    try:
        top = vault.resolve(PROJECTS_REL, root, must_exist=True)
    except vault.VaultError:
        return ""
    for dirpath, _, files in vault._walk(top):
        for fname in files:
            if fname.endswith(".md"):
                try:
                    st = os.stat(os.path.join(dirpath, fname))
                except OSError:
                    continue
                h.update(f"{dirpath}/{fname}:{st.st_mtime_ns}:{st.st_size};".encode())
    return h.hexdigest()
