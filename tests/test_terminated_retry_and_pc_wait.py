"""LM Studio "terminated" mid-stream is retried once before any answer; pc-power cold start is detected."""
import asyncio
import json

import httpx

import src.llm_core as core
import src.task_endpoint as te


def run(gen):
    async def collect():
        return [c async for c in gen]
    return asyncio.run(collect())


TERMINATED = 'event: error\ndata: {"error": "terminated", "status": 400}\n\n'
THINK = 'data: {"delta": "hmm", "thinking": true}\n\n'
ANSWER = 'data: {"delta": "Odpowiedź"}\n\n'


def fake_stream(script):
    calls = []

    async def stream_llm(url, model, messages, **kw):
        calls.append(model)
        for chunk in script[len(calls) - 1]:
            yield chunk
    return stream_llm, calls


import pytest


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(core, "TERMINATED_RETRY_DELAY", 0)


def test_engine_failure_counts_as_terminated():
    assert core._is_terminated_error('event: error\ndata: {"error": "Engine protocol predict request failed: fetch failed", "status": 400}\n\n')
    assert not core._is_terminated_error('event: error\ndata: {"error": "context length exceeded"}\n\n')


def test_terminated_after_only_thinking_reruns_the_same_model_once(monkeypatch):
    stream, calls = fake_stream([[THINK, TERMINATED], [THINK, ANSWER, "data: [DONE]\n\n"]])
    monkeypatch.setattr(core, "stream_llm", stream)
    out = run(core.stream_llm_with_fallback([("http://pc-power:7101/v1", "gemma", {})], []))
    assert calls == ["gemma", "gemma"]
    assert any("ponawiam" in c for c in out) and ANSWER in out and not any(c.startswith("event: error") for c in out)


def test_terminated_twice_or_after_an_answer_is_reported(monkeypatch):
    stream, calls = fake_stream([[TERMINATED], [TERMINATED]])
    monkeypatch.setattr(core, "stream_llm", stream)
    out = run(core.stream_llm_with_fallback([("u", "gemma", {})], []))
    assert calls == ["gemma", "gemma"] and out[-1] == TERMINATED

    stream, calls = fake_stream([[ANSWER, TERMINATED]])
    monkeypatch.setattr(core, "stream_llm", stream)
    out = run(core.stream_llm_with_fallback([("u", "gemma", {})], []))
    assert calls == ["gemma"] and out == [ANSWER, TERMINATED]


def test_other_errors_are_not_retried(monkeypatch):
    other = 'event: error\ndata: {"error": "context length exceeded", "status": 400}\n\n'
    stream, calls = fake_stream([[other]])
    monkeypatch.setattr(core, "stream_llm", stream)
    assert run(core.stream_llm_with_fallback([("u", "gemma", {})], [])) == [other] and calls == ["gemma"]


def test_pc_model_down_only_for_the_pc_power_host(monkeypatch):
    monkeypatch.setenv("PC_POWER_URL", "http://pc-power:7100")
    monkeypatch.setenv("PC_POWER_TOKEN", "t")
    status = {"lm_studio_up": False}

    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None):
            assert url == "http://pc-power:7100/status" and headers == {"Authorization": "Bearer t"}
            return httpx.Response(200, content=json.dumps(status))

    monkeypatch.setattr(te.httpx, "AsyncClient", Client)
    assert asyncio.run(te.pc_model_down("http://pc-power:7101/v1/chat/completions")) is True
    status["lm_studio_up"] = True
    assert asyncio.run(te.pc_model_down("http://pc-power:7101/v1/chat/completions")) is False
    assert asyncio.run(te.pc_model_down("https://api.openai.com/v1")) is False
    monkeypatch.delenv("PC_POWER_TOKEN")
    assert asyncio.run(te.pc_model_down("http://pc-power:7101/v1")) is False
