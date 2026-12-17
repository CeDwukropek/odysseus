"""Obsidian vault access for the agent (MCP server) and the "Porządki w vaulcie" window.

The agent reads, searches and writes notes directly (Syncthing keeps old versions in
.stversions). Moving files is different: the agent can only *propose* a plan; it runs when
the user approves it in the UI, the same way staged agent e-mails wait for the user.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid

VAULT_ROOT = os.getenv("OBSIDIAN_VAULT", "/app/obsidian/obsidian")
SKIP_DIRS = {".obsidian", ".trash", ".stversions", ".stfolder", ".git"}
TEXT_EXTS = {".md", ".txt", ".base", ".canvas", ".csv", ".json"}
MAX_READ_CHARS = 30000
MAX_TREE_ENTRIES = 400


class VaultError(ValueError):
    pass


def _plans_dir() -> str:
    from src.constants import DATA_DIR
    return os.path.join(DATA_DIR, "vault_plans")


def resolve(rel: str, root: str | None = None, *, must_exist: bool = False) -> str:
    """Vault-relative path -> absolute path inside the vault. Refuses escapes and hidden folders."""
    root = os.path.realpath(root or VAULT_ROOT)
    rel = (rel or "").strip().replace("\\", "/").strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." or p.startswith(".") for p in parts):
        raise VaultError(f"Niedozwolona ścieżka: {rel}")
    path = os.path.realpath(os.path.join(root, *parts))
    if path != root and not path.startswith(root + os.sep):
        raise VaultError(f"Ścieżka poza vaultem: {rel}")
    if must_exist and not os.path.exists(path):
        raise VaultError(f"Nie ma takiego pliku ani folderu: {rel}")
    return path


def _rel(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def _walk(top: str):
    for dirpath, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        yield dirpath, dirs, sorted(f for f in files if not f.startswith("."))


def tree(rel: str = "", depth: int = 2, root: str | None = None) -> list[str]:
    root = os.path.realpath(root or VAULT_ROOT)
    top = resolve(rel, root, must_exist=True)
    if not os.path.isdir(top):  # walking a file yields nothing, which the agent read as "no files here"
        raise VaultError(f"To plik, nie folder: {rel} – przeczytaj go przez vault_read")
    base_depth = top.count(os.sep)
    out = []
    for dirpath, dirs, files in _walk(top):
        level = dirpath.count(os.sep) - base_depth
        if level >= max(1, depth):
            dirs[:] = []
            continue
        out += [_rel(os.path.join(dirpath, d), root) + "/" for d in dirs]
        out += [_rel(os.path.join(dirpath, f), root) for f in files]
        if len(out) >= MAX_TREE_ENTRIES:
            return sorted(out)[:MAX_TREE_ENTRIES] + ["… (ucięte, zawęź ścieżkę)"]
    return sorted(out)


def read(rel: str, root: str | None = None) -> str:
    path = resolve(rel, root, must_exist=True)
    if os.path.isdir(path):
        raise VaultError(f"To folder, nie plik: {rel}")
    if os.path.splitext(path)[1].lower() not in TEXT_EXTS:
        raise VaultError(f"To nie jest plik tekstowy: {rel}")
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read(MAX_READ_CHARS + 1)
    return text if len(text) <= MAX_READ_CHARS else text[:MAX_READ_CHARS] + "\n… (ucięte)"


def write(rel: str, content: str, mode: str = "append", root: str | None = None) -> dict:
    """mode: create (fails if it exists), append, overwrite."""
    path = resolve(rel, root)
    if os.path.splitext(path)[1].lower() != ".md":
        raise VaultError("Agent zapisuje tylko notatki .md")
    exists = os.path.exists(path)
    if mode == "create" and exists:
        raise VaultError(f"Plik już istnieje: {rel}")
    if mode not in ("create", "append", "overwrite"):
        raise VaultError(f"Nieznany tryb zapisu: {mode}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if mode == "append" and exists:
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if content.startswith("\n") else "\n") + content)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    return {"path": rel.strip("/"), "mode": mode, "created": not exists}


def edit(rel: str, old: str, new: str, root: str | None = None) -> dict:
    """Replace one exact fragment of a note (new='' deletes it). Safer than overwrite for a small change:
    nothing else in the note can get lost. The fragment must occur exactly once."""
    path = resolve(rel, root, must_exist=True)
    if os.path.isdir(path):
        raise VaultError(f"To folder, nie plik: {rel}")
    if os.path.splitext(path)[1].lower() != ".md":
        raise VaultError("Agent zmienia tylko notatki .md")
    if not old:
        raise VaultError("Podaj fragment do zmiany (old)")
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    if "\r\n" in text:  # vault_read hands out \n; keep the file's Windows line endings
        old, new = old.replace("\r\n", "\n").replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")
    count = text.count(old)
    if count == 0:
        raise VaultError("Nie ma takiego fragmentu w notatce – przeczytaj ją przez vault_read i skopiuj fragment dokładnie")
    if count > 1:
        raise VaultError(f"Fragment występuje {count} razy – dodaj otaczający tekst, żeby wskazywał jedno miejsce")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new, 1))
    return {"path": rel.strip("/"), "edited": True}


def search(query: str, rel: str = "", limit: int = 30, root: str | None = None) -> list[dict]:
    """Case-insensitive text search in notes; one hit per line."""
    root = os.path.realpath(root or VAULT_ROOT)
    q = (query or "").strip().lower()
    if len(q) < 2:
        raise VaultError("Podaj co najmniej 2 znaki do wyszukania")
    hits = []
    for dirpath, _, files in _walk(resolve(rel, root, must_exist=True)):
        for name in files:
            path = os.path.join(dirpath, name)
            in_name = q in name.lower()
            if not name.endswith(".md"):
                if in_name:
                    hits.append({"path": _rel(path, root), "line": 0, "text": "(nazwa pliku)"})
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
            except OSError:
                continue
            if in_name:
                hits.append({"path": _rel(path, root), "line": 0, "text": "(nazwa pliku)"})
            for i, line in enumerate(lines, 1):
                if q in line.lower():
                    hits.append({"path": _rel(path, root), "line": i, "text": line.strip()[:200]})
                    if len(hits) >= limit:
                        return hits
    return hits


# ---- Move plans: the agent proposes, the user approves ----

def _check_move(src_rel: str, dst_rel: str, root: str, taken: set[str]) -> tuple[str, str]:
    src = resolve(src_rel, root, must_exist=True)
    dst = resolve(dst_rel, root)
    if src == os.path.realpath(root):
        raise VaultError("Nie można przenieść całego vaulta")
    if os.path.exists(dst) or dst in taken:
        raise VaultError(f"Cel już istnieje: {dst_rel}")
    if dst.startswith(src + os.sep):
        raise VaultError(f"Nie można przenieść folderu do jego wnętrza: {src_rel} -> {dst_rel}")
    return src, dst


EDIT_EXTS = {".md", ".base"}
MAX_EDITS = 600


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_edit(e: dict, root: str) -> dict:
    rel = str(e.get("path") or "").strip("/")
    path = resolve(rel, root)
    if os.path.splitext(path)[1].lower() not in EDIT_EXTS:
        raise VaultError(f"Zmiana tylko w notatkach .md i widokach .base: {rel}")
    content = e.get("content")
    if content is not None and (not isinstance(content, str) or len(content) > 500_000):
        raise VaultError(f"Nieprawidłowa treść zmiany: {rel}")
    before = e.get("before_sha")
    if before is not None and not re.fullmatch(r"[0-9a-f]{64}", str(before)):
        raise VaultError(f"Nieprawidłowy skrót wersji: {rel}")
    return {"path": rel, "before_sha": before, "content": content, "note": str(e.get("note") or "")[:200],
            "diff": str(e.get("diff") or "")[:3000]}


def propose(moves: list[dict], reason: str = "", root: str | None = None, plans_dir: str | None = None,
            edits: list[dict] | None = None, remove_dirs: list[str] | None = None, report: dict | None = None,
            kind: str = "") -> dict:
    """A plan: file content changes (each pinned to the version it was computed from), then moves,
    then removing folders the moves left empty. Nothing runs until the user approves it."""
    root = os.path.realpath(root or VAULT_ROOT)
    edits = edits or []
    if not moves and not edits:
        raise VaultError("Plan nie zawiera żadnych zmian")
    if len(moves) > 100:
        raise VaultError("Za dużo przenosin w jednym planie (max 100)")
    if len(edits) > MAX_EDITS:
        raise VaultError(f"Za dużo zmian w jednym planie (max {MAX_EDITS})")
    taken, clean = set(), []
    for m in moves:
        src_rel, dst_rel = str(m.get("from") or ""), str(m.get("to") or "")
        _, dst = _check_move(src_rel, dst_rel, root, taken)
        taken.add(dst)
        clean.append({"from": src_rel.strip("/"), "to": dst_rel.strip("/")})
    plan = {"id": uuid.uuid4().hex[:12], "created": int(time.time()), "reason": str(reason or "")[:500],
            "moves": clean, "status": "pending"}
    if edits:
        plan["edits"] = [_check_edit(e, root) for e in edits]
    if remove_dirs:
        plan["remove_dirs"] = [resolve(d, root) and str(d).strip("/") for d in remove_dirs]
    if report:
        plan["report"] = report
    if kind:
        plan["kind"] = kind
    d = plans_dir or _plans_dir()
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, plan["id"] + ".json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    return plan


def _apply_edits(edits: list[dict], root: str) -> list[dict]:
    """All-or-nothing: if any note changed since the plan was made, nothing is written."""
    stale = []
    for e in edits:
        path = resolve(e["path"], root)
        current = None
        if os.path.isfile(path):
            with open(path, encoding="utf-8", newline="") as f:
                current = f.read()
        if (current is None) != (e["before_sha"] is None) or (current is not None and _sha(current) != e["before_sha"]):
            stale.append(e["path"])
    if stale:
        raise VaultError("Od przygotowania planu zmieniły się notatki: " + ", ".join(stale[:5]) +
                         (" …" if len(stale) > 5 else "") + ". Nic nie zapisano; poproś agenta o nowy plan.")
    results = []
    for e in edits:
        if e["content"] is None:
            continue
        path = resolve(e["path"], root)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(e["content"])
        os.replace(tmp, path)
        results.append({"path": e["path"], "ok": True})
    return results


def list_plans(plans_dir: str | None = None, limit: int = 20) -> list[dict]:
    d = plans_dir or _plans_dir()
    if not os.path.isdir(d):
        return []
    plans = []
    for name in os.listdir(d):
        try:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                plans.append(json.load(f))
        except (OSError, ValueError):
            continue
    plans.sort(key=lambda p: (p.get("status") != "pending", -p.get("created", 0)))
    return plans[:limit]


def _load_plan(plan_id: str, plans_dir: str | None) -> tuple[dict, str]:
    if not re.fullmatch(r"[0-9a-f]{12}", plan_id or ""):
        raise VaultError("Nieprawidłowy identyfikator planu")
    path = os.path.join(plans_dir or _plans_dir(), plan_id + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
    except OSError:
        raise VaultError("Nie ma takiego planu")
    if plan.get("status") != "pending":
        raise VaultError(f"Plan jest już {plan.get('status')}")
    return plan, path


def _save_plan(plan: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)


def rewrite_links(text: str, old: str, new: str, is_dir: bool) -> str:
    """Fix path-style wikilinks ([[Folder/Note]]) after a move. Name-only links need no change."""
    old_t = old[:-3] if old.endswith(".md") and not is_dir else old
    new_t = new[:-3] if new.endswith(".md") and not is_dir else new
    tail = r"(?=/)" if is_dir else r"(?=[\]|#^])"
    return re.sub(r"(\[\[)" + re.escape(old_t) + tail, lambda m: m.group(1) + new_t, text)


def apply_plan(plan_id: str, root: str | None = None, plans_dir: str | None = None) -> dict:
    root = os.path.realpath(root or VAULT_ROOT)
    plan, path = _load_plan(plan_id, plans_dir)
    # Saved before anything moves: if the plan file cannot be written, nothing is moved and the
    # plan stays pending; it can never end up "pending" with its files already moved.
    plan["status"] = "applying"
    _save_plan(plan, path)
    if plan.get("edits"):
        try:
            plan["edit_results"] = _apply_edits(plan["edits"], root)
        except VaultError as exc:
            plan["status"] = "pending"  # nothing was written; the user can reject it and ask again
            plan["error"] = str(exc)
            _save_plan(plan, path)
            raise
    results, done = [], []
    for m in plan["moves"]:
        try:
            src, dst = _check_move(m["from"], m["to"], root, set())  # re-checked: the vault may have changed
            is_dir = os.path.isdir(src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            done.append((m["from"], m["to"], is_dir))
            results.append({**m, "ok": True})
        except (VaultError, OSError) as e:
            results.append({**m, "ok": False, "error": str(e)})
    fixed = 0
    if done:
        for dirpath, _, files in _walk(root):
            for name in files:
                if not name.endswith(".md"):
                    continue
                note = os.path.join(dirpath, name)
                try:
                    with open(note, encoding="utf-8") as f:
                        text = f.read()
                except (OSError, UnicodeDecodeError):
                    continue
                new_text = text
                for old, new, is_dir in done:
                    new_text = rewrite_links(new_text, old, new, is_dir)
                if new_text != text:
                    try:
                        with open(note, "w", encoding="utf-8") as f:
                            f.write(new_text)
                        fixed += 1
                    except OSError:
                        continue  # one read-only note must not leave the plan half-recorded
    removed = []
    for rel in plan.get("remove_dirs") or []:
        try:
            os.rmdir(resolve(rel, root))  # only when empty; anything left inside stays
            removed.append(rel)
        except OSError:
            pass
    plan.update(status="applied", applied=int(time.time()), results=results, links_fixed=fixed, removed_dirs=removed)
    _save_plan(plan, path)
    return plan


def reject_plan(plan_id: str, plans_dir: str | None = None) -> dict:
    plan, path = _load_plan(plan_id, plans_dir)
    plan.update(status="rejected", rejected=int(time.time()))
    _save_plan(plan, path)
    return plan


# ---- Syncthing conflicts: monitor only, nothing is resolved automatically ----

SYNC_ROOT = os.getenv("SYNC_ROOT", os.path.dirname(VAULT_ROOT.rstrip("/")) or VAULT_ROOT)
_CONFLICT = re.compile(r"^(?P<stem>.*?)\.sync-conflict-(?P<date>\d{8})-(?P<time>\d{6})-(?P<device>[A-Z0-9]{7})(?P<ext>\.[^/]*)?$")


def conflicts(root: str | None = None, include_config: bool = False) -> list[dict]:
    """*.sync-conflict-* copies of notes under the Syncthing folder (all vaults, not only Obsidian), newest first.
    Copies inside app-settings folders (.obsidian etc.) are noise and left out unless include_config."""
    root = os.path.realpath(root or SYNC_ROOT)
    out = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".stversions", ".stfolder", ".git", ".trash")]
        for name in files:
            m = _CONFLICT.match(name)
            if not m:
                continue
            path = os.path.join(dirpath, name)
            original = os.path.join(dirpath, m.group("stem") + (m.group("ext") or ""))
            try:
                st = os.stat(path)
            except OSError:
                continue
            orig_st = os.stat(original) if os.path.exists(original) else None
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            d, t = m.group("date"), m.group("time")
            out.append({"path": rel, "original": os.path.relpath(original, root).replace(os.sep, "/"),
                        "when": f"{d[:4]}-{d[4:6]}-{d[6:]} {t[:2]}:{t[2:4]}", "device": m.group("device"),
                        "size": st.st_size, "original_size": orig_st.st_size if orig_st else None,
                        "original_exists": orig_st is not None,
                        "config": any(part.startswith(".") for part in rel.split("/")[:-1])})
            if out[-1]["config"] and not include_config:
                out.pop()
    out.sort(key=lambda c: c["when"], reverse=True)
    return out


def notify_new_conflicts(root: str | None = None, state_file: str | None = None) -> list[str]:
    """Push once per new conflict copy outside app settings. Returns the newly seen paths."""
    state_file = state_file or os.path.join(os.path.dirname(_plans_dir()), "vault_conflicts_seen.json")
    found = conflicts(root)
    try:
        with open(state_file, encoding="utf-8") as f:
            seen = set(json.load(f))
        first_run = False
    except (OSError, ValueError):
        seen, first_run = set(), True
    new = [c for c in found if c["path"] not in seen]
    if new and not first_run:  # the first scan only records what already exists
        try:
            from src import web_push
            names = ", ".join(c["original"].rsplit("/", 1)[-1] for c in new[:3]) + (" …" if len(new) > 3 else "")
            web_push.send("Konflikt synchronizacji", f"{len(new)} nowy konflikt Syncthinga: {names}", "/vault",
                          "vault-conflicts")
        except Exception:
            pass
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    with open(state_file, "w", encoding="utf-8") as f:
        json.dump(sorted(c["path"] for c in found), f)
    return [] if first_run else [c["path"] for c in new]
