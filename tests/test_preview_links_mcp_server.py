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
            self._reply(200, {"links": ["https://host:8450 -> http://127.0.0.1:3101"]})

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
    assert server.run("preview_links_list", {})["links"][0].endswith("3101")
    assert server.run("preview_link_add", {"port": 8455, "target": 3000}) == {"result": "https://host:8455"}
    server.run("preview_link_remove", {"port": 8455})
    assert [r[2] for r in host_api] == [None, {"action": "add", "port": 8455, "target": 3000}, {"action": "rm", "port": 8455}]
    assert all(r[1] == "Bearer " + "t" * 32 for r in host_api)


def test_host_refusal_reaches_the_agent(host_api):
    assert server.run("preview_link_add", {"port": 8443, "target": 3000}) == {"error": "port 8443 is protected"}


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
