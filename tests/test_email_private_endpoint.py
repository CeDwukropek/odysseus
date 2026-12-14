import pytest

import src.task_endpoint as te


def _settings(monkeypatch, value):
    import src.settings as st
    monkeypatch.setattr(st, "load_settings", lambda: {"email_endpoint_id": value})
    monkeypatch.setattr(st, "get_user_setting", lambda key, owner, default: default)


def test_unset_email_endpoint_uses_task_chain(monkeypatch):
    _settings(monkeypatch, "")
    assert te.resolve_email_candidates("admin") == []


def test_set_email_endpoint_is_the_only_candidate(monkeypatch):
    _settings(monkeypatch, "local")
    monkeypatch.setattr(te, "resolve_endpoint", lambda *a, **k: ("http://pc/v1/chat/completions", "gemma", None))
    assert te.resolve_email_candidates("admin") == [("http://pc/v1/chat/completions", "gemma", {})]


def test_set_but_unavailable_never_falls_back(monkeypatch):
    _settings(monkeypatch, "gone")
    monkeypatch.setattr(te, "resolve_endpoint", lambda *a, **k: (None, None, None))
    with pytest.raises(RuntimeError):
        te.resolve_email_candidates("admin")
