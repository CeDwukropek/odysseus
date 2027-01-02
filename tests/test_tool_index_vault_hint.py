from src.tool_index import ToolIndex


def make(names):
    ti = ToolIndex.__new__(ToolIndex)  # no embedding lanes needed for the keyword path
    ti._mcp_names = set(names)
    ti.retrieve = lambda query, k=8: []
    return ti


MCP = {"mcp__7ba2e08f__vault_tree", "mcp__7ba2e08f__vault_propose_moves", "mcp__0920f19c__get_bus_schedule"}


def test_polish_note_words_force_in_every_vault_tool():
    for q in ("uporządkuj mi Inbox w notatkach", "dopisz do notatki wzór", "posprzątaj w Obsidianie", "co mam w vaulcie",
              "Pokaż karte przedmiotu EPE", "dopisz do karty przedmiotu, że kolokwium jest na Delcie"):
        tools = make(MCP).get_tools_for_query(q)
        assert {"mcp__7ba2e08f__vault_tree", "mcp__7ba2e08f__vault_propose_moves"} <= tools, q
        assert "mcp__0920f19c__get_bus_schedule" not in tools


def test_unrelated_queries_do_not_pull_vault_tools():
    assert not any("vault" in t for t in make(MCP).get_tools_for_query("jaki autobus do Krakowa"))
    assert not any("vault" in t for t in make(set()).get_tools_for_query("notatki"))  # MCP not indexed yet: nothing to add


PROJECTS = {"mcp__aa11bb22__tasks_create", "mcp__aa11bb22__projects_list", "mcp__0920f19c__get_bus_schedule"}


def test_project_and_task_words_pull_in_the_projects_tools():
    for q in ("dodaj task do projektu SWARM", "co mam do zrobienia w tym tygodniu", "zrób research do projektu dron",
              "zakończ projekt Highlander", "przesuń termin zadania na piątek", "dopisz do to-do list", "dodaj do podprojektu"):
        tools = make(PROJECTS).get_tools_for_query(q)
        assert {"mcp__aa11bb22__tasks_create", "mcp__aa11bb22__projects_list"} <= tools, q
    assert not any("projects" in t for t in make(PROJECTS).get_tools_for_query("jaki autobus do Krakowa"))
