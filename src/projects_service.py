"""Background side of the Obsidian projects (src/projects.py): calendar mirror, push reminders, the
morning digest and the research queue.

Calendar: read-only calendars with source "obsidian-projects", rebuilt from the vault whenever the
projects folder or the settings change (checked every minute). The vault stays the source; the
calendar refuses edits and points the user to Obsidian or the agent.

Notifications go straight to Odysseus Web Push (src/web_push.py), not through ntfy.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta

from src import projects

logger = logging.getLogger(__name__)

SOURCE = "obsidian-projects"
READ_ONLY_MESSAGE = ("Kalendarz projektów pochodzi z Obsidiana: tutaj niczego nie zmienisz. Zmień task albo projekt "
                     "w Obsidianie lub poproś agenta (np. „przesuń termin tasku X na piątek”).")
LOOP_SECONDS = 60
_NAMESPACE = uuid.UUID("0b6f3c1e-3f4a-4d55-9e0c-2a7d4b9e6c11")
PALETTE = ["#e57373", "#64b5f6", "#81c784", "#ffb74d", "#ba68c8", "#4db6ac", "#f06292", "#a1887f", "#90a4ae",
           "#dce775", "#7986cb", "#ff8a65"]
PRIORITY_COLORS = {"lowest": "#90a4ae", "low": "#64b5f6", "normal": "#81c784", "medium": "#dce775", "high": "#ffb74d",
                   "highest": "#e57373"}
STATUS_COLORS = {"w_trakcie": "#81c784", "do_rozwijania": "#64b5f6", "cisza": "#90a4ae", "zakonczony": "#a1887f"}

DEFAULTS = {
    "owner": "admin",
    "calendar": {
        "enabled": True,
        "statuses": ["w_trakcie", "do_rozwijania"],
        "tags_mode": "all",            # all | include | exclude
        "tags": [],
        "hidden_projects": [],
        "tasks": True,
        "min_priority": "lowest",
        "show_done": False,
        "show_subtasks": True,
        "project_spans": "with_end",   # always | with_end | never
        "project_milestones": False,   # start and end as separate all-day events
        "split": "single",             # single | per_project | per_tag | per_status
        "color_by": "project",         # project | tag | priority | status
        "tag_colors": {},
        "project_colors": {},
        "task_title": "{project}: {task}",
        "project_title": "{project}",
        "task_duration_min": 30,
    },
    "reminders": {
        "enabled": True,
        "task_offsets_min": [1440, 60],
        "project_end_offsets_min": [4320],
        "all_day_hour": 9,
        "min_priority": "lowest",
    },
    "digest": {"enabled": True, "time": "08:00", "days_ahead": 3, "include_overdue": True, "include_undated_high": False},
    "research": {"model": "qwen/qwen3.6-35b-a3b", "quick_minutes": 8, "deep_minutes": 30,
                 "propose_tasks": True},
}


# ---------------------------------------------------------------- storage

def _dir() -> str:
    from src.constants import DATA_DIR
    d = os.path.join(DATA_DIR, "projects")
    os.makedirs(d, exist_ok=True)
    return d


def _load(name: str, default):
    try:
        with open(os.path.join(_dir(), name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(default)


def _save(name: str, data) -> None:
    path = os.path.join(_dir(), name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v) if out[k] else copy.deepcopy(v)  # empty default = free-form map
        elif k in out:
            out[k] = v
    return out


def settings() -> dict:
    return _merge(DEFAULTS, _load("settings.json", {}))


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def validate_settings(data: dict) -> dict:
    """Merge user input over the defaults, keeping only known keys with sane values."""
    s = _merge(DEFAULTS, data if isinstance(data, dict) else {})
    c, r, d, rs = s["calendar"], s["reminders"], s["digest"], s["research"]
    choice = lambda v, opts, dflt: v if v in opts else dflt
    c["enabled"] = bool(c["enabled"])
    c["statuses"] = [x for x in (c["statuses"] or []) if x in projects.STATUSES]
    c["tags_mode"] = choice(c["tags_mode"], ("all", "include", "exclude"), "all")
    c["tags"] = [str(t)[:60] for t in (c["tags"] or [])][:100]
    c["hidden_projects"] = [str(p)[:120] for p in (c["hidden_projects"] or [])][:200]
    for k in ("tasks", "show_done", "show_subtasks", "project_milestones"):
        c[k] = bool(c[k])
    c["min_priority"] = projects.parse_priority(c["min_priority"]) or "lowest"
    c["project_spans"] = choice(c["project_spans"], ("always", "with_end", "never"), "with_end")
    c["split"] = choice(c["split"], ("single", "per_project", "per_tag", "per_status"), "single")
    c["color_by"] = choice(c["color_by"], ("project", "tag", "priority", "status"), "project")
    for k in ("tag_colors", "project_colors"):
        c[k] = {str(n)[:120]: v for n, v in (c[k] or {}).items() if isinstance(v, str) and _HEX.match(v)}
    for k, dflt in (("task_title", "{project}: {task}"), ("project_title", "{project}")):
        c[k] = str(c[k] or dflt)[:200]
    c["task_duration_min"] = max(5, min(480, int(c["task_duration_min"] or 30)))
    r["enabled"] = bool(r["enabled"])
    for k in ("task_offsets_min", "project_end_offsets_min"):
        r[k] = sorted({max(0, min(60 * 24 * 30, int(x))) for x in (r[k] or []) if str(x).lstrip("-").isdigit()},
                      reverse=True)[:6]
    r["all_day_hour"] = max(0, min(23, int(r["all_day_hour"] or 9)))
    r["min_priority"] = projects.parse_priority(r["min_priority"]) or "lowest"
    d["enabled"] = bool(d["enabled"])
    d["time"] = d["time"] if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(d["time"])) else "08:00"
    d["days_ahead"] = max(0, min(14, int(d["days_ahead"] or 0)))
    d["include_overdue"], d["include_undated_high"] = bool(d["include_overdue"]), bool(d["include_undated_high"])
    rs["model"] = str(rs["model"] or DEFAULTS["research"]["model"])[:200]
    rs["quick_minutes"] = max(2, min(30, int(rs["quick_minutes"] or 8)))
    rs["deep_minutes"] = max(5, min(120, int(rs["deep_minutes"] or 30)))
    rs["propose_tasks"] = bool(rs["propose_tasks"])
    s["owner"] = str(s["owner"] or "admin")[:64]
    return s


def save_settings(data: dict) -> dict:
    s = validate_settings(data)
    _save("settings.json", s)
    _state["sig"] = None  # rebuild the calendar on the next tick
    return s


def rename_in_settings(old_names: set[str], new: str) -> None:
    """Hidden projects and colours are kept by name."""
    s = settings()
    c = s["calendar"]
    old = {n.lower() for n in old_names}
    hidden = [new if n.lower() in old else n for n in c["hidden_projects"]]
    colors = {new if n.lower() in old else n: v for n, v in c["project_colors"].items()}
    if hidden != c["hidden_projects"] or colors != c["project_colors"]:
        c["hidden_projects"], c["project_colors"] = hidden, colors
        save_settings(s)


# ---------------------------------------------------------------- calendar model

def _fmt(template: str, **values) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v or ""))
    return re.sub(r"\s+", " ", out).strip(" :-·") or values.get("task") or values.get("project") or "?"


def _stable_color(key: str) -> str:
    return PALETTE[int(hashlib.md5(key.encode()).hexdigest(), 16) % len(PALETTE)]


def _tag_allowed(tags: list[str], c: dict) -> bool:
    want = {t.lower() for t in c["tags"]}
    have = {t.lower() for t in tags}
    if c["tags_mode"] == "include":
        return bool(want & have)
    if c["tags_mode"] == "exclude":
        return not (want & have)
    return True


def _first_tag(tags: list[str], c: dict) -> str | None:
    want = {t.lower() for t in c["tags"]}
    for t in tags:
        if c["tags_mode"] != "include" or t.lower() in want:
            if not (c["tags_mode"] == "exclude" and t.lower() in want):
                return t
    return None


def _color(c: dict, project, tags: list[str], priority: str | None) -> str:
    if c["color_by"] == "tag":
        tag = _first_tag(tags, c)
        return c["tag_colors"].get(tag) or (_stable_color("tag:" + tag) if tag else "#90a4ae")
    if c["color_by"] == "priority":
        return PRIORITY_COLORS.get(priority or projects.DEFAULT_PRIORITY)
    if c["color_by"] == "status":
        return STATUS_COLORS.get(project.status, "#90a4ae")
    return c["project_colors"].get(project.name) or _stable_color("project:" + project.name)


def _calendar_key(c: dict, project, tags: list[str]) -> tuple[str, str]:
    """(key, display name) of the calendar an event goes to."""
    if c["split"] == "per_project":
        return "project:" + project.name, f"Projekt: {project.name}"
    if c["split"] == "per_status":
        return "status:" + project.status, f"Projekty · {projects.STATUSES[project.status]}"
    if c["split"] == "per_tag":
        tag = _first_tag(tags, c)
        if tag:
            return "tag:" + tag, f"Projekty #{tag}"
    return "all", "Projekty"


def _day(s: str) -> datetime:
    return datetime.strptime(s[:10], "%Y-%m-%d")


def desired_events(all_projects: list, c: dict, today: date | None = None) -> list[dict]:
    today = today or date.today()
    out = []
    if not c["enabled"]:
        return out
    hidden = {p.lower() for p in c["hidden_projects"]}
    for p in all_projects:
        if p.status not in c["statuses"] or p.name.lower() in hidden:
            continue
        status = projects.STATUSES[p.status]
        desc_project = "\n".join(x for x in (
            f"Status: {status}", f"Priorytet: {p.priority}" if p.priority else "",
            f"Tagi: {', '.join('#' + t for t in p.tags)}" if p.tags else "",
            f"Cel: {p.goal}" if p.goal and p.goal.strip("- ") else "",
            f"Postęp: {'/'.join(map(str, p.progress()))}",
            f"Obsidian: {p.note or p.dir}", "Z Obsidiana — zmieniaj w notatce albo przez agenta.") if x)
        if _tag_allowed(p.tags, c):
            cal_key, cal_name = _calendar_key(c, p, p.tags)
            color = _color(c, p, p.tags, p.priority)
            base = {"calendar": cal_key, "calendar_name": cal_name, "color": color, "description": desc_project,
                    "all_day": True, "tags": p.tags}
            end = p.end or (today.isoformat() if c["project_spans"] == "always" and p.status != "zakonczony" else None)
            if c["project_spans"] != "never" and p.start and end and end[:10] >= p.start[:10]:
                out.append({**base, "key": f"project:{p.id}", "summary": _fmt(c["project_title"], project=p.name,
                            status=status, priority=p.priority or ""),
                            "dtstart": _day(p.start), "dtend": _day(end) + timedelta(days=1)})
            if c["project_milestones"]:
                for label, when in (("Start", p.start), ("Koniec", p.end)):
                    if when:
                        out.append({**base, "key": f"project:{p.id}:{label.lower()}", "summary": f"{label}: {p.name}",
                                    "dtstart": _day(when), "dtend": _day(when) + timedelta(days=1)})
        if not c["tasks"]:
            continue
        for t in p.tasks:
            if not t.due or (t.state == "done" and not c["show_done"]) or t.state == "cancelled":
                continue
            if projects.prank(t.priority) < projects.prank(c["min_priority"]):
                continue
            if not c["show_subtasks"] and t.item is not None and t.item.parent is not None:
                continue
            tags = t.tags or p.tags
            if not _tag_allowed(tags, c):
                continue
            cal_key, cal_name = _calendar_key(c, p, tags)
            timed = "T" in t.due
            start = datetime.strptime(t.due, "%Y-%m-%dT%H:%M") if timed else _day(t.due)
            end = start + (timedelta(minutes=c["task_duration_min"]) if timed else timedelta(days=1))
            state = projects.STATE_LABELS.get(t.state, t.state)
            out.append({
                "key": f"task:{t.id}", "calendar": cal_key, "calendar_name": cal_name,
                "summary": ("✓ " if t.state == "done" else "") + _fmt(c["task_title"], project=p.name, task=t.title,
                                                                      priority=t.priority or "", section=t.section),
                "description": "\n".join(x for x in (
                    f"Projekt: {p.name}" + (f" / {t.section}" if t.section else ""), f"Stan: {state}",
                    f"Priorytet: {t.priority}" if t.priority else "",
                    f"Tagi: {', '.join('#' + x for x in tags)}" if tags else "",
                    f"Obsidian: {t.path}", "Z Obsidiana — zmieniaj w notatce albo przez agenta.") if x),
                "dtstart": start, "dtend": end, "all_day": not timed,
                "color": _color(c, p, tags, t.priority), "tags": tags,
                "status": "confirmed",
            })
    return out


def _uid(owner: str, key: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{owner}:{key}"))


def _version(ev: dict) -> str:
    keys = ("summary", "description", "dtstart", "dtend", "all_day", "color")
    return hashlib.sha1(json.dumps([str(ev.get(k)) for k in keys], ensure_ascii=False).encode()).hexdigest()[:16]


def apply_calendar(db, owner: str, events: list[dict]) -> dict:
    """Bring this owner's project calendars and their rows in line with `events`. Caller commits."""
    from core.database import CalendarCal, CalendarEvent
    counts = {"created": 0, "updated": 0, "deleted": 0, "unchanged": 0, "calendars": 0}
    wanted_cals = {}
    for ev in events:
        wanted_cals.setdefault(ev["calendar"], ev["calendar_name"])
    if not events and settings()["calendar"]["enabled"]:
        wanted_cals["all"] = "Projekty"  # keep the (empty) calendar so the user sees it exists
    cals = {cal.id: cal for cal in db.query(CalendarCal).filter(CalendarCal.owner == owner, CalendarCal.source == SOURCE)}
    ids = {}
    for key, name in wanted_cals.items():
        cid = _uid(owner, "calendar:" + key)
        ids[key] = cid
        cal = cals.get(cid)
        if cal is None:
            color = "#7e57c2" if key == "all" else _stable_color(key)
            db.add(CalendarCal(id=cid, owner=owner, name=name, color=color, source=SOURCE))
            counts["calendars"] += 1
        elif cal.name != name:
            cal.name = name
    db.flush()
    rows = {row.uid: row for row in db.query(CalendarEvent).filter(CalendarEvent.external_source == SOURCE,
                                                                   CalendarEvent.calendar_id.in_(list(cals) + list(ids.values())))}
    seen = set()
    for ev in events:
        uid = _uid(owner, ev["key"])
        seen.add(uid)
        version = _version(ev)
        row = rows.get(uid)
        cal_id = ids[ev["calendar"]]
        if row is not None and row.external_version == version and row.calendar_id == cal_id:
            counts["unchanged"] += 1
            continue
        if row is None:
            row = CalendarEvent(uid=uid, calendar_id=cal_id, origin=SOURCE, external_source=SOURCE, external_id=ev["key"])
            db.add(row)
            counts["created"] += 1
        else:
            counts["updated"] += 1
        row.calendar_id = cal_id
        for k in ("summary", "description", "dtstart", "dtend", "all_day", "color"):
            setattr(row, k, ev[k])
        row.location, row.is_utc, row.rrule, row.status = "", False, "", "confirmed"
        row.external_version = version
        row.external_meta = json.dumps({"tags": ev.get("tags") or []}, ensure_ascii=False)
    for uid, row in rows.items():
        if uid not in seen:
            db.delete(row)
            counts["deleted"] += 1
    db.flush()
    for cid, cal in cals.items():
        if cid not in ids.values():
            db.query(CalendarEvent).filter(CalendarEvent.calendar_id == cid).delete()
            db.delete(cal)
    return counts


