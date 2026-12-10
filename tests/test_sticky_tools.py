import asyncio
import json
import logging

import src.agent_loop as al

VAULT = [f"mcp__7ba2e08f__vault_{n}" for n in ("tree", "read", "search", "write", "propose_moves")]
BROWSER = [f"mcp__builtin_browser__browser_{i}" for i in range(40)]


class Mgr:
    _generation = 1

    @staticmethod
    def get_all_tools(disabled=None):
        return ([{"server_id": "7ba2e08f", "qualified_name": n, "is_disabled": n.endswith("propose_moves")} for n in VAULT]
                + [{"server_id": "builtin_browser", "qualified_name": n, "is_disabled": False} for n in BROWSER])

    plan_mode_blocked_mcp = staticmethod(lambda: ({}, set()))
    get_all_openai_schemas = staticmethod(lambda disabled_map=None: [])
    get_tool_descriptions_for_prompt = staticmethod(lambda disabled_map=None: "")


def turn(*tools):
    return {"role": "assistant", "content": "ok", "metadata": {"tool_events": [{"tool": t} for t in tools]}}


def test_recent_tools_bring_small_server_siblings_but_not_the_whole_browser():
    msgs = [{"role": "user", "content": "co jest w Uczelnia?"}, turn("mcp__7ba2e08f__vault_search", BROWSER[3]),
            {"role": "user", "content": "dopisz do karty"}]
    got = al._recently_used_tools(msgs, Mgr())
    assert set(VAULT[:4]) <= got                      # vault_read/vault_write come along
    assert "mcp__7ba2e08f__vault_propose_moves" not in got  # disabled in MCP settings
    assert got & set(BROWSER) == {BROWSER[3]}        # only the browser tool actually used


def test_only_the_last_three_assistant_turns_count():
    old = [turn("manage_calendar")] + [turn() for _ in range(3)]
    assert al._recently_used_tools(old) == set()
    assert al._recently_used_tools(old[:2]) == {"manage_calendar"}


def _run_selection(monkeypatch, caplog, msgs, retrieved):
    import src.tool_index as ti

    class Idx:
        index_mcp_tools = staticmethod(lambda *a, **k: None)
        get_tools_for_query = staticmethod(lambda q, k=8: set(retrieved))

    monkeypatch.setattr(al, "get_setting", lambda key, default=None: default, raising=False)
    monkeypatch.setattr(al, "get_mcp_manager", lambda: Mgr(), raising=False)
    monkeypatch.setattr(al, "estimate_tokens", lambda *a, **k: 10, raising=False)
    monkeypatch.setattr(al, "blocked_tools_for_owner", lambda owner: set(), raising=False)
    monkeypatch.setattr(al, "_load_mcp_disabled_map", lambda: {}, raising=False)
    monkeypatch.setattr(ti, "get_tool_index", lambda: Idx(), raising=False)

    async def _fake_stream(_candidates, messages, **kwargs):
        yield "data: " + json.dumps({"delta": "ok"}) + "\n\n"
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(al, "stream_llm_with_fallback", _fake_stream, raising=False)

    async def _run():
        return [c async for c in al.stream_agent_loop("https://api.openai.com/v1", "gpt-test", msgs,
                                                       max_rounds=1, relevant_tools=None, owner="admin")]

    with caplog.at_level(logging.INFO, logger="src.agent_loop"):
        asyncio.run(_run())
    return " ".join(r.getMessage() for r in caplog.records if "[tool-rag]" in r.getMessage())


def test_first_message_gets_the_whole_vault_when_retrieval_picks_part_of_it(monkeypatch, caplog):
    """'Pokaż kartę przedmiotu EPE' got vault_tree + vault_search only; the read went into vault_tree 12 times."""
    msgs = [{"role": "user", "content": "cześć"}, {"role": "assistant", "content": "Cześć!"},
            {"role": "user", "content": "Pokaż karte przedmiotu EPE"}]
    log = _run_selection(monkeypatch, caplog, msgs, {"mcp__7ba2e08f__vault_tree", "mcp__7ba2e08f__vault_search",
                                                     BROWSER[0]})
    assert "Completed small MCP servers" in log and "mcp__7ba2e08f__vault_read" in log
    assert BROWSER[1] not in log  # the 40-tool browser is not pulled in whole


def test_follow_up_keeps_vault_tools_when_retrieval_picks_bus_tools(monkeypatch, caplog):
    """The real failure: 'dopisz do karty przedmiotu EPE' got bus tools, so vault_read became get_bus_departures."""
    import src.tool_index as ti

    class Idx:
        index_mcp_tools = staticmethod(lambda *a, **k: None)
        get_tools_for_query = staticmethod(lambda q, k=8: {"mcp__0920f19c__get_bus_departures", "manage_memory"})

    monkeypatch.setattr(al, "get_setting", lambda key, default=None: default, raising=False)
    monkeypatch.setattr(al, "get_mcp_manager", lambda: Mgr(), raising=False)
    monkeypatch.setattr(al, "estimate_tokens", lambda *a, **k: 10, raising=False)
    monkeypatch.setattr(al, "blocked_tools_for_owner", lambda owner: set(), raising=False)
    monkeypatch.setattr(al, "_load_mcp_disabled_map", lambda: {}, raising=False)
    monkeypatch.setattr(ti, "get_tool_index", lambda: Idx(), raising=False)

    async def _fake_stream(_candidates, messages, **kwargs):
        yield "data: " + json.dumps({"delta": "ok"}) + "\n\n"
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(al, "stream_llm_with_fallback", _fake_stream, raising=False)
    msgs = [{"role": "user", "content": "Jesteś pewien? Nie ma karty przedmiotu?"},
            turn("mcp__7ba2e08f__vault_search"),
            {"role": "user", "content": "Dopisz do karty przedmiotu EPE, że kolokwium zaliczeniowe z wykładów będzie na platformie Delta"}]

    async def _run():
        return [c async for c in al.stream_agent_loop("https://api.openai.com/v1", "gpt-test", msgs,
                                                       max_rounds=1, relevant_tools=None, owner="admin")]

    with caplog.at_level(logging.INFO, logger="src.agent_loop"):
        asyncio.run(_run())
    kept = [r.getMessage() for r in caplog.records if "Kept tools used in recent turns" in r.getMessage()]
    assert kept and "mcp__7ba2e08f__vault_read" in kept[0] and "mcp__7ba2e08f__vault_write" in kept[0]
