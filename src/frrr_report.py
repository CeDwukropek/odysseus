"""The frrr.pl file monitor mails twice a day and repeats every standing finding.
A report is urgent only when its KRYTYCZNE list has an entry never seen before."""
import json
import re

from core.atomic_io import atomic_write_json

SENDER = "monitor@frrr.pl"
_COUNT = re.compile(r"KRYTYCZNE \((\d+)\)")
# "  ZMIENIONY path  (123 B, mod. 2026-12-04 18:31)  <-- reason"
_ITEM = re.compile(r"^\s+\S+\s+(.+?)\s+\((\d+) B, mod\. ([\d-]+ [\d:]+)\)")


def is_report(sender: str, subject: str) -> bool:
    return SENDER in (sender or "").lower() and (subject or "").startswith("[frrr.pl] Raport")


def critical_items(body: str):
    """(entries, complete). complete is False when the list cannot be read in full."""
    lines = (body or "").replace("\r", "").split("\n")
    for i, line in enumerate(lines):
        m = _COUNT.search(line)
        if not m:
            continue
        items = []
        for row in lines[i + 1:]:
            hit = _ITEM.match(row)
            if not hit:
                break
            items.append("|".join(hit.groups()))
        return items, len(items) == int(m.group(1))
    return [], "KRYTYCZNE" not in (body or "")


def judge(subject: str, body: str, uid: int, state_path, account: str) -> dict:
    """Score 3 for new (or unreadable) findings, else 1. Remembers which mail showed a finding first."""
    items, complete = critical_items(body)
    if not body or ("KRYTYCZNE" in subject and not items):
        complete = False
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    seen = state.setdefault(account, {})
    # shortcut: findings are never forgotten; a file restored to the exact same size and mtime stays quiet
    new = [i for i in items if uid <= seen.get(i, uid)]
    for i in items:
        seen[i] = min(uid, seen.get(i, uid))
    atomic_write_json(str(state_path), state)
    if not complete:
        return {"score": 3, "reason": "raport frrr: nie udało się odczytać listy, sprawdź ręcznie"}
    if new:
        names = ", ".join(i.split("|")[0].rsplit("/", 1)[-1] for i in new[:3])
        return {"score": 3, "reason": f"frrr: nowe krytyczne ({len(new)}): {names}"[:200]}
    return {"score": 1, "reason": f"frrr: bez nowych problemów ({len(items)} znanych)"}
