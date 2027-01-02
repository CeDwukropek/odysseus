"""Obsidian projects: parsing both layouts, typed writes that keep checklist and task notes in step,
conflict refusal, the one-off cleanup plan, and the calendar/reminder/digest side, on a synthetic vault."""
import json
import os
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import core.database as cdb
from src import projects as P, projects_service as S, vault

BASE = "Projekty/projekty_2025-2026/Projects"


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8", newline="") as f:
        return f.read()


@pytest.fixture
def root(tmp_path):
    r = str(tmp_path / "vault")
    d = f"{BASE}/0_W TRAKCIE/Dron"
    write(r, f"{d}/Dron.md", "---\npriority: high\ntags:\n  - drony\ndone: false\nstart date: 2026-03-11\nend date:\n---\n"
                             "### Zakres obowiązków\n#### 1. Rama\n- [ ] model\n\t- [x] ramiona\n- [ ] środek masy\n")
    # Mixed line endings and a BOM, as found in the real vault.
    write(r, f"{d}/Dron - ramiona.md", "﻿---\npriority: 3\ntags:\n  - drony\ndone: false\ndue: null\n"
                                       "project: \"[[Dron]]\"\n---\r\n# ramiona\r\n\r\nProjekt: [[Dron]]\r\nSekcja: Rama\r\n"
                                       "Zadanie nadrzędne: model\r\n\r\n## Zadanie\r\n- [ ] ramiona\r\n")
    write(r, f"{d}/Dron - model.md", "---\npriority: normal\ntags:\ndone: false\ndue: 2026-12-20\nproject: \"[[Dron]]\"\n---\n"
                                     "# model\n\n## Zadanie\n- [ ] model\n")
    write(r, f"{BASE}/0_CISZA/Pusty/notatka.md", "# luźna notatka\n")
    write(r, f"{BASE}/Nowy/Nowy.md", "---\nid: abc12345\nstatus: w_trakcie\npriority: 2\ntags:\n  - web\ndone: false\n"
                                     "start date: 2026-12-01\nend date: 2026-12-31\n---\n# Nowy\n\n## Cel\n\n- strona\n\n"
                                     "## Zakres obowiązków\n\n### 1. Front\n\n- [ ] \n\n## Notatki\n\n- \n")
    return r


def test_reads_both_layouts_and_links_checklist_to_tasks(root):
    ps = {p.name: p for p in P.load_all(root)}
    assert set(ps) == {"Dron", "Pusty", "Nowy"}
    dron = ps["Dron"]
    assert dron.status == "w_trakcie" and dron.status_from_folder and dron.priority == "high"
    ramiona = next(t for t in dron.tasks if t.title == "ramiona")
    assert ramiona.priority == "normal" and ramiona.tags == ["drony"]            # BOM + mixed endings parsed
    assert ramiona.item is not None and ramiona.item.parent.name == "model"
    assert ramiona.state == "done"                                         # checklist ticked, file not yet
    assert ps["Nowy"].items == [] and ps["Nowy"].status == "w_trakcie"     # empty placeholder is no task
    assert ps["Pusty"].note is None and ps["Pusty"].status == "cisza"
    issues = P.check_consistency(dron)
    assert any("ramiona" in i for i in issues)


def test_create_update_complete_keep_note_and_files_in_step(root):
    P.run("create_task", {"project": "Dron", "title": "silniki", "section": "Rama", "priority": "highest",
                          "due": "2026-12-22T18:00"}, root=root)
    P.run("create_task", {"project": "Dron", "title": "test", "parent": "ramiona"}, root=root)
    P.run("create_task", {"project": "Dron", "title": "lut", "section": "Elektronika"}, root=root)
    note = read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md")
    assert "- [ ] [[Dron - silniki|silniki]]" in note
    assert "\t\t- [ ] [[Dron - test|test]]" in note
    assert "#### 2. Elektronika" in note and "[[Dron - lut|lut]]" in note
    task = read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron - silniki.md")
    assert "priority: highest" in task and "due: 2026-12-22T18:00" in task and "  - drony" in task

    P.run("update_task", {"task": "silniki", "title": "silniki i śmigła", "add_tags": ["zakupy"], "due": ""}, root=root)
    assert not os.path.exists(os.path.join(root, f"{BASE}/0_W TRAKCIE/Dron/Dron - silniki.md"))
    renamed = read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron - silniki i śmigła.md")
    assert "# silniki i śmigła" in renamed and "  - zakupy" in renamed and "due:\n" in renamed
    assert "[[Dron - silniki i śmigła|silniki i śmigła]]" in read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md")

    P.run("update_task", {"task": "lut", "parent": "model"}, root=root)
    note = read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md")
    assert "\t- [ ] [[Dron - lut|lut]]" in note

    P.run("set_task_state", {"task": "model", "state": "in_progress"}, root=root)
    assert "- [/] model" in read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md")

    res = P.run("complete_project", {"project": "Dron"}, root=root)
    assert "środek masy" in res["closed_tasks"]
    dron = next(p for p in P.load_all(root) if p.name == "Dron")
    assert dron.status == "zakonczony" and dron.done and dron.end == date.today().isoformat()
    assert all(t.state == "done" and t.done for t in dron.tasks)
    assert all(i.state == "done" for i in dron.items)


