"""Auto-memory: extraction window and Mem0-style ADD / UPDATE / DELETE against related memories."""
import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_extractor():
    # By path, like test_memory_extractor_vector_cross_tenant: avoids services/__init__'s heavy imports.
    path = ROOT / "services" / "memory" / "memory_extractor.py"
    spec = importlib.util.spec_from_file_location("memory_extractor_ops_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ext = _load_extractor()


def msg(role, text):
    return {"role": role, "content": text}


# ---- extraction_window ----

def test_window_skips_pings_and_covers_new_messages_only():
    ping = [msg("user", "Czy żyjesz?"), msg("assistant", "Tak!")]
    assert ext.extraction_window(ping, 0) == 0

    talk = ping + [msg("user", "Jestem na 3. semestrze Elektrotechniki, mam kolokwium z RZPE 18 listopada."),
                   msg("assistant", "Powodzenia!")]
    assert ext.extraction_window(talk, 0) == 4
    assert ext.extraction_window(talk, 2) == 2       # only what came after the last run
    assert ext.extraction_window(talk, 4) == 0       # nothing new
    assert ext.extraction_window(talk, 99) == 4      # stale cursor (history trimmed) -> start over


def test_window_is_capped_and_tolerates_multimodal_and_junk():
    long = [msg("user", "x" * 50), msg("assistant", "ok")] * 10
    assert ext.extraction_window(long, 0) == ext.MAX_WINDOW
    multimodal = [{"role": "user", "content": [{"type": "text", "text": "y" * 60}, {"type": "image_url"}]},
                  msg("assistant", "ok")]
    assert ext.extraction_window(multimodal, 0) == 2
    assert ext.extraction_window([object(), object()], 0) == 0
    assert ext.extraction_window(None, 0) == 0


# ---- extract_and_store operations ----

class Session:
    owner = "emil"
    session_id = "s1"

    def get_context_messages(self):
        return [msg("user", "Już jestem na 4. semestrze, a projekt dronowy porzuciłem."), msg("assistant", "Jasne.")]


class Memory:
    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]
        self.saved = None

    def load_all_for_update(self):
        return self.rows

    def find_duplicates(self, text, subset):
        return [r for r in subset if r.get("text", "").strip().lower() == text.strip().lower()]

    def add_entry(self, text, source="auto", category="fact", owner=None):
        return {"id": f"new-{len(self.rows)}", "text": text, "source": source, "category": category, "owner": owner}

    def save(self, rows):
        self.saved = [dict(r) for r in rows]


class Vector:
    healthy = True

    def __init__(self, ids):
        self.ids, self.log = ids, []

    def search(self, query, k=8):
        return [{"memory_id": i, "score": 0.8} for i in self.ids][:k]

    def find_similar(self, text, threshold=0.72):
        return None

    def add(self, mid, text):
        self.log.append(("add", mid, text))

    def remove(self, mid):
        self.log.append(("remove", mid))


ROWS = [
    {"id": "sem", "text": "Użytkownik jest na 3. semestrze.", "source": "auto", "category": "study", "owner": "emil"},
    {"id": "drone", "text": "Użytkownik pracuje nad projektem dronowym.", "source": "auto", "category": "project", "owner": "emil"},
    {"id": "pref", "text": "Gdy pytam o spotkania, wyklucz plan zajęć.", "source": "ai_agent", "category": "preference", "owner": "emil"},
    {"id": "other", "text": "Inny użytkownik lubi kawę.", "source": "auto", "category": "fact", "owner": "kasia"},
]


def run(monkeypatch, ops, rows=ROWS, related=("sem", "drone", "pref", "other")):
    seen = {}
    stub = types.ModuleType("src.llm_core")

    async def llm_call_async(url, model, messages, **kw):
        seen["prompt"] = messages[1]["content"]
        return json.dumps(ops)

    stub.llm_call_async = llm_call_async
    monkeypatch.setitem(sys.modules, "src", sys.modules.get("src") or types.ModuleType("src"))
    monkeypatch.setitem(sys.modules, "src.llm_core", stub)
    mem, vec = Memory(rows), Vector(list(related))
    asyncio.run(ext.extract_and_store(Session(), mem, vec, "http://llm", "local", window=2))
    return mem, vec, seen["prompt"]


def test_related_memories_are_shown_by_ref_and_never_other_users(monkeypatch):
    _, _, prompt = run(monkeypatch, [])
    assert "m1: Użytkownik jest na 3. semestrze." in prompt
    assert "Inny użytkownik" not in prompt
    assert "sem" not in prompt.split("Conversation")[0].replace("semestrze", "")  # real ids stay hidden


def test_update_replaces_the_fact_and_its_vector(monkeypatch):
    mem, vec, _ = run(monkeypatch, [{"op": "UPDATE", "ref": "m1", "text": "Użytkownik jest na 4. semestrze.", "category": "study"}])
    texts = {r["id"]: r["text"] for r in mem.saved}
    assert texts["sem"] == "Użytkownik jest na 4. semestrze."
    assert len(mem.saved) == len(ROWS)
    assert ("remove", "sem") in vec.log and ("add", "sem", "Użytkownik jest na 4. semestrze.") in vec.log


def test_delete_only_removes_auto_facts(monkeypatch):
    mem, vec, _ = run(monkeypatch, [{"op": "DELETE", "ref": "m2"}, {"op": "DELETE", "ref": "m3"}])
    ids = {r["id"] for r in mem.saved}
    assert "drone" not in ids                      # written by the extractor: may go
    assert "pref" in ids                           # saved on purpose: stays
    assert ("remove", "drone") in vec.log and ("remove", "pref") not in vec.log


def test_add_still_works_and_unknown_refs_cannot_touch_anything(monkeypatch):
    mem, _, _ = run(monkeypatch, [
        {"op": "ADD", "text": "Użytkownik trenuje modele na PC z RTX 5060 Ti.", "category": "setup"},
        {"op": "UPDATE", "ref": "m9", "text": "Użytkownik studiuje automatykę.", "category": "study"},
        {"op": "DELETE", "ref": "sem"},
    ])
    texts = [r["text"] for r in mem.saved]
    assert "Użytkownik trenuje modele na PC z RTX 5060 Ti." in texts
    assert "Użytkownik studiuje automatykę." in texts            # unknown ref -> plain ADD
    assert "Użytkownik jest na 3. semestrze." in texts           # real id as ref is ignored


def test_nothing_to_do_saves_nothing(monkeypatch):
    mem, _, _ = run(monkeypatch, [])
    assert mem.saved is None