def sync_calendar(force: bool = False) -> dict | None:
    from core.database import SessionLocal
    s = settings()
    sig = projects.signature() + json.dumps(s["calendar"], sort_keys=True) + date.today().isoformat()
    if not force and sig == _state.get("sig"):
        return None
    events = desired_events(projects.load_all(), s["calendar"])
    with SessionLocal() as db:
        counts = apply_calendar(db, s["owner"], events)
        db.commit()
    _state["sig"] = sig
    _state["last_sync"] = datetime.now().isoformat(timespec="seconds")
    _state["last_counts"] = counts
    try:
        projects.refresh_overviews()  # edits made in Obsidian also reach the index notes
    except Exception:
        logger.exception("projects: refreshing overview notes failed")
    return counts


def is_read_only(cal) -> bool:
    return bool(cal) and getattr(cal, "source", None) == SOURCE


# ---------------------------------------------------------------- reminders and digest

def due_reminders(all_projects: list, s: dict, now: datetime) -> list[tuple[str, str, str, str]]:
    """(key, title, body, when-iso) of reminders whose time is in the last 24 h up to now."""
    r = s["reminders"]
    out = []
    if not r["enabled"]:
        return out
    hidden = {p.lower() for p in s["calendar"]["hidden_projects"]}
    for p in all_projects:
        if p.status in ("zakonczony", "cisza") or p.name.lower() in hidden:  # paused projects stay quiet
            continue
        for t in p.tasks:
            if not t.due or t.state in ("done", "cancelled"):
                continue
            if projects.prank(t.priority) < projects.prank(r["min_priority"]):
                continue
            timed = "T" in t.due
            at = datetime.strptime(t.due, "%Y-%m-%dT%H:%M") if timed else _day(t.due).replace(hour=r["all_day_hour"])
            for off in r["task_offsets_min"]:
                when = at - timedelta(minutes=off)
                if when <= now < when + timedelta(hours=24) and now < at + timedelta(hours=12):
                    left = _left(at, now, timed)
                    out.append((f"task:{t.id}:{t.due}:{off}", f"⏰ {t.title}",
                                f"{p.name} · termin {left}" + (f" · priorytet {t.priority}" if t.priority else ""),
                                when.isoformat()))
        if p.end and p.status != "zakonczony":
            at = _day(p.end).replace(hour=r["all_day_hour"])
            done, total = p.progress()
            for off in r["project_end_offsets_min"]:
                when = at - timedelta(minutes=off)
                if when <= now < when + timedelta(hours=24) and now < at + timedelta(hours=12):
                    out.append((f"project:{p.id}:{p.end}:{off}", f"🏁 Koniec projektu {p.name}",
                                f"Planowany koniec {_left(at, now, False)} · zrobione {done}/{total}", when.isoformat()))
    return out


def _left(at: datetime, now: datetime, timed: bool) -> str:
    days = (at.date() - now.date()).days
    hour = at.strftime(" %H:%M") if timed else ""
    if days == 0:
        return "dziś" + hour
    if days == 1:
        return "jutro" + hour
    if days < 0:
        return f"minął {-days} dn. temu"
    return f"za {days} dni ({at.strftime('%d.%m')}{hour})"


def digest_text(all_projects: list, s: dict, today: date) -> tuple[str, str] | None:
    d = s["digest"]
    hidden = {p.lower() for p in s["calendar"]["hidden_projects"]}
    overdue, todays, soon, high = [], [], [], []
    limit = today + timedelta(days=d["days_ahead"])
    for p in all_projects:
        if p.status in ("zakonczony", "cisza") or p.name.lower() in hidden:
            continue
        for t in p.tasks:
            if t.state in ("done", "cancelled"):
                continue
            if not t.due:
                if d["include_undated_high"] and t.priority == "highest":
                    high.append(f"{t.title} ({p.name})")
                continue
            day = date.fromisoformat(t.due[:10])
            label = f"{t.title} ({p.name}{', ' + t.due[11:] if 'T' in t.due else ''})"
            if day < today and d["include_overdue"]:
                overdue.append(label)
            elif day == today:
                todays.append(label)
            elif today < day <= limit:
                soon.append(f"{day.strftime('%d.%m')}: {label}")
    if not (overdue or todays or soon or high):
        return None
    parts = []
    if todays:
        parts.append("Dziś: " + "; ".join(todays[:5]) + (f" (+{len(todays) - 5})" if len(todays) > 5 else ""))
    if overdue:
        parts.append(f"Zaległe ({len(overdue)}): " + "; ".join(overdue[:3]) + (" …" if len(overdue) > 3 else ""))
    if soon:
        parts.append("Wkrótce: " + "; ".join(soon[:4]) + (" …" if len(soon) > 4 else ""))
    if high:
        parts.append("Highest bez terminu: " + "; ".join(high[:3]))
    title = f"Projekty: {len(todays)} na dziś" + (f", {len(overdue)} zaległe" if overdue else "")
    return title, "\n".join(parts)


