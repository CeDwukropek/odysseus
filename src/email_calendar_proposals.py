"""Calendar changes found in emails, waiting for the user to accept or reject.

Used when the setting ``email_calendar_mode`` is ``"propose"``: the email
calendar extraction stores the ``manage_calendar`` arguments here instead of
running them, and the calendar window shows them with Accept / Reject.
"""

import json
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta


def _db():
    from routes.email_helpers import SCHEDULED_DB
    conn = sqlite3.connect(SCHEDULED_DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS email_calendar_proposals ("
        "id TEXT PRIMARY KEY, owner TEXT, args TEXT, summary TEXT, source TEXT, "
        "dtstart TEXT, status TEXT DEFAULT 'pending', created_at REAL)"
    )
    return conn


def describe(args: dict, existing: dict) -> str:
    """One Polish line for the proposal; `existing` maps uid → upcoming-event snapshot."""
    action = args.get("action")
    old = existing.get(args.get("uid")) or {}
    when = (args.get("dtstart") or "").replace("T", " ")[:16]
    if action == "delete_event":
        return f"Odwołać: {old.get('title') or '?'} ({old.get('start', '').replace('T', ' ')[:16]})"
    if action == "update_event":
        return f"Przesunąć: {old.get('title') or args.get('summary') or '?'} → {when}"
    return f"Dodać: {args.get('summary') or '?'} — {when}"


def mentions_event(event: dict | None, mail_text: str) -> bool:
    """Guard against a model pinning an email to an unrelated event: the email must
    contain a word of the event title (5-letter prefix, so Polish inflection still matches)."""
    if not event:
        return False
    stems = {w[:5] for w in re.findall(r"\w{4,}", (event.get("title") or "").lower())}
    text = mail_text.lower()
    return bool(stems) and any(s in text for s in stems)


def propose(owner, args: dict, summary: str, source: str) -> str:
    raw = json.dumps(args, sort_keys=True)
    with closing(_db()) as conn, conn:
        row = conn.execute(
            "SELECT id FROM email_calendar_proposals WHERE owner=? AND args=? AND status='pending'",
            (owner or "", raw),
        ).fetchone()
        if row:  # the same change suggested by another email
            return row[0]
        pid = uuid.uuid4().hex[:12]
        conn.execute(
            "INSERT INTO email_calendar_proposals (id, owner, args, summary, source, dtstart, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pid, owner or "", raw, summary, source, args.get("dtstart") or "", time.time()),
        )
    return pid


def list_pending(owner) -> list:
    cutoff = (datetime.now() - timedelta(days=1)).isoformat()  # proposals for the past are pointless
    with closing(_db()) as conn:
        rows = conn.execute(
            "SELECT id, summary, source FROM email_calendar_proposals "
            "WHERE owner=? AND status='pending' AND (dtstart='' OR dtstart>=?) ORDER BY created_at",
            (owner or "", cutoff),
        ).fetchall()
    return [{"id": r[0], "summary": r[1], "source": r[2]} for r in rows]


async def resolve(owner, pid: str, accept: bool) -> dict:
    with closing(_db()) as conn:
        row = conn.execute(
            "SELECT args FROM email_calendar_proposals WHERE id=? AND owner=? AND status='pending'",
            (pid, owner or ""),
        ).fetchone()
    if not row:
        raise KeyError(pid)
    if accept:
        from src.tool_implementations import do_manage_calendar
        result = await do_manage_calendar(row[0], owner=owner or None)
        if result.get("exit_code", 0) != 0:
            return {"ok": False, "error": result.get("error") or "calendar change failed"}
    with closing(_db()) as conn, conn:
        conn.execute(
            "UPDATE email_calendar_proposals SET status=? WHERE id=?",
            ("accepted" if accept else "rejected", pid),
        )
    return {"ok": True}
