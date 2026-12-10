import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src.tool_index import ToolIndex

server = pytest.importorskip("mcp_servers.preview_links_server")


@pytest.fixture
def host_api(monkeypatch):
    """Stand-in for ops/preview-link-api.py: records requests, answers like it does."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def _reply(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            seen.append(("GET", self.headers["Authorization"], None))
            self._reply(200, {"links": [
                {"url": "https://host:443", "port": 443, "target": "http://127.0.0.1:3001", "name": "nasz-atlas",
                 "status": "outside pool"},
                {"url": "https://host:8450", "port": 8450, "target": "http://127.0.0.1:3101", "name": None,
                 "status": "editable"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.headers["Authorization"], body))
            if body.get("port") == 8443:
                return self._reply(422, {"error": "port 8443 is protected"})
            self._reply(200, {"result": "https://host:8455"})

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("PREVIEW_LINK_URL", f"http://127.0.0.1:{httpd.server_port}")
    monkeypatch.setenv("PREVIEW_LINK_TOKEN", "t" * 32)
    yield seen
    httpd.shutdown()


def test_tools_relay_to_host_api_with_token(host_api):
    listed = server.run("preview_links_list", {})
    assert listed["links"][1]["target"].endswith("3101")
    assert listed["for_user"] == ("- [nasz-atlas](https://host:443) → http://127.0.0.1:3001 (poza pulą)\n"
                                  "- [bez nazwy](https://host:8450) → http://127.0.0.1:3101")
    assert server.run("preview_link_add", {"port": 8455, "target": 3000, "name": "frrr"}) == {"result": "https://host:8455"}
    server.run("preview_link_label", {"port": 8455, "name": "frrr-auto-contract"})
    server.run("preview_link_remove", {"port": 8455})
    assert [r[2] for r in host_api] == [None, {"action": "add", "port": 8455, "target": 3000, "name": "frrr"},
                                        {"action": "label", "port": 8455, "name": "frrr-auto-contract"},
                                        {"action": "rm", "port": 8455}]
    assert all(r[1] == "Bearer " + "t" * 32 for r in host_api)


def test_host_refusal_reaches_the_agent(host_api):
    assert server.run("preview_link_add", {"port": 8443, "target": 3000, "name": "x"}) == {"error": "port 8443 is protected"}


def test_missing_config_is_reported_not_raised(monkeypatch):
    monkeypatch.delenv("PREVIEW_LINK_TOKEN", raising=False)
    assert "nie są skonfigurowane" in server.run("preview_links_list", {})["error"]


def test_polish_preview_words_pull_in_link_tools():
    ti = ToolIndex.__new__(ToolIndex)
    ti._mcp_names = {"mcp__ab12__preview_link_add", "mcp__ab12__preview_links_list", "mcp__7ba2e08f__vault_tree"}
    ti.retrieve = lambda query, k=8: []
    tools = ti.get_tools_for_query("zrób mi link do podglądu aplikacji na porcie 3000")
    assert {"mcp__ab12__preview_link_add", "mcp__ab12__preview_links_list"} <= tools
    assert not any("preview" in t for t in ti.get_tools_for_query("jaki autobus do Krakowa"))


def test_link_tools_are_hinted_while_the_slow_mcp_embedding_is_still_running():
    """Cold start: the embedding upsert outlasts the agent's 1.5 s budget. The names must be known before it."""
    import threading

    release = threading.Event()

    class SlowLane:
        name = "slow"

        class collection:
            get = staticmethod(lambda **kw: {"ids": []})
            delete = staticmethod(lambda **kw: None)
            upsert = staticmethod(lambda **kw: release.wait(5))

        encode = staticmethod(lambda docs: [[0.0]] * len(docs))

    class Mgr:
        _generation = 1
        get_tool_descriptions_for_prompt = staticmethod(lambda disabled: (
            "**Preview Links:**\n- mcp__ab12__preview_links_list: list\n- mcp__ab12__preview_link_add: add\n"))

    ti = ToolIndex.__new__(ToolIndex)
    ti._lanes, ti._mcp_generation, ti._mcp_names = [SlowLane()], 0, set()
    ti.retrieve = lambda query, k=8: []
    worker = threading.Thread(target=ti.index_mcp_tools, args=(Mgr(),))
    worker.start()
    try:
        for _ in range(100):
            if ti._mcp_names:
                break
            threading.Event().wait(0.01)
        assert "mcp__ab12__preview_link_add" in ti.get_tools_for_query("pokaż linki podglądu")
    finally:
        release.set()
        worker.join()


def test_first_chat_after_restart_still_gets_link_tools_when_the_index_is_slow(monkeypatch, caplog):
    """Tool index build outlasting its budget used to leave only the always-available tools."""
    import asyncio
    import json
    import logging
    import time

    import src.agent_loop as al
    import src.tool_index as ti

    class Mgr:
        _generation = 1
        get_all_tools = staticmethod(lambda disabled=None: [
            {"qualified_name": "mcp__ab12__preview_links_list", "is_disabled": False},
            {"qualified_name": "mcp__ab12__preview_link_add", "is_disabled": True}])
        plan_mode_blocked_mcp = staticmethod(lambda: ({}, set()))
        get_all_openai_schemas = staticmethod(lambda disabled_map=None: [])
        get_tool_descriptions_for_prompt = staticmethod(lambda disabled_map=None: "")

    monkeypatch.setattr(al, "get_setting", lambda key, default=None: default, raising=False)
    monkeypatch.setattr(al, "get_mcp_manager", lambda: Mgr(), raising=False)
    monkeypatch.setattr(al, "estimate_tokens", lambda *a, **k: 10, raising=False)
    monkeypatch.setattr(al, "blocked_tools_for_owner", lambda owner: set(), raising=False)
    monkeypatch.setattr(al, "_load_mcp_disabled_map", lambda: {}, raising=False)
    monkeypatch.setattr(al, "_TOOL_SELECTION_TIMEOUT_SECONDS", 0.05, raising=False)
    monkeypatch.setattr(ti, "get_tool_index", lambda: time.sleep(0.3), raising=False)

    async def _fake_stream(_candidates, messages, **kwargs):
        yield "data: " + json.dumps({"delta": "ok"}) + "\n\n"
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(al, "stream_llm_with_fallback", _fake_stream, raising=False)

    async def _run():
        gen = al.stream_agent_loop("https://api.openai.com/v1", "gpt-test",
                                   [{"role": "user", "content": "cześć"}, {"role": "assistant", "content": "Cześć!"},
                                    {"role": "user", "content": "mamy postawiony preview dla projektu frrr?"}],
                                   max_rounds=1, relevant_tools=None, owner="admin")
        return [c async for c in gen]

    with caplog.at_level(logging.INFO, logger="src.agent_loop"):
        asyncio.run(_run())
    fallback = [r.getMessage() for r in caplog.records if "Keyword fallback selected" in r.getMessage()]
    assert fallback and "mcp__ab12__preview_links_list" in fallback[0]
    assert "mcp__ab12__preview_link_add" not in fallback[0]  # disabled in the MCP settings