def _push(title: str, body: str, url: str = "/", tag: str | None = None) -> int:
    try:
        from src import web_push
        return web_push.send(title, body, url, tag)
    except Exception:
        logger.exception("projects: web push failed")
        return 0


def notify_tick(now: datetime | None = None) -> list[str]:
    now = now or datetime.now()
    s = settings()
    sent_state = _load("notified.json", {})
    sent = []
    all_projects = None
    reminders_due = s["reminders"]["enabled"]
    digest_due = False
    if s["digest"]["enabled"]:
        hh, mm = map(int, s["digest"]["time"].split(":"))
        digest_due = now >= now.replace(hour=hh, minute=mm, second=0, microsecond=0) and \
            sent_state.get("digest") != now.date().isoformat() and now.hour < 23
    if not (reminders_due or digest_due):
        return sent
    all_projects = projects.load_all()
    if reminders_due:
        for key, title, body, when in due_reminders(all_projects, s, now):
            if key in sent_state.get("keys", {}):
                continue
            _push(title, body, "/", "projects-" + key[:40])
            sent_state.setdefault("keys", {})[key] = now.isoformat(timespec="minutes")
            sent.append(key)
    if digest_due:
        text = digest_text(all_projects, s, now.date())
        if text:
            _push(text[0], text[1], "/", "projects-digest")
            sent.append("digest")
        sent_state["digest"] = now.date().isoformat()
    # forget keys older than 40 days
    cutoff = (now - timedelta(days=40)).isoformat()
    sent_state["keys"] = {k: v for k, v in sent_state.get("keys", {}).items() if v >= cutoff}
    _save("notified.json", sent_state)
    return sent


