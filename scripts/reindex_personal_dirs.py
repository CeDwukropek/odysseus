"""Re-index the tracked personal-docs directories in the vector store.

Indexing happens only when a directory is added, but the vault folders mounted under
data/personal_docs (Uczelnia, Projekty) change every day, so a nightly cron re-indexes them:

    docker exec odysseus-odysseus-1 python scripts/reindex_personal_dirs.py
    docker exec odysseus-odysseus-1 python scripts/reindex_personal_dirs.py --add data/personal_docs/Uczelnia

Each directory is dropped and indexed again, so deleted and renamed notes disappear too.
After --add, restart Odysseus so the Personal docs list shows the new directory.
"""
import argparse
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.constants import PERSONAL_DIR  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("reindex")
DIRS_FILE = os.path.join(PERSONAL_DIR, "indexed_directories.json")


def tracked() -> list[str]:
    try:
        with open(DIRS_FILE, encoding="utf-8") as f:
            dirs = json.load(f)
        return [d for d in dirs if isinstance(d, str)]
    except (OSError, ValueError):
        return []


def add(directory: str) -> str:
    base = os.path.realpath(PERSONAL_DIR)
    path = os.path.realpath(directory)
    if os.path.commonpath([path, base]) != base or not os.path.isdir(path):
        sys.exit(f"{directory}: must be an existing directory inside {PERSONAL_DIR}")
    dirs = tracked()
    if path not in dirs:
        dirs.append(path)
        with open(DIRS_FILE, "w", encoding="utf-8") as f:
            json.dump(dirs, f, indent=2)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", action="append", default=[], help="directory inside personal_docs to start tracking")
    ap.add_argument("--owner", default=os.getenv("ODYSSEUS_ADMIN_USER", "admin"))
    args = ap.parse_args()
    for d in args.add:
        log.info("tracking %s", add(d))

    from src.rag_manager import RAGManager
    rag = RAGManager()
    failed = 0
    for d in tracked():
        if not os.path.isdir(d):
            log.warning("skip %s: missing (unmounted?) - keeping its old chunks", d)
            continue
        removed = rag.vector_rag.remove_directory(d)
        result = rag.index_personal_documents(d, owner=args.owner)
        log.info("%s: removed %s, %s", d, removed.get("removed_count", removed.get("message")), result.get("message"))
        failed += 0 if result.get("success") else 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
