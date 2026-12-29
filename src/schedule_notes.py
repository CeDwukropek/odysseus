"""Read-only access to the owner's own subject notes for the schedule agent.

The Odysseus owner decides which folder may be read (SCHEDULE_NOTES_ROOTS, per
account); the app only says which subfolder belongs to which subject. Every
path is resolved and must stay inside that root, also through symlinks.
Only Markdown is read; notes never leave this server except as tool results
for the model the user chose.
"""
import os
import re
import unicodedata
from pathlib import Path

from fastapi import HTTPException

SKIP_DIRS = {".obsidian", ".git", ".trash", ".stversions", "node_modules"}
MAX_FILES = 4000
MAX_FILE_BYTES = 512 * 1024
READ_CHARS = 12000
SEARCH_HITS = 8

TOOLS = [
    {"name": "notes.search", "description": (
        "Szukaj w notatkach użytkownika (Markdown). Podaj słowa kluczowe; opcjonalnie subject (nazwa przedmiotu "
        "z planu) lub folder, aby zawęzić do notatek tego przedmiotu. Zwraca ścieżki, nagłówki i fragmenty."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
         "query": {"type": "string", "minLength": 1, "maxLength": 200},
         "subject": {"type": "string", "maxLength": 256},
         "folder": {"type": "string", "maxLength": 512}}}},
    {"name": "notes.read", "description": (
        "Przeczytaj wskazaną notatkę (ścieżka z wyniku notes_search). Długie notatki czytaj dalej z offset."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["path"], "properties": {
         "path": {"type": "string", "minLength": 1, "maxLength": 512},
         "offset": {"type": "integer", "minimum": 0}}}},
]
NAMES = {tool["name"] for tool in TOOLS}


def configured_roots():
    """SCHEDULE_NOTES_ROOTS="owner=/app/obsidian/obsidian/Uczelnia,other=/path"."""
    roots = {}
    for item in os.getenv("SCHEDULE_NOTES_ROOTS", "").split(","):
        owner, _, path = item.partition("=")
        if owner.strip() and path.strip():
            roots[owner.strip()] = path.strip()
    return roots


def notes_root(owner):
    path = configured_roots().get(owner)
    if not path:
        return None
    root = Path(path).resolve()
    return root if root.is_dir() else None


def _fold(text):
    text = unicodedata.normalize("NFKD", text or "").replace("ł", "l").replace("Ł", "L")
    return "".join(char for char in text if not unicodedata.combining(char)).lower().strip()


class SubjectNotes:
    def __init__(self, root, links=None):
        self.root = root
        # subject name -> folder relative to the root, as saved by the user in the app
        self.links = {}
        for link in links or []:
            try:
                self.links[_fold(link["subject"])] = self.inside(link["folder"], folder=True)
            except HTTPException:
                continue

    def inside(self, relative, folder=False):
        relative = (relative or "").strip().strip("/")
        if "\x00" in relative or any(part in {"..", ""} for part in relative.split("/") if relative):
            raise HTTPException(422, "Nieprawidłowa ścieżka notatki.")
        target = (self.root / relative).resolve()
        if target != self.root and self.root not in target.parents:
            raise HTTPException(403, "Ta ścieżka jest poza dopuszczonymi notatkami.")
        if any(part in SKIP_DIRS or part.startswith(".") for part in target.relative_to(self.root).parts):
            raise HTTPException(403, "Ta ścieżka jest poza dopuszczonymi notatkami.")
        if folder and not target.is_dir():
            raise HTTPException(404, "Nie ma takiego folderu notatek.")
        return target

    def rel(self, path):
        return path.relative_to(self.root).as_posix()

    def files(self, base):
        count = 0
        for current, dirs, names in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(names):
                if not name.lower().endswith(".md") or name.startswith(".") or "sync-conflict" in name:
                    continue
                path = Path(current, name)
                try:
                    resolved = path.resolve()
                    if self.root not in resolved.parents or resolved.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                count += 1
                if count > MAX_FILES:
                    return
                yield resolved

    def scope(self, subject=None, folder=None):
        if folder:
            return self.inside(folder, folder=True), None
        if subject:
            key = _fold(subject)
            if key in self.links:
                return self.links[key], None
            # No saved link: a folder named like the subject (or its initials, e.g. MUD).
            words = [word for word in re.split(r"[^\w]+", key) if word]
            initials = "".join(word[0] for word in words if len(word) > 2)
            for current, dirs, _ in os.walk(self.root, followlinks=False):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
                for name in dirs:
                    if _fold(name) in {key, initials}:
                        return Path(current, name).resolve(), None
            return self.root, "Brak folderu przypisanego do tego przedmiotu; przeszukano wszystkie notatki."
        return self.root, None

    def search(self, query, subject=None, folder=None):
        base, note = self.scope(subject, folder)
        terms = [term for term in re.split(r"\s+", _fold(query)) if len(term) > 1][:8]
        if not terms:
            raise HTTPException(422, "Podaj słowa do wyszukania.")
        hits = []
        for path in self.files(base):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            folded_name = _fold(path.stem)
            lines = text.splitlines()
            heading = None
            best = None
            for number, line in enumerate(lines):
                if line.startswith("#"):
                    heading = line.lstrip("#").strip()
                folded = _fold(line)
                score = sum(folded.count(term) for term in terms)
                if score and (best is None or score > best[0]):
                    best = (score, number, heading)
            name_score = sum(term in folded_name for term in terms)
            if best is None and not name_score:
                continue
            score, number, heading = best or (0, 0, None)
            snippet = "\n".join(lines[max(0, number - 2):number + 4])[:600]
            hits.append({"score": score + 3 * name_score, "path": self.rel(path), "heading": heading, "snippet": snippet})
        hits.sort(key=lambda hit: (-hit["score"], hit["path"]))
        result = {"status": "ok" if hits else "not_found", "folder": self.rel(base) or ".",
                  "results": [{key: hit[key] for key in ("path", "heading", "snippet")} for hit in hits[:SEARCH_HITS]],
                  "total": len(hits)}
        if note:
            result["note"] = note
        return result

    def read(self, path, offset=0):
        target = self.inside(path)
        if not target.is_file() or target.suffix.lower() != ".md":
            raise HTTPException(404, "Nie ma takiej notatki.")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise HTTPException(413, "Notatka jest za duża do odczytu.")
        text = target.read_text(encoding="utf-8", errors="replace")
        offset = max(0, int(offset or 0))
        part = text[offset:offset + READ_CHARS]
        end = offset + len(part)
        return {"status": "ok", "path": self.rel(target), "content": part,
                **({"next_offset": end} if end < len(text) else {})}

    async def request(self, name, args):
        if name == "notes.search":
            return self.search(str(args.get("query", "")), args.get("subject"), args.get("folder"))
        if name == "notes.read":
            return self.read(str(args.get("path", "")), args.get("offset", 0))
        raise HTTPException(403, "To narzędzie nie jest dostępne.")
