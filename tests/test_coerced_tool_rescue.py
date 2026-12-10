"""A model that reasons about a tool it was not offered gets its call coerced into an offered one by the
server (LM Studio accepts only offered names). The loop must not run that call; it adds the tool and retries."""
import asyncio
import json

import src.agent_loop as al

VAULT = [f"mcp__7ba2e08f__vault_{n}" for n in ("tree", "read", "search", "write", "edit")]
BUS = "mcp__0920f19c__get_bus_departures"
NAV = "mcp__builtin_browser__browser_navigate"
KNOWN = set(VAULT) | {BUS, NAV, "manage_memory", "web_search", "web_fetch", "python", "manage_calendar"}


def rescue(reasoning, called, offered):
    return al._coerced_call_rescue(reasoning, called, set(offered), KNOWN)


def test_the_real_incidents_are_caught():
    # 'dopisz do karty przedmiotu EPE': meant vault_read, ran get_bus_departures
    assert rescue("Use mcp__7ba2e08f__vault_write to append... Let's start by reading the file with vault_read.",
                  [BUS], [BUS, "manage_memory"]) == {VAULT[1], VAULT[3]}
    # 'Wejdź na books.toscrape.com': meant browser_navigate, ran vault_tree
    assert rescue("1. Navigate: Use `mcp__builtin_browser__browser_navigate`.", [VAULT[0]], VAULT[:2]) == {NAV}
    # 'Tak, spróbuj': meant vault_tree, ran manage_memory
    assert rescue("I'll call vault_tree on that folder.", ["manage_memory"], ["manage_memory", "web_search"]) \
        == {VAULT[0]}


def test_no_rescue_when_the_call_matches_the_reasoning_or_nothing_is_missing():
    assert rescue("I'll use vault_read, or maybe vault_tree first.", [VAULT[0]], [VAULT[0]]) == set()
    assert rescue("Remember via manage_memory later.", [VAULT[0]], [VAULT[0], "manage_memory"]) == set()
    assert rescue("Just reading the folder.", [VAULT[0]], [VAULT[0]]) == set()  # names nothing
    assert rescue("", [BUS], [BUS]) == set()


def test_plain_words_and_unknown_or_disabled_tools_do_not_trigger():
    # 'python' is a word, not evidence; a tool not in KNOWN (disabled, other server) is never added
    assert rescue("A python script could do it.", [VAULT[0]], [VAULT[0]]) == set()
    assert rescue("Use mcp__dead__secret_tool now.", [VAULT[0]], [VAULT[0]]) == set()
    assert rescue("vault_reader is not a tool", [BUS], [BUS]) == set()  # whole-word match only


class Mgr:
    _generation = 1

    @staticmethod
    def get_all_tools(disabled=None):
        return [{"server_id": n.split("__")[1], "qualified_name": n, "is_disabled": False} for n in VAULT + [BUS]]

    @staticmethod
    def get_all_openai_schemas(disabled_map=None):
        return [{"type": "function", "function": {"name": n, "description": n,
                                                  "parameters": {"type": "object", "properties": {}}}}
                for n in VAULT + [BUS]]

    plan_mode_blocked_mcp = staticmethod(lambda: ({}, set()))
    get_tool_descriptions_for_prompt = staticmethod(lambda disabled_map=None: "")


def _drive(monkeypatch, rounds, retrieved):
    """rounds: per model call, (thinking text, [native call names]). Returns (executed tool names, tools offered per call)."""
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
    # Small-server completion would hand over the whole vault up front; switch it off to reproduce the gap.
    monkeypatch.setattr(al, "_with_small_server_siblings", lambda names, *a, **k: set(names), raising=False)

    executed, offered, n = [], [], {"i": 0}

    async def _exec(block, *a, **k):
        executed.append(block.tool_type)
        return (block.tool_type, {"output": "ok", "exit_code": 0})

    async def _stream(_candidates, messages, **kwargs):
        offered.append({t["function"]["name"] for t in (kwargs.get("tools") or [])})
        thinking, calls = rounds[min(n["i"], len(rounds) - 1)]
        n["i"] += 1
        if thinking:
            yield f'data: {json.dumps({"delta": thinking, "thinking": True})}\n\n'
        if calls:
            yield f'data: {json.dumps({"type": "tool_calls", "calls": [{"name": c, "arguments": "{}"} for c in calls]})}\n\n'
        else:
            yield f'data: {json.dumps({"delta": "Gotowe."})}\n\n'
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(al, "execute_tool_block", _exec, raising=False)
    monkeypatch.setattr(al, "stream_llm_with_fallback", _stream, raising=False)
    msgs = [{"role": "user", "content": "cześć"}, {"role": "assistant", "content": "Cześć!"},
            {"role": "user", "content": "dopisz do karty przedmiotu EPE, że kolokwium jest na Delcie"}]

    async def _run():
        return [c async for c in al.stream_agent_loop("https://api.openai.com/v1", "gpt-test", msgs,
                                                       max_rounds=5, relevant_tools=None, owner="admin")]

    asyncio.run(_run())
    return executed, offered


def test_loop_does_not_run_the_coerced_call_and_retries_with_the_meant_tool(monkeypatch):
    executed, offered = _drive(monkeypatch, [
        ("I'll read the card first with vault_read.", [BUS]),   # coerced
        ("Now reading it.", [VAULT[1]]),                         # the meant call, now offered
        ("", []),                                                # answer
    ], retrieved={BUS, VAULT[0]})
    assert BUS not in executed and executed[:1] == [VAULT[1]]
    assert VAULT[1] not in offered[0] and VAULT[1] in offered[1]


def test_no_endless_retry_when_the_model_keeps_calling_the_wrong_tool(monkeypatch):
    executed, _ = _drive(monkeypatch, [("I need vault_read.", [BUS])], retrieved={BUS})
    # After one rescue vault_read is offered; reasoning then names nothing missing, so the call runs.
    assert executed and executed[0] == BUS


def test_at_most_two_rescues_per_turn(monkeypatch):
    executed, offered = _drive(monkeypatch, [
        ("Use vault_read.", [BUS]), ("Use vault_write.", [BUS]), ("Use vault_edit.", [BUS]), ("", []),
    ], retrieved={BUS})
    assert executed[:1] == [BUS]          # third coerced call runs: the cap stops further retries
    assert len(offered) >= 3 and VAULT[4] not in offered[2]