# ---------------------------------------------------------------- research queue

def _jobs_dir() -> str:
    d = os.path.join(_dir(), "research")
    os.makedirs(d, exist_ok=True)
    return d


def enqueue_research(project_ref: str, mode: str = "quick", focus: str = "") -> dict:
    p = projects.find_project(project_ref, projects.load_all())
    if mode not in ("quick", "deep"):
        raise projects.ProjectError("Tryb researchu: quick albo deep.")
    for job in research_jobs(20):
        if job["project"] == p.name and job["status"] in ("queued", "running"):
            raise projects.ProjectError(f"Research dla {p.name} już jest w kolejce ({job['status']}).")
    job = {"id": uuid.uuid4().hex[:12], "project": p.name, "project_id": p.id, "mode": mode,
           "focus": str(focus or "")[:500], "status": "queued", "created": int(time.time())}
    with open(os.path.join(_jobs_dir(), job["id"] + ".json"), "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False, indent=1)
    return job


def research_jobs(limit: int = 20) -> list[dict]:
    jobs = []
    for name in os.listdir(_jobs_dir()):
        if name.endswith(".json"):
            try:
                with open(os.path.join(_jobs_dir(), name), encoding="utf-8") as f:
                    jobs.append(json.load(f))
            except (OSError, ValueError):
                continue
    jobs.sort(key=lambda j: -j.get("created", 0))
    return jobs[:limit]


def _save_job(job: dict) -> None:
    path = os.path.join(_jobs_dir(), job["id"] + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def research_question(p, mode: str, focus: str) -> str:
    tasks = "; ".join(t.title for t in p.tasks[:30]) or "brak"
    items = "; ".join(i.name for i in p.items[:40]) or "brak"
    goal = p.goal.strip("- \n") if p.goal else ""
    q = [f"Projekt: {p.name}.", f"Cel: {goal}." if goal else "Cel projektu nie jest jeszcze opisany.",
         f"Tagi: {', '.join(p.tags)}." if p.tags else "", f"Obecne zadania: {items}." if items != "brak" else
         f"Obecne taski: {tasks}.", f"Skup się na: {focus}." if focus else "",
         ("Zrób wstępny research: najważniejsze pojęcia, istniejące rozwiązania i projekty, typowe podejścia, "
          "potrzebne komponenty lub narzędzia, ryzyka i pułapki, oraz sensowne kolejne kroki."
          if mode == "quick" else
          "Zrób dogłębny research: stan wiedzy, porównanie podejść i rozwiązań z konkretami (parametry, koszty, "
          "biblioteki, publikacje), ryzyka, oraz szczegółowy plan realizacji w krokach."),
         "Pisz po polsku. Podawaj źródła."]
    return " ".join(x for x in q if x)


TASKS_PROMPT = """/no_think
Jesteś asystentem planującym projekt „{project}”. Przeczytaj raport z researchu poniżej i wypisz od 3 do 8
konkretnych, wykonalnych kolejnych kroków (tasków), które wynikają z tego raportu.
Nie powtarzaj tasków, które już są: {existing}.
Sekcje checklisty projektu: {sections}. Użyj istniejącej sekcji, jeśli pasuje, albo podaj nową krótką nazwę.
{subprojects}Priorytet jednym słowem jak w pluginie Tasks: lowest, low, normal, medium, high, highest. Tytuł do 80 znaków, po polsku, zaczyna się od czasownika.
Odpowiedz WYŁĄCZNIE tablicą JSON obiektów z polami title, section, priority, description. Przykład formatu
(dla zupełnie innego projektu, nie kopiuj treści):
[{{"title": "Zmierzyć pobór prądu modułu GSM", "section": "Elektronika", "priority": "high", "description": "Bez tego nie dobierzemy akumulatora."}}]

Raport:
{report}"""


def _llm_target(s: dict, owner: str):
    """(url, model, headers): the private local endpoint used for mail (LM Studio on the GPU PC), with the
    research model. Never falls back to a cloud model."""
    from src.task_endpoint import resolve_email_candidates
    cands = resolve_email_candidates(owner)
    if not cands:
        raise RuntimeError("Brak lokalnego modelu: ustaw w Odysseusie endpoint modelu maili (LM Studio na PC).")
    url, _model, headers = cands[0]
    return url, s["research"]["model"], {**(headers or {}), "X-PC-Client": "projects-research"}


def _parse_tasks(text: str) -> list[dict]:
    """Complete {"title": ...} objects anywhere in the answer: survives a cut-off array and plain-text
    "thinking" before it. Later drafts of the same title win; at most 8."""
    found: dict[str, dict] = {}
    for m in re.finditer(r"\{[^{}]*\}", text or ""):
        try:
            x = json.loads(m.group(0))
        except ValueError:
            continue
        if not isinstance(x, dict) or not str(x.get("title") or "").strip():
            continue
        if re.search(r"max 80|short name|krótka nazwa|pobór prądu modułu GSM", str(x["title"]), re.I):
            continue  # the model echoed the format example
        title = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|#^\[\]]', " ", str(x["title"]))).strip()[:80]
        found.pop(title.lower(), None)
        found[title.lower()] = {"title": title, "section": str(x.get("section") or "")[:60].strip(),
                                "priority": projects.parse_priority(x.get("priority")) or projects.DEFAULT_PRIORITY,
                                "description": str(x.get("description") or "")[:400]}
        if x.get("subproject"):
            found[title.lower()]["subproject"] = str(x["subproject"])
    return list(found.values())[-8:]


async def run_research(job: dict) -> dict:
    from src.deep_research import DeepResearcher
    from src.task_endpoint import wake_email_model, release_email_model
    s = settings()
    owner = s["owner"]
    p = projects.find_project(job["project_id"], projects.load_all()) if job.get("project_id") else None
    if p is None:
        p = projects.find_project(job["project"], projects.load_all())
    job.update(status="running", started=int(time.time()))
    _save_job(job)
    url, model, headers = _llm_target(s, owner)
    await wake_email_model(owner)
    try:
        minutes = s["research"]["quick_minutes" if job["mode"] == "quick" else "deep_minutes"]
        quick = job["mode"] == "quick"
        researcher = DeepResearcher(
            llm_endpoint=url, llm_model=model, llm_headers=headers,
            max_rounds=2 if quick else 6, min_rounds=1 if quick else 2, max_time=minutes * 60,
            max_urls_per_round=3 if quick else 4, extraction_concurrency=2,
            max_report_tokens=3000 if quick else 8192,
            extraction_timeout=180, planning_timeout=180, query_timeout=240)
        report = await researcher.research(research_question(p, job["mode"], job.get("focus", "")))
        sources = [u.get("url") for u in researcher.analyzed_urls if u.get("url")][:30]
        proposals = []
        if s["research"]["propose_tasks"] and report:
            from src.llm_core import llm_call_async
            from src.research_utils import strip_thinking
            sections = sorted({i.section for i in p.items if i.section}) or ["Do sklasyfikowania"]
            raw = await llm_call_async(url=url, model=model, headers=headers, temperature=0.2, max_tokens=8000,
                                       timeout=400, messages=[{"role": "user", "content": TASKS_PROMPT.format(
                                           project=p.name, existing="; ".join(t.title for t in p.tasks) or "brak",
                                           sections=", ".join(sections), report=report[:12000],
                                           subprojects=f"Podprojekty: {', '.join(p.subprojects)}. Dodaj pole subproject z jednym "
                                           "z nich, jeśli task go dotyczy.\n" if p.subprojects else "")}])
            proposals = _parse_tasks(strip_thinking(raw))
    finally:
        await release_email_model(owner)
    day = date.today().isoformat()
    note_rel = f"{p.dir}/{p.name} - research {day}" + ("" if job["mode"] == "quick" else " (deep)") + ".md"
    n = 2
    while os.path.exists(projects.vault.resolve(note_rel)):
        note_rel = re.sub(r"( \(\d+\))?\.md$", f" ({n}).md", note_rel)
        n += 1
    body = [f"# Research: {p.name}", "", f"Projekt: [[{p.name}]]", f"Tryb: {'wstępny' if job['mode'] == 'quick' else 'dogłębny'}"
            f" · model: {model} · {datetime.now().strftime('%Y-%m-%d %H:%M')}"]
    if job.get("focus"):
        body.append(f"Fokus: {job['focus']}")
    body += ["", report or "_Brak wyników._", ""]
    if sources:
        body += ["## Przejrzane źródła", ""] + [f"- {u}" for u in sources] + [""]
    if proposals:
        body += ["## Proponowane taski", "", "Czekają na zatwierdzenie w oknie „Porządki w vaulcie”.", ""]
        body += [f"- {x['title']} ({x['section'] or 'bez sekcji'}, priorytet {x['priority']}) — {x['description']}"
                 for x in proposals] + [""]
    fm = ["tags:", "  - research", f'project: "[[{p.name}]]"', f"date: {day}"]
    projects.write_atomic(projects.vault.resolve(note_rel), projects.join_note("", fm, "\n".join(body), "\n"))
    plan_id = None
    if proposals:
        batch = projects.Batch()
        all_projects = projects.load_all()
        made = []
        for x in proposals:
            try:
                projects.op_create_task(batch, all_projects, p.name, x["title"], section=x["section"],
                                        priority=x["priority"], description=x["description"],
                                        subproject=x.get("subproject") if x.get("subproject") in p.subprojects else "")
                made.append(x["title"])
            except projects.ProjectError:
                continue  # duplicate or bad name: skip that one
        if batch.changes:
            plan = projects.vault.propose([], f"Taski z researchu „{p.name}”: " + "; ".join(made)[:400],
                                          edits=batch.edits(), kind="projects-research")
            plan_id = plan["id"]
    job.update(status="done", finished=int(time.time()), note=note_rel, proposals=len(proposals), plan_id=plan_id)
    _save_job(job)
    _push(f"Research gotowy: {p.name}", f"Notatka: {note_rel.rsplit('/', 1)[-1]}" +
          (f" · {len(proposals)} tasków do zatwierdzenia w „Porządki w vaulcie”" if proposals else ""),
          "/vault" if plan_id else "/", "projects-research")
    return job


async def research_tick() -> None:
    queued = [j for j in research_jobs(50) if j["status"] == "queued"]
    for job in sorted(queued, key=lambda j: j["created"])[:1]:
        try:
            await run_research(job)
        except Exception as exc:
            logger.exception("projects research failed")
            job.update(status="error", finished=int(time.time()), error=f"{type(exc).__name__}: {exc}"[:400])
            _save_job(job)
            _push(f"Research nie wyszedł: {job['project']}", job["error"][:200], "/", "projects-research")


def recover_jobs() -> None:
    """A job left 'running' by a restart goes back to the queue once."""
    for job in research_jobs(50):
        if job["status"] == "running":
            if job.get("retried"):
                job.update(status="error", error="Przerwany restartem dwa razy.")
            else:
                job.update(status="queued", retried=True)
            _save_job(job)


# ---------------------------------------------------------------- loop

_state: dict = {"sig": None}


def status() -> dict:
    return {"last_sync": _state.get("last_sync"), "last_counts": _state.get("last_counts"),
            "research": research_jobs(5)}


async def loop() -> None:
    recover_jobs()
    research_task = None
    while True:
        try:
            await asyncio.to_thread(sync_calendar)
        except Exception:
            logger.exception("projects: calendar sync failed")
        try:
            await asyncio.to_thread(notify_tick)
        except Exception:
            logger.exception("projects: notifications failed")
        try:
            await asyncio.to_thread(projects.vault.notify_new_conflicts)
        except Exception:
            logger.exception("vault: conflict check failed")
        if research_task is None or research_task.done():
            research_task = asyncio.create_task(research_tick())  # long; must not block reminders
        await asyncio.sleep(LOOP_SECONDS)