def test_new_project_and_task_fill_template_placeholder(root):
    P.run("create_project", {"name": "Stacja", "status": "w_trakcie", "tags": ["iot"], "sections": ["Sprzęt"]}, root=root)
    P.run("create_task", {"project": "Stacja", "title": "BME280", "section": "Sprzęt"}, root=root)
    note = read(root, f"{BASE}/Stacja/Stacja.md")
    assert "status: w_trakcie" in note and "- [ ] [[Stacja - BME280|BME280]]" in note and "- [ ] \n" not in note
    with pytest.raises(P.ProjectError):
        P.run("create_project", {"name": "Stacja"}, root=root)
    with pytest.raises(P.ProjectError):
        P.run("create_task", {"project": "Stacja", "title": "zły/znak"}, root=root)


def test_a_note_changed_meanwhile_refuses_the_whole_batch(root):
    batch = P.Batch(root)
    P.op_set_task_state(batch, P.load_all(root), "model", "done")
    rel = f"{BASE}/0_W TRAKCIE/Dron/Dron - model.md"
    write(root, rel, read(root, rel) + "\nz telefonu\n")
    before = read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md")
    with pytest.raises(P.ProjectError):
        batch.apply()
    assert read(root, f"{BASE}/0_W TRAKCIE/Dron/Dron.md") == before


def test_cleanup_plan_flattens_and_normalises_through_an_approved_vault_plan(root, tmp_path):
    plans = str(tmp_path / "plans")
    plan = P.cleanup_plan(root)
    assert {m["to"] for m in plan["moves"]} == {f"{BASE}/Dron", f"{BASE}/Pusty"}
    stored = vault.propose(plan["moves"], "porządki", root=root, plans_dir=plans, edits=plan["edits"],
                           remove_dirs=plan["remove_dirs"], report=plan["report"])
    assert os.path.exists(os.path.join(root, f"{BASE}/0_W TRAKCIE"))  # nothing before approval
    vault.apply_plan(stored["id"], root=root, plans_dir=plans)
    assert sorted(os.listdir(os.path.join(root, BASE))) == ["Dron", "Nowy", "Pusty"]
    ps = {p.name: p for p in P.load_all(root)}
    assert ps["Dron"].meta["status"] == "w_trakcie" and ps["Dron"].meta["priority"] == "high" and ps["Dron"].meta["id"]
    assert ps["Pusty"].note is not None and ps["Pusty"].status == "cisza"
    ramiona = next(t for t in ps["Dron"].tasks if t.title == "ramiona")
    assert ramiona.done is True                                             # checklist won
    assert P.check_consistency(ps["Dron"]) == []


def test_plan_with_stale_edit_writes_nothing(root, tmp_path):
    plans = str(tmp_path / "plans")
    plan = P.cleanup_plan(root)
    stored = vault.propose(plan["moves"], "x", root=root, plans_dir=plans, edits=plan["edits"])
    rel = f"{BASE}/0_W TRAKCIE/Dron/Dron.md"
    write(root, rel, read(root, rel) + "zmiana\n")
    with pytest.raises(vault.VaultError):
        vault.apply_plan(stored["id"], root=root, plans_dir=plans)
    assert os.path.exists(os.path.join(root, f"{BASE}/0_W TRAKCIE/Dron"))
    assert vault.list_plans(plans)[0]["status"] == "pending"


def test_invert_numeric_priorities_on_request(root):
    edits = {e["path"]: e for e in P.cleanup_plan(root, invert_numeric=True)["edits"]}
    assert "priority: high" in edits[f"{BASE}/Nowy/Nowy.md"]["content"]       # 2 = high when 1 was the top
    assert "priority: normal" in edits[f"{BASE}/0_W TRAKCIE/Dron/Dron - ramiona.md"]["content"]
    plain = {e["path"]: e for e in P.cleanup_plan(root)["edits"]}
    assert "priority: low" in plain[f"{BASE}/Nowy/Nowy.md"]["content"]          # 2 = low on the 5 = highest reading
    assert "priority: high\n" in plain[f"{BASE}/0_W TRAKCIE/Dron/Dron.md"]["content"]  # words stay


