import json
import os

import pytest

from src import vault


@pytest.fixture
def v(tmp_path):
    root = tmp_path / "vault"
    (root / "Inbox").mkdir(parents=True)
    (root / "Uczelnia" / "Sem3" / "Metrologia").mkdir(parents=True)
    (root / ".obsidian").mkdir()
    (root / ".obsidian" / "app.json").write_text("{}")
    (root / "Inbox" / "Wykład 3.md").write_text("# Wykład 3\nPomiar rezystancji mostkiem\n")
    (root / "Uczelnia" / "Sem3" / "Metrologia" / "Metrologia.md").write_text(
        "Notatki: [[Inbox/Wykład 3]] i [[Inbox/Wykład 3|w3]] oraz [[Wykład 3]] i [[Inbox/Wykład 30]]\n")
    return str(root), str(tmp_path / "plans")


def test_paths_cannot_escape_or_touch_hidden_folders(v):
    root, _ = v
    for bad in ("../etc/passwd", "Inbox/../../x", ".obsidian/app.json", "Uczelnia/.git/config"):
        with pytest.raises(vault.VaultError):
            vault.resolve(bad, root)
    assert vault.resolve("/Inbox/", root) == os.path.join(root, "Inbox")


def test_tree_hides_config_and_search_finds_text_and_names(v):
    root, _ = v
    entries = vault.tree("", 3, root)
    assert "Inbox/Wykład 3.md" in entries and not any(".obsidian" in e for e in entries)
    hits = vault.search("mostkiem", root=root)
    assert hits == [{"path": "Inbox/Wykład 3.md", "line": 2, "text": "Pomiar rezystancji mostkiem"}]
    assert vault.search("wykład 3", root=root)[0]["line"] == 0  # file name match


def test_tree_on_a_file_says_so_instead_of_an_empty_list(v):
    root, _ = v
    with pytest.raises(vault.VaultError, match="To plik.*vault_read"):
        vault.tree("Inbox/Wykład 3.md", 2, root)
    assert vault.tree("Uczelnia/Sem3/Metrologia", 2, root) == ["Uczelnia/Sem3/Metrologia/Metrologia.md"]


def test_edit_replaces_one_exact_fragment_and_keeps_the_rest(v):
    root, _ = v
    note = "Uczelnia/Sem3/Metrologia/Metrologia.md"
    vault.write(note, "## Zaliczenie\nKolokwium: TBA\n", "append", root)
    vault.edit(note, "Kolokwium: TBA", "Kolokwium: na platformie Delta", root)
    text = vault.read(note, root)
    assert "Kolokwium: na platformie Delta" in text and text.startswith("Notatki: [[Inbox/Wykład 3]]")
    for old, msg in (("nie ma mnie", "Nie ma takiego fragmentu"), ("Wykład 3", "występuje"), ("", "Podaj fragment")):
        with pytest.raises(vault.VaultError, match=msg):
            vault.edit(note, old, "x", root)
    with pytest.raises(vault.VaultError, match="folder"):
        vault.edit("Uczelnia/Sem3", "a", "b", root)


def test_edit_keeps_windows_line_endings(v):
    root, _ = v
    path = os.path.join(root, "Inbox", "crlf.md")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("a\r\nTermin: ?\r\nb\r\n")
    vault.edit("Inbox/crlf.md", "a\nTermin: ?", "a\nTermin: 20.01", root)  # as vault_read shows it
    with open(path, encoding="utf-8", newline="") as f:
        assert f.read() == "a\r\nTermin: 20.01\r\nb\r\n"


def test_write_modes(v):
    root, _ = v
    vault.write("Uczelnia/Sem3/Nowy/Notatka.md", "A", "create", root)
    with pytest.raises(vault.VaultError):
        vault.write("Uczelnia/Sem3/Nowy/Notatka.md", "B", "create", root)
    vault.write("Uczelnia/Sem3/Nowy/Notatka.md", "B", "append", root)
    assert vault.read("Uczelnia/Sem3/Nowy/Notatka.md", root) == "A\nB"
    vault.write("Uczelnia/Sem3/Nowy/Notatka.md", "C", "overwrite", root)
    assert vault.read("Uczelnia/Sem3/Nowy/Notatka.md", root) == "C"
    with pytest.raises(vault.VaultError):
        vault.write("Dokumenty/skrypt.py", "x", "create", root)


def test_propose_moves_nothing_and_validates(v):
    root, plans = v
    plan = vault.propose([{"from": "Inbox/Wykład 3.md", "to": "Uczelnia/Sem3/Metrologia/Wykład 3.md"}], "Wykład z metrologii", root, plans)
    assert os.path.exists(os.path.join(root, "Inbox", "Wykład 3.md"))  # proposing moves nothing
    assert vault.list_plans(plans)[0]["status"] == "pending" and plan["moves"][0]["from"] == "Inbox/Wykład 3.md"
    with pytest.raises(vault.VaultError):  # destination exists
        vault.propose([{"from": "Inbox/Wykład 3.md", "to": "Uczelnia/Sem3/Metrologia/Metrologia.md"}], "", root, plans)
    with pytest.raises(vault.VaultError):  # two moves onto one target
        vault.propose([{"from": "Inbox/Wykład 3.md", "to": "X.md"}, {"from": "Uczelnia", "to": "X.md"}], "", root, plans)
    with pytest.raises(vault.VaultError):  # folder into itself
        vault.propose([{"from": "Uczelnia", "to": "Uczelnia/Sub"}], "", root, plans)


