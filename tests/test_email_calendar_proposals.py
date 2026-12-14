import asyncio
import json

import pytest

import routes.email_helpers as eh
import src.email_calendar_proposals as ecp


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(eh, "SCHEDULED_DB", str(tmp_path / "s.db"))


CREATE = {"action": "create_event", "summary": "Spotkanie B+R", "dtstart": "2099-01-15T10:00:00"}


def test_describe_uses_existing_event_title():
    old = {"u1": {"title": "Konsultacje", "start": "2099-01-10T12:00:00"}}
    assert ecp.describe(CREATE, old) == "Dodać: Spotkanie B+R — 2099-01-15 10:00"
    assert ecp.describe({"action": "update_event", "uid": "u1", "dtstart": "2099-01-11T09:00:00"}, old) == "Przesunąć: Konsultacje → 2099-01-11 09:00"
    assert ecp.describe({"action": "delete_event", "uid": "u1"}, old) == "Odwołać: Konsultacje (2099-01-10 12:00)"


def test_propose_dedupes_and_lists_only_own_future():
    a = ecp.propose("admin", CREATE, "x", "mail")
    assert ecp.propose("admin", dict(CREATE), "x", "other mail") == a
    ecp.propose("admin", {**CREATE, "dtstart": "2000-01-01T10:00:00"}, "old", "mail")
    ecp.propose("bob", CREATE, "x", "mail")
    assert [p["id"] for p in ecp.list_pending("admin")] == [a]


def test_accept_runs_calendar_once_and_reject_does_not(monkeypatch):
    import src.tool_implementations as ti
    calls = []

    async def fake(content, owner=None):
        calls.append((json.loads(content), owner))
        return {"exit_code": 0}

    monkeypatch.setattr(ti, "do_manage_calendar", fake)
    a = ecp.propose("admin", CREATE, "x", "mail")
    b = ecp.propose("admin", {**CREATE, "summary": "Inne"}, "y", "mail")
    assert asyncio.run(ecp.resolve("admin", a, True)) == {"ok": True}
    assert asyncio.run(ecp.resolve("admin", b, False)) == {"ok": True}
    assert calls == [(CREATE, "admin")]
    assert ecp.list_pending("admin") == []
    with pytest.raises(KeyError):
        asyncio.run(ecp.resolve("admin", a, True))
    with pytest.raises(KeyError):
        asyncio.run(ecp.resolve("bob", b, True))


def test_mentions_event_needs_a_title_word_and_tolerates_inflection():
    exam = {"title": "Egzamin zawodowy Emisia", "start": "2099-01-05T00:00:00"}
    assert not ecp.mentions_event(exam, "Re: prace B+R - PK2071\nCzy możemy przesunąć spotkanie na czwartek?")
    assert ecp.mentions_event(exam, "Termin egzaminu zawodowego został zmieniony")
    assert not ecp.mentions_event(None, "cokolwiek")
    assert not ecp.mentions_event({"title": "B+R"}, "B+R spotkanie")  # no word long enough to trust
