"""Coming back to the app must reattach to the run still going on the server, not fail while the
phone is in the background (which showed "Connection lost" and invited a run-cancelling Continue)."""
import json
import subprocess
from pathlib import Path

CHAT_JS = (Path(__file__).resolve().parent.parent / "static/js/chat.js").read_text(encoding="utf-8")


def _helpers():
    start = CHAT_JS.index("  function _whenForeground()")
    end = CHAT_JS.index("  function _removeStallBanner()")
    return CHAT_JS[start:end]


def _run(scenario):
    script = """
    const listeners = {visibilitychange: [], online: []};
    globalThis.document = { visibilityState: 'hidden',
      addEventListener: (t, f) => listeners[t].push(f), removeEventListener: (t, f) => { listeners[t] = listeners[t].filter(x => x !== f); } };
    globalThis.window = { addEventListener: (t, f) => listeners[t].push(f), removeEventListener: (t, f) => { listeners[t] = listeners[t].filter(x => x !== f); } };
    globalThis.navigator = { onLine: true };
    const realSetTimeout = setTimeout;
    globalThis.setTimeout = (f) => realSetTimeout(f, 0);
    const API_BASE = '';
    const log = [];
    let resumeResults = [], statusCodes = [];
    async function resumeStream(sid, holder) { log.push('resume'); return resumeResults.shift() ?? false; }
    globalThis.fetch = async (url) => { log.push('status'); return { status: statusCodes.shift() ?? 200 }; };
    const sessionModule = { getCurrentSessionId: () => 's1', selectSession: async () => { log.push('reload'); } };
    """ + _helpers() + scenario
    proc = subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_waits_while_hidden_then_reattaches():
    out = _run("""
    resumeResults = [true];
    const p = _resumeWhenBack('s1', null);
    await new Promise(r => realSetTimeout(r, 20));
    const beforeVisible = [...log];
    document.visibilityState = 'visible';
    listeners.visibilitychange.forEach(f => f());
    const ok = await p;
    console.log(JSON.stringify({beforeVisible, log, ok}));
    """)
    assert out["beforeVisible"] == []          # nothing fired while the page was hidden
    assert out["log"] == ["resume"] and out["ok"] is True


def test_finished_run_is_shown_from_saved_history():
    out = _run("""
    document.visibilityState = 'visible';
    resumeResults = [false]; statusCodes = [404];
    const ok = await _resumeWhenBack('s1', null);
    console.log(JSON.stringify({log, ok}));
    """)
    assert out["log"] == ["resume", "status", "reload"] and out["ok"] is True


def test_gives_up_after_three_tries_so_the_error_can_show():
    out = _run("""
    document.visibilityState = 'visible';
    const ok = await _resumeWhenBack('s1', null);   // resume keeps failing, run still reported active
    console.log(JSON.stringify({log, ok}));
    """)
    assert out["log"].count("resume") == 3 and "reload" not in out["log"] and out["ok"] is False