def test_apply_moves_and_fixes_path_links_only(v):
    root, plans = v
    plan = vault.propose([{"from": "Inbox/Wykład 3.md", "to": "Uczelnia/Sem3/Metrologia/Wykład 3.md"}], "r", root, plans)
    done = vault.apply_plan(plan["id"], root, plans)
    assert done["status"] == "applied" and done["results"][0]["ok"] and done["links_fixed"] == 1
    assert os.path.exists(os.path.join(root, "Uczelnia", "Sem3", "Metrologia", "Wykład 3.md"))
    note = vault.read("Uczelnia/Sem3/Metrologia/Metrologia.md", root)
    assert "[[Uczelnia/Sem3/Metrologia/Wykład 3]]" in note and "[[Uczelnia/Sem3/Metrologia/Wykład 3|w3]]" in note
    assert "[[Wykład 3]]" in note and "[[Inbox/Wykład 30]]" in note  # name links and other notes untouched
    with pytest.raises(vault.VaultError):
        vault.apply_plan(plan["id"], root, plans)  # only once


def test_folder_move_rewrites_prefix_and_reject_keeps_files(v):
    assert vault.rewrite_links("[[Inbox/Sub/A]] [[Inboxy/A]]", "Inbox", "Archiwum/Inbox", True) == "[[Archiwum/Inbox/Sub/A]] [[Inboxy/A]]"
    root, plans = v
    plan = vault.propose([{"from": "Inbox", "to": "Archiwum/Inbox"}], "r", root, plans)
    assert vault.reject_plan(plan["id"], plans)["status"] == "rejected"
    assert os.path.isdir(os.path.join(root, "Inbox"))
    with pytest.raises(vault.VaultError):
        vault.apply_plan(plan["id"], root, plans)


def test_apply_skips_a_move_whose_target_appeared_meanwhile(v):
    root, plans = v
    plan = vault.propose([{"from": "Inbox/Wykład 3.md", "to": "Nowy.md"}], "r", root, plans)
    open(os.path.join(root, "Nowy.md"), "w").close()
    done = vault.apply_plan(plan["id"], root, plans)
    assert not done["results"][0]["ok"] and os.path.exists(os.path.join(root, "Inbox", "Wykład 3.md"))


def test_bad_plan_ids_are_rejected(v):
    _, plans = v
    for bad in ("../../etc", "zz", ""):
        with pytest.raises(vault.VaultError):
            vault.apply_plan(bad, plans_dir=plans)


def test_unwritable_plan_moves_nothing(v, monkeypatch):
    root, plans = v
    plan = vault.propose([{"from": "Inbox/Wykład 3.md", "to": "Nowy.md"}], "r", root, plans)

    def refuse(*a, **k):
        raise PermissionError("read-only plan")

    monkeypatch.setattr(vault, "_save_plan", refuse)
    with pytest.raises(PermissionError):
        vault.apply_plan(plan["id"], root, plans)
    assert os.path.exists(os.path.join(root, "Inbox", "Wykład 3.md")) and not os.path.exists(os.path.join(root, "Nowy.md"))


def test_sync_conflicts_are_listed_and_pushed_once(tmp_path, monkeypatch):
    root = tmp_path / "sync"
    (root / "obsidian" / "Uczelnia").mkdir(parents=True)
    (root / "obsidian" / ".obsidian").mkdir()
    (root / ".stversions").mkdir()
    (root / "obsidian" / "Uczelnia" / "Wykład.md").write_text("abc")
    (root / "obsidian" / "Uczelnia" / "Wykład.sync-conflict-20261202-225549-HLNBEPT.md").write_text("abcd")
    (root / "obsidian" / ".obsidian" / "workspace.sync-conflict-20261018-172316-TK4VXWN.json").write_text("{}")
    (root / ".stversions" / "x.sync-conflict-20261018-172316-TK4VXWN.md").write_text("old")
    found = vault.conflicts(str(root))
    assert [c["path"] for c in found] == ["obsidian/Uczelnia/Wykład.sync-conflict-20261202-225549-HLNBEPT.md",
                                          "obsidian/.obsidian/workspace.sync-conflict-20261018-172316-TK4VXWN.json"]
    note = found[0]
    assert note["original"] == "obsidian/Uczelnia/Wykład.md" and note["original_exists"] and note["original_size"] == 3
    assert note["when"] == "2026-12-02 22:55" and note["device"] == "HLNBEPT" and not note["config"] and found[1]["config"]

    sent = []
    import src.web_push as wp
    monkeypatch.setattr(wp, "send", lambda *a, **k: sent.append(a) or 1)
    state = str(tmp_path / "seen.json")
    assert vault.notify_new_conflicts(str(root), state) == [] and sent == []          # first scan only records
    (root / "obsidian" / "Uczelnia" / "Wykład.sync-conflict-20261217-080000-4KLGXCN.md").write_text("x")
    assert len(vault.notify_new_conflicts(str(root), state)) == 1 and len(sent) == 1
    assert vault.notify_new_conflicts(str(root), state) == [] and len(sent) == 1      # once per copy
