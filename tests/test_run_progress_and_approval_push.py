"""Long runs must show what they are doing, survive a slow cold start, and a run paused for the user
must say so in the push."""
import asyncio
import json
import subprocess
from pathlib import Path

from routes.chat_routes import answer_push_text
from src import agent_runs

CHAT_JS = (Path(__file__).resolve().parent.parent / "static/js/chat.js").read_text(encoding="utf-8")


def _ev(obj):
    return f"data: {json.dumps(obj)}\n\n"


def test_phase_follows_the_events_and_approval_is_remembered():
    run = agent_runs._Run()
    assert run.phase == "waiting"
    agent_runs._publish(run, _ev({"delta": "hmm", "thinking": True}))
    assert run.phase == "thinking"
    agent_runs._publish(run, _ev({"type": "tool_start", "tool": "bash"}))
    assert (run.phase, run.tool) == ("tool", "bash")
    agent_runs._publish(run, _ev({"type": "tool_output", "tool": "bash",
                                  "ask_user": {"kind": "tool_approval", "question": "Allow this task to continue?"}}))
    assert run.phase == "waiting" and run.awaiting == {"kind": "tool_approval", "tool": "bash"}
    agent_runs._publish(run, _ev({"delta": "Odpowiedź"}))
    assert run.phase == "writing"
    st = agent_runs.run_status(run)
    assert st["type"] == "run_status" and st["phase"] == "writing" and st["elapsed"] >= 0


def test_quiet_run_sends_status_heartbeats_with_phase(monkeypatch):
    monkeypatch.setattr(agent_runs, "_HEARTBEAT_S", 0.05)

    async def slow():
        await asyncio.sleep(0.2)  # a cold start: nothing from the model yet
        yield _ev({"delta": "x"})

    async def scenario():
        run = agent_runs.start("hb-session", slow())
        out = [ev async for ev in agent_runs.subscribe("hb-session", run)]
        await run.task
        return out

    out = asyncio.run(asyncio.wait_for(scenario(), 5))
    statuses = [json.loads(e[6:]) for e in out if '"run_status"' in e]
    assert statuses and statuses[0]["phase"] == "waiting"
    assert all('"run_status"' not in e for e in agent_runs._RUNS["hb-session"].buffer)  # never replayed stale


def test_push_text_says_what_the_run_needs():
    assert answer_push_text({"kind": "tool_approval", "tool": "bash"}, "Skrypt PDF") == \
        ("Odysseus czeka na Twoją zgodę", "Narzędzie: bash · Skrypt PDF")
    assert answer_push_text({"kind": "question", "question": "Który plik?"}, "X") == ("Odysseus ma pytanie", "Który plik?")
    assert answer_push_text(None, "X") == ("Odpowiedź gotowa", "X")


def test_client_treats_run_status_as_proof_of_life():
    """A cold start longer than the client timeout used to abort and stop the server run."""
    block = CHAT_JS.split("if (json.type === 'run_status') {", 1)[1].split("continue;", 1)[0]
    assert "clearResponseTimeout();" in block and "_mainRunTicker.update(json)" in block


def test_status_text_ticks_and_explains_a_cold_start():
    start = CHAT_JS.index("  function _formatElapsed(sec)")
    end = CHAT_JS.index("  function _whenForeground()")
    script = CHAT_JS[start:end] + """
    const sp = { element: {}, msgs: [], updateMessage(m) { this.msgs.push(m); } };
    const t = _runStatusTicker(() => sp);
    t.update({phase: 'waiting', elapsed: 50});
    t.stop();
    console.log(JSON.stringify({
      waiting: sp.msgs[0],
      early: _runStatusText({phase: 'waiting'}, 5),
      tool: _runStatusText({phase: 'tool', tool: 'bash'}, 75),
      thinking: _runStatusText({phase: 'thinking'}, 3),
    }));
    """
    proc = subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["waiting"] == "Waiting for the model (a cold start of the PC can take ~5 min) · 0:50"
    assert out["early"] == "Waiting for the model · 0:05"
    assert out["tool"] == "Running bash · 1:15" and out["thinking"] == "Model is thinking · 0:03"


def test_writing_a_long_tool_call_is_its_own_phase_and_shown_on_reattach():
    """90 s of vault_write arguments used to look like an endless "Thinking"."""
    async def scenario():
        async def agen():
            yield _ev({"delta": "Tworzę notatkę:"})
            yield _ev({"type": "tool_preparing", "tool": "mcp__ab12__vault_write"})
            await asyncio.sleep(0.2)
        run = agent_runs.start("prep-session", agen())
        await asyncio.sleep(0.05)
        run.started_at -= 60
        out = [json.loads(ev[6:]) async for ev in agent_runs.subscribe("prep-session", run)]
        await run.task
        return out

    status = asyncio.run(asyncio.wait_for(scenario(), 5))[2]
    assert status == {"type": "run_status", "phase": "preparing", "tool": "mcp__ab12__vault_write", "elapsed": 0}


def test_tool_preparing_passes_the_fallback_wrapper_before_the_call_is_complete(monkeypatch):
    from src import llm_core
    seen = []

    async def fake_stream(*a, **k):
        yield llm_core._tool_preparing_event("vault_write")
        seen.append("advanced")
        yield _ev({"type": "tool_calls", "calls": [{"id": "1", "name": "vault_write", "arguments": "{}"}]})

    monkeypatch.setattr(llm_core, "stream_llm", fake_stream)

    async def first():
        stream = llm_core.stream_llm_with_fallback([("u", "m", {})], [{"role": "user", "content": "x"}])
        event = await anext(stream)
        assert not seen
        await stream.aclose()
        return json.loads(event[6:])

    assert asyncio.run(first()) == {"type": "tool_preparing", "tool": "vault_write"}


def test_history_flags_only_approvals_the_server_no_longer_holds(monkeypatch):
    from routes.history import history_routes as hr
    monkeypatch.setattr(hr.tool_approval_store, "peek", lambda i: object() if i == "live" else None)
    asks = [{"kind": "tool_approval", "approval_id": "live"}, {"kind": "tool_approval", "approval_id": "gone"},
            {"kind": "tool_approval", "approval_id": "done", "resolved": "approve"}, {"question": "?"}]
    original = {"tool_events": [{"ask_user": a} for a in asks]}
    out = hr._mark_dead_approvals([{"role": "assistant", "metadata": original}, {"role": "user"}])
    assert [bool(e["ask_user"].get("expired")) for e in out[0]["metadata"]["tool_events"]] == [False, True, False, False]
    assert "expired" not in asks[1]  # the live session's metadata is untouched