def settings(**cal):
    s = S.validate_settings({})
    s["calendar"].update(cal)
    return s


def test_calendar_events_follow_settings(root):
    ps = P.load_all(root)
    ev = S.desired_events(ps, settings()["calendar"], today=date(2026, 12, 16))
    keys = {e["key"]: e for e in ev}
    model = next(t for p in ps for t in p.tasks if t.title == "model")
    nowy = next(p for p in ps if p.name == "Nowy")
    assert f"task:{model.id}" in keys and keys[f"task:{model.id}"]["all_day"]
    assert f"project:{nowy.id}" in keys                                        # has an end date
    assert keys[f"project:{nowy.id}"]["dtend"] == datetime(2027, 1, 1)
    assert not any(k.startswith("project:") and "Dron" in v["summary"] for k, v in keys.items())  # no end date
    ev = S.desired_events(ps, settings(project_spans="always", split="per_tag", color_by="tag",
                                       tag_colors={"web": "#123456"})["calendar"], today=date(2026, 12, 16))
    cals = {e["calendar_name"] for e in ev}
    assert "Projekty #web" in cals and "Projekty #drony" in cals
    assert any(e["color"] == "#123456" for e in ev)
    assert S.desired_events(ps, settings(tags_mode="include", tags=["web"])["calendar"]) and all(
        "web" in e["tags"] for e in S.desired_events(ps, settings(tags_mode="include", tags=["web"])["calendar"]))
    assert S.desired_events(ps, settings(min_priority="highest", project_spans="never")["calendar"]) == []
    assert S.desired_events(ps, settings(statuses=["cisza"])["calendar"]) == []


