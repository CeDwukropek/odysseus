"""Browser-tool screenshots stored as files, so a chat shows them after a reload too.

The MCP result carries the image as base64; it used to go to the browser only live, and history kept just
"[Screenshot captured]". Saved under DATA_DIR/screenshots and referenced by URL from the tool event.
"""
from __future__ import annotations

import base64
import binascii
import logging
import os
import re
import time
import uuid

from src.constants import DATA_DIR

logger = logging.getLogger(__name__)

DIR = os.path.join(DATA_DIR, "screenshots")
URL_PREFIX = "/api/screenshots/"
NAME_RE = re.compile(r"[0-9a-f]{32}\.(?:png|jpg|webp)")
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MAX_BYTES = 15 * 1024 * 1024
KEEP_DAYS = 180  # shortcut: age-based prune on save; upgrade to deleting with the chat if it ever matters


def save(image: dict) -> str | None:
    """{'data': base64, 'mimeType': ...} -> URL of the stored file, or None if it can't be stored."""
    ext = EXT.get(str(image.get("mimeType") or "").lower())
    if not ext:
        return None
    try:
        raw = base64.b64decode(image.get("data") or "", validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_BYTES:
        return None
    try:
        os.makedirs(DIR, exist_ok=True)
        name = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(DIR, name), "wb") as f:
            f.write(raw)
        _prune()
        return URL_PREFIX + name
    except OSError as exc:
        logger.warning("screenshot not saved: %s", exc)
        return None


def path_for(name: str) -> str | None:
    """Filesystem path for a stored screenshot name, or None for anything else (no traversal)."""
    if not NAME_RE.fullmatch(name or ""):
        return None
    path = os.path.join(DIR, name)
    return path if os.path.isfile(path) else None


def display_src(image: dict) -> str:
    """URL of the stored copy; the inline data URL only if storing failed (then it shows live only)."""
    return save(image) or f"data:{image.get('mimeType', 'image/png')};base64,{image.get('data', '')}"


def _prune() -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    for name in os.listdir(DIR):
        path = os.path.join(DIR, name)
        try:
            if NAME_RE.fullmatch(name) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass
