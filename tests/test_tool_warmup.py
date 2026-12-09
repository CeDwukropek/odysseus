import threading

import src.tool_index as ti


def test_warm_up_builds_the_index_and_embeds_mcp_tools(monkeypatch):
    calls = []

    class Idx:
        def index_mcp_tools(self, mgr, disabled):
            calls.append((mgr, disabled))

    monkeypatch.setattr(ti, "get_tool_index", lambda: Idx())
    ti.warm_up("mgr", {"s": {"t"}})
    assert calls == [("mgr", {"s": {"t"}})]


def test_overlapping_warm_ups_collapse_into_one(monkeypatch):
    started, release, builds = threading.Event(), threading.Event(), []

    def slow_index():
        builds.append(1)
        started.set()
        release.wait(5)
        return None

    monkeypatch.setattr(ti, "get_tool_index", slow_index)
    first = threading.Thread(target=ti.warm_up)
    first.start()
    assert started.wait(5)
    ti.warm_up()  # second tab while the first build runs: returns at once
    release.set()
    first.join()
    assert builds == [1]