def test_calendar_sync_upserts_and_prunes(root, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cal.db'}")
    cdb.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    ps = P.load_all(root)
    ev = S.desired_events(ps, settings()["calendar"], today=date(2026, 12, 16))
    with Session() as db:
        first = S.apply_calendar(db, "admin", ev)
        db.commit()
        again = S.apply_calendar(db, "admin", ev)
        db.commit()
        assert first["created"] == len(ev) and again["unchanged"] == len(ev)
        cal = db.query(cdb.CalendarCal).filter_by(source=S.SOURCE).one()
        assert cal.name == "Projekty" and S.is_read_only(cal)
        pruned = S.apply_calendar(db, "admin", ev[:1])
        db.commit()
        assert pruned["deleted"] == len(ev) - 1
        S.apply_calendar(db, "admin", [dict(e, calendar="tag:web", calendar_name="Projekty #web") for e in ev[:1]])
        db.commit()
        assert [c.name for c in db.query(cdb.CalendarCal).filter_by(source=S.SOURCE)] == ["Projekty #web"]
    engine.dispose()


def test_reminders_and_digest(root):
    ps = P.load_all(root)
    s = S.validate_settings({})
    rem = S.due_reminders(ps, s, datetime(2026, 12, 19, 9, 30))            # model due 20.12, 1 day before at 9:00
    assert any("model" in r[1] for r in rem)
    assert S.due_reminders(ps, s, datetime(2026, 12, 10, 9, 0)) == []
    title, body = S.digest_text(ps, s, date(2026, 12, 18))
    assert "model" in body and "Wkrótce" in body
    title, body = S.digest_text(ps, s, date(2026, 12, 21))
    assert "Zaległe" in body


def test_settings_validation_drops_junk():
    s = S.validate_settings({"calendar": {"split": "nope", "min_priority": "bogus", "tag_colors": {"a": "red", "b": "#aabbcc"},
                                          "statuses": ["w_trakcie", "x"]},
                             "digest": {"time": "25:00"}, "unknown": 1})
    assert s["calendar"]["split"] == "single" and s["calendar"]["min_priority"] == "lowest"
    assert s["calendar"]["tag_colors"] == {"b": "#aabbcc"} and s["calendar"]["statuses"] == ["w_trakcie"]
    assert s["digest"]["time"] == "08:00" and "unknown" not in s


def test_research_tasks_are_parsed_defensively():
    out = S._parse_tasks('Oto taski: [{"title": "Dobór / silników", "section": "Napęd", "priority": "high"}, {"x": 1}]')
    assert out == [{"title": "Dobór silników", "section": "Napęd", "priority": "high", "description": ""}]
    assert S._parse_tasks("brak json") == []


def test_research_task_parser_drops_echoed_format_example():
    raw = '[{"title": "short name (max 80 chars)", "section": "x"}, {"title": "Zmierzyć pobór prądu modułu GSM"}, {"title": "Wydrukować ramię testowe"}]'
    assert [t["title"] for t in S._parse_tasks(raw)] == ["Wydrukować ramię testowe"]


def test_research_task_parser_survives_thinking_text_and_a_cut_off_array():
    raw = ('Here is my thinking: maybe {"title": "Wydrukować ramię"} ... final:\n'
           '[{"title": "Wydrukować ramię", "priority": "highest"}, {"title": "Policzyć ciąg", "section": "Napęd"}, {"title": "Urwa')
    out = S._parse_tasks(raw)
    assert [t["title"] for t in out] == ["Wydrukować ramię", "Policzyć ciąg"] and out[0]["priority"] == "highest"


def test_priority_words_follow_the_tasks_plugin(root):
    assert P.parse_priority("High") == "high" and P.parse_priority("none") == "normal" and P.parse_priority("x") is None
    assert P.parse_priority(5) == "highest" and P.parse_priority(5, inverted=True) == "lowest"
    assert P.prank("medium") > P.prank("normal") > P.prank("low") and P.prank(None) == P.prank("normal")
    P.run("create_task", {"project": "Dron", "title": "x", "priority": "medium"}, root=root)
    with pytest.raises(P.ProjectError):
        P.run("create_task", {"project": "Dron", "title": "y", "priority": "pilne"}, root=root)
    t = next(t for p in P.load_all(root) for t in p.tasks if t.title == "x")
    assert t.priority == "medium"


@pytest.fixture
def firma(root):
    d = f"{BASE}/Firma"
    write(root, f"{d}/Firma.md", "---\nid: f1f1f1f1\nstatus: w_trakcie\n---\n# Firma\n\n## Cel\n\n- \n\n## Zakres obowiązków\n\n"
                                 "- [ ] [[Firma - wspólne|wspólne]]\n\n### 1. Automatyzacja\n\n- [ ] [[Firma - szablon|szablon]]\n")
    task = "---\npriority: normal\ndone: false\nproject: \"[[Firma]]\"\n---\n# x\n\nProjekt: [[Firma]]\n"
    write(root, f"{d}/Firma - wspólne.md", task)
    write(root, f"{d}/Umowy/Firma - szablon.md", task)
    write(root, f"{d}/Strona/Strona.md", "# Strona\n")
    write(root, f"{d}/Pojęcia/luźna.md", "# notatka\n")
    return root


def test_subprojects_are_visible_and_their_names_resolve(firma):
    p = next(x for x in P.list_projects(root=firma) if x["name"] == "Firma")
    assert p["subprojects"] == ["Strona", "Umowy"]                         # a plain notes folder is not one
    details = P.project_details("umowy", root=firma)
    assert details["name"] == "Firma" and details["asked_subproject"] == "Umowy"
    tasks = {t["title"]: t for t in details["tasks"]}
    assert tasks["szablon"]["subproject"] == "Umowy" and "subproject" not in tasks["wspólne"]
    assert "section" not in tasks["wspólne"]                               # directly under the scope heading, not "Cel"
    with pytest.raises(P.ProjectError, match="podprojekt"):                # must not close the whole project
        P.run("complete_project", {"project": "Umowy"}, root=firma)


def test_new_task_goes_to_the_subproject_and_forgetting_it_is_refused(firma):
    with pytest.raises(P.ProjectError, match="Strona, Umowy"):
        P.run("create_task", {"project": "Firma", "title": "a"}, root=firma)
    assert P.run("create_task", {"project": "Umowy", "title": "b"}, root=firma)["path"].endswith("Firma/Umowy/Firma - b.md")
    assert P.run("create_task", {"project": "Firma", "title": "c", "subproject": "strona"},
                 root=firma)["path"].endswith("Firma/Strona/Firma - c.md")
    assert P.run("create_task", {"project": "Firma", "title": "d", "subproject": ""},
                 root=firma)["path"].endswith("Firma/Firma - d.md")
    with pytest.raises(P.ProjectError):
        P.run("create_task", {"project": "Firma", "title": "e", "subproject": "../Nowy"}, root=firma)
    note = read(firma, f"{BASE}/Firma/Firma.md")
    assert "[[Firma - szablon|szablon]]\n- [ ] [[Firma - b|b]]" in note    # section its tasks already use
    assert "### 2. Strona\n\n- [ ] [[Firma - c|c]]" in note


def test_task_moves_between_subprojects_and_projects(firma):
    P.run("update_task", {"task": "wspólne", "subproject": "Umowy", "title": "ogólne"}, root=firma)
    assert "# ogólne" in read(firma, f"{BASE}/Firma/Umowy/Firma - ogólne.md")
    assert not os.path.exists(os.path.join(firma, f"{BASE}/Firma/Firma - wspólne.md"))
    assert "[[Firma - szablon|szablon]]\n- [ ] [[Firma - ogólne|ogólne]]" in read(firma, f"{BASE}/Firma/Firma.md")
    P.run("update_task", {"task": "ogólne", "subproject": ""}, root=firma)
    assert os.path.exists(os.path.join(firma, f"{BASE}/Firma/Firma - ogólne.md"))
    with pytest.raises(P.ProjectError, match="podprojekty"):
        P.run("update_task", {"task": "model", "move_to_project": "Firma"}, root=firma)
    P.run("update_task", {"task": "model", "move_to_project": "Strona"}, root=firma)
    assert "Sekcja: Strona" in read(firma, f"{BASE}/Firma/Strona/Firma - model.md")


def test_completing_a_project_over_mcp_only_proposes_a_plan(root, tmp_path, monkeypatch):
    from mcp_servers import projects_server as M
    monkeypatch.setattr(vault, "VAULT_ROOT", root)
    monkeypatch.setattr(vault, "_plans_dir", lambda: str(tmp_path / "plans"))
    monkeypatch.setattr(M, "_notify", lambda *a: None)
    rel = f"{BASE}/0_W TRAKCIE/Dron/Dron.md"
    before = read(root, rel)
    first, res = M.run("projects_complete", {"project": "Dron"}), M.run("projects_complete", {"project": "Dron"})
    assert read(root, rel) == before and res["pending"] and "model" in res["tasks_to_close"]
    assert [p["id"] for p in vault.list_plans() if p["status"] == "pending"] == [res["plan_id"]] != [first["plan_id"]]
    vault.apply_plan(res["plan_id"])
    assert next(p for p in P.load_all(root) if p.name == "Dron").status == "zakonczony"
    assert "pending" not in M.run("projects_complete", {"project": "Dron"})


def test_rename_project_moves_files_and_links_together(firma, tmp_path, monkeypatch):
    from mcp_servers import projects_server as M
    monkeypatch.setattr(vault, "VAULT_ROOT", firma)
    monkeypatch.setattr(S, "_dir", lambda: str(tmp_path))
    S.save_settings({"calendar": {"hidden_projects": ["firma"], "project_colors": {"Firma": "#112233"}}})
    write(firma, "Uczelnia/x.md", "[[Firma]] [[Firma|Firma]] ![[Projects/Firma/Umowy/Firma - szablon.md#Opis|wzór]] [[Firmament]] "
                                  "[[Firma - brak pliku]]\r\n")
    before = P.project_details("Firma", root=firma)
    with pytest.raises(P.ProjectError, match="już istnieje"):
        M.run("projects_rename", {"project": "Firma", "name": "nowy"})
    M.run("projects_rename", {"project": "Firma", "name": "Spółka"})
    after = P.project_details("Spółka", root=firma)
    assert not os.path.exists(os.path.join(firma, f"{BASE}/Firma"))
    assert after["id"] == before["id"] and after["subprojects"] == before["subprojects"]
    assert [(t["title"], t.get("section")) for t in after["tasks"]] == [(t["title"], t.get("section")) for t in before["tasks"]]
    assert "tasks_not_in_checklist" not in after
    assert "# Spółka\n" in read(firma, f"{BASE}/Spółka/Spółka.md")
    assert read(firma, "Uczelnia/x.md") == ("[[Spółka]] [[Spółka|Spółka]] ![[Projects/Spółka/Umowy/Spółka - szablon.md#Opis|wzór]] "
                                            "[[Firmament]] [[Firma - brak pliku]]\r\n")
    assert S.settings()["calendar"]["hidden_projects"] == ["Spółka"]
    assert S.settings()["calendar"]["project_colors"] == {"Spółka": "#112233"}
    with pytest.raises(P.ProjectError, match="już nazywa się"):
        M.run("projects_rename", {"project": "Spółka", "name": "Spółka"})


def test_rename_repairs_a_folder_renamed_by_hand(firma):
    os.rename(os.path.join(firma, f"{BASE}/Firma"), os.path.join(firma, f"{BASE}/Firmy"))
    assert P.project_details("Firmy", root=firma)["tasks"] == []
    P.run("rename_project", {"project": "Firmy", "name": "Firmy"}, root=firma)
    p = P.project_details("Firmy", root=firma)
    assert p["id"] == "f1f1f1f1" and {t["title"] for t in p["tasks"]} == {"wspólne", "szablon"}
