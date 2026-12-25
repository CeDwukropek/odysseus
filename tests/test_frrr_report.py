from src.frrr_report import critical_items, is_report, judge

SUBJECT = "[frrr.pl] Raport 16:00 – !!! KRYTYCZNE: 1"


def body(*rows, count=None):
    head = f"!!! KRYTYCZNE ({len(rows) if count is None else count}) – sprawdź natychmiast:\n"
    return head + "\n".join(rows) + "\n\nZMIANY w plikach strony (3):\n  NOWY  a.sql  (1 B, mod. 2026-11-26 19:17)\n"


A = "  ZMIENIONY a/brs.jpa  (11 B, mod. 2026-12-04 18:31)  <-- kod PHP"
B = "  NOWY      images/x y.zip  (22 B, mod. 2026-12-23 08:25)  <-- kod PHP"


def test_only_a_new_or_changed_finding_is_urgent(tmp_path):
    st = tmp_path / "s.json"
    score = lambda uid, *rows: judge(SUBJECT, body(*rows), uid, st, "acc")["score"]
    assert score(1, A) == 3
    assert score(2, A) == 1
    assert score(3, A, B) == 3
    assert score(4, A.replace("11 B", "12 B")) == 3
    assert score(5, A, B) == 1
    assert score(1, A) == 3  # re-reading the first report keeps its verdict


def test_unreadable_list_stays_urgent(tmp_path):
    st = tmp_path / "s.json"
    assert judge(SUBJECT, body(A, count=2), 1, st, "acc")["score"] == 3
    assert judge(SUBJECT, "", 2, st, "acc")["score"] == 3
    assert critical_items(body(A, B))[1] is True
    assert is_report("monitor <monitor@frrr.pl>", SUBJECT)
    assert not is_report("someone@example.com", SUBJECT)
