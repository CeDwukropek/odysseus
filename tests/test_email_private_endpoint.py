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
    assert te.resolve_email_candidates("admin") == [("http://pc/v1/chat/completions", "gemma", {"X-PC-Client": "email"})]


def test_set_but_unavailable_never_falls_back(monkeypatch):
    _settings(monkeypatch, "gone")
    monkeypatch.setattr(te, "resolve_endpoint", lambda *a, **k: (None, None, None))
    with pytest.raises(RuntimeError):
        te.resolve_email_candidates("admin")


def _wake_env(monkeypatch, url="http://pc-power:7101/v1/chat/completions"):
    monkeypatch.setenv("PC_POWER_URL", "http://pc-power:7100")
    monkeypatch.setenv("PC_POWER_TOKEN", "t")
    monkeypatch.setattr(te, "resolve_email_candidates", lambda owner=None: [(url, "m", {})])
    monkeypatch.setattr(te.asyncio, "sleep", lambda s: _noop())


async def _noop():
    return None


def _fake_pc(monkeypatch, statuses):
    import httpx
    calls = []

    def handler(req):
        calls.append((req.method, req.url.path))
        if req.url.path == "/status":
            return httpx.Response(200, json=statuses.pop(0) if len(statuses) > 1 else statuses[0])
        return httpx.Response(202, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(te.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    return calls


def test_wake_powers_on_cold_pc_and_waits(monkeypatch):
    import asyncio
    _wake_env(monkeypatch)
    calls = _fake_pc(monkeypatch, [{"pc_up": False}, {"pc_up": True}, {"pc_up": True, "lm_studio_up": True}])
    asyncio.run(te.wake_email_model("admin"))
    assert calls == [("GET", "/status"), ("POST", "/on"), ("GET", "/status"), ("GET", "/status")]


def test_release_posts_once(monkeypatch):
    import asyncio
    _wake_env(monkeypatch)
    calls = _fake_pc(monkeypatch, [{}])
    asyncio.run(te.release_email_model("admin"))
    assert calls == [("POST", "/release")]


def test_wake_gives_up(monkeypatch):
    import asyncio
    _wake_env(monkeypatch)
    _fake_pc(monkeypatch, [{"pc_up": True}])
    with pytest.raises(RuntimeError):
        asyncio.run(te.wake_email_model("admin", wait_s=15))


def test_wake_skipped_for_other_endpoints(monkeypatch):
    import asyncio
    _wake_env(monkeypatch, url="https://api.example.com/v1/chat/completions")
    calls = _fake_pc(monkeypatch, [{"pc_up": False}])
    asyncio.run(te.wake_email_model("admin"))
    assert calls == []


def test_email_calls_get_a_cpu_sized_timeout(monkeypatch):
    import asyncio
    seen = []

    async def fake_call(candidates, messages, **kw):
        seen.append(kw["timeout"])
        return "ok"

    monkeypatch.setattr(te, "resolve_email_candidates", lambda owner=None: [("u", "m", {})])
    monkeypatch.setattr(te, "resolve_task_candidates", lambda **k: [("u", "m", {})])
    monkeypatch.setattr(te, "wait_for_interactive_quiet", lambda *a: _noop())
    monkeypatch.setattr(te, "llm_call_async_with_fallback", fake_call)
    asyncio.run(te.task_llm_call_async([], email=True, timeout=60))
    asyncio.run(te.task_llm_call_async([], timeout=60))
    assert seen == [te.EMAIL_MIN_TIMEOUT_S, 60]
