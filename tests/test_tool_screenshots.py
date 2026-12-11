import base64
import json
import os
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import tool_screenshots as ts

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 64).decode()
_REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def shots_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "DIR", str(tmp_path / "screenshots"))
    return tmp_path / "screenshots"


def test_save_stores_a_file_and_returns_its_url(shots_dir):
    url = ts.save({"data": PNG, "mimeType": "image/png"})
    name = url.removeprefix(ts.URL_PREFIX)
    assert url.startswith("/api/screenshots/") and ts.NAME_RE.fullmatch(name)
    assert (shots_dir / name).read_bytes().startswith(b"\x89PNG")
    assert ts.path_for(name) == str(shots_dir / name)


def test_bad_input_is_not_stored_and_falls_back_to_inline_for_live_view():
    for bad in ({"data": PNG, "mimeType": "image/svg+xml"}, {"data": "%%%", "mimeType": "image/png"},
                {"data": "", "mimeType": "image/png"}):
        assert ts.save(bad) is None
    assert ts.display_src({"data": "%%%", "mimeType": "image/png"}).startswith("data:image/png;base64,")


def test_path_for_refuses_anything_but_a_stored_name():
    for name in ("../app.db", "..%2Fapp.db", "x.png", "a" * 32 + ".svg", ""):
        assert ts.path_for(name) is None


def test_old_screenshots_are_pruned(shots_dir):
    old = ts.save({"data": PNG, "mimeType": "image/png"}).removeprefix(ts.URL_PREFIX)
    os.utime(shots_dir / old, (0, 0))
    ts.save({"data": PNG, "mimeType": "image/png"})
    assert not (shots_dir / old).exists()


def test_route_serves_stored_screenshots_to_admin_only(monkeypatch):
    from routes import screenshot_routes

    app = FastAPI()
    app.include_router(screenshot_routes.setup_screenshot_routes())
    client = TestClient(app)
    name = ts.save({"data": PNG, "mimeType": "image/png"}).removeprefix(ts.URL_PREFIX)

    monkeypatch.setattr(screenshot_routes, "require_admin", lambda request: None)
    ok = client.get(f"/api/screenshots/{name}")
    assert ok.status_code == 200 and ok.content.startswith(b"\x89PNG")
    assert client.get("/api/screenshots/" + "0" * 32 + ".png").status_code == 404

    def deny(request):
        from fastapi import HTTPException
        raise HTTPException(403)

    monkeypatch.setattr(screenshot_routes, "require_admin", deny)
    assert client.get(f"/api/screenshots/{name}").status_code == 403


def test_frontend_accepts_only_our_screenshot_urls_and_shows_them_unfolded():
    src = (_REPO / "static/js/chatRenderer.js").read_text(encoding="utf-8")
    start = src.index("export function safeToolScreenshotSrc")
    end = src.index("export function safeDisplayImageSrc")
    module = src[start:end].replace("export function", "function")
    script = """
    class El { constructor(t) { this.tag = t; this.style = {}; this.children = []; }
      appendChild(c) { this.children.push(c); } }
    globalThis.document = { createElement: t => new El(t) };
    """ + module + """
    const good = '/api/screenshots/' + 'a'.repeat(32) + '.png';
    const out = {
      good: safeToolScreenshotSrc(good),
      traversal: safeToolScreenshotSrc('/api/screenshots/../app.db'),
      other: safeToolScreenshotSrc('/api/settings'),
      js: safeToolScreenshotSrc('javascript:alert(1)'),
      stored: (() => { const a = toolScreenshotElement(good); return [a.tag, a.href, a.children[0].tag, a.children[0].src]; })(),
      inline: toolScreenshotElement('data:image/png;base64,AAAA').tag,
    };
    console.log(JSON.stringify(out));
    """
    proc = subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    good = "/api/screenshots/" + "a" * 32 + ".png"
    assert out["good"] == good and out["traversal"] == out["other"] == out["js"] == ""
    assert out["stored"] == ["a", good, "img", good]  # clickable, opens full size
    assert out["inline"] == "img"


def test_agent_loop_sends_and_persists_the_screenshot_url_not_base64(monkeypatch):
    import asyncio

    import src.agent_loop as al

    monkeypatch.setattr(al, "get_setting", lambda key, default=None: default, raising=False)
    monkeypatch.setattr(al, "get_mcp_manager", lambda: None, raising=False)
    monkeypatch.setattr(al, "estimate_tokens", lambda *a, **k: 10, raising=False)
    monkeypatch.setattr(al, "blocked_tools_for_owner", lambda owner: set(), raising=False)

    async def _exec(block, *a, **k):
        return ("bash", {"stdout": "### Result\n[Screenshot captured (image/png)]", "stderr": "", "exit_code": 0,
                         "images": [{"data": PNG, "mimeType": "image/png"}]})

    calls = {"n": 0}

    async def _stream(_candidates, messages, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            yield f'data: {json.dumps({"type": "tool_calls", "calls": [{"name": "bash", "arguments": json.dumps({"command": "x"})}]})}\n\n'
        else:
            yield f'data: {json.dumps({"delta": "Oto zrzut."})}\n\n'
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(al, "execute_tool_block", _exec, raising=False)
    monkeypatch.setattr(al, "stream_llm_with_fallback", _stream, raising=False)

    async def _run():
        return [c async for c in al.stream_agent_loop("https://api.openai.com/v1", "gpt-4o",
                                                       [{"role": "user", "content": "zrób zrzut"}],
                                                       max_rounds=2, relevant_tools={"bash"})]

    raw = "".join(asyncio.run(_run()))
    events = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {")]
    live = [e["screenshot"] for e in events if e.get("type") == "tool_output" and e.get("screenshot")]
    assert live and live[0].startswith("/api/screenshots/")
    saved = [ev for e in events if e.get("type") == "metrics" for ev in (e["data"].get("tool_events") or [])]
    assert saved and saved[0]["screenshot"] == live[0]  # what history stores and re-renders after a reload
    assert "base64" not in json.dumps(saved)
