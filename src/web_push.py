"""Web Push to the admin's devices, fed by the ntfy topic everything already publishes to.

Reminders, the vault, the bus alerts and the host services (server monitor, preview links, frrr backup)
all post to ntfy. bridge_loop() follows that topic and forwards each message as a Web Push, so a
notification on the phone comes from Odysseus (its icon, tap opens the window) instead of the ntfy app.
VAPID key and subscriptions live in DATA_DIR, so they survive deploys and are in the deploy backups.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
import time

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from src.constants import DATA_DIR

logger = logging.getLogger(__name__)

KEY_FILE = os.path.join(DATA_DIR, "web_push_vapid.pem")
SUBS_FILE = os.path.join(DATA_DIR, "web_push_subscriptions.json")
STATE_FILE = os.path.join(DATA_DIR, "web_push_bridge.json")
CONTACT = os.getenv("WEB_PUSH_CONTACT", "mailto:odysseus@example.invalid")  # VAPID 'sub'; FCM only checks the form
# ntfy titles/tags -> window opened when the notification is tapped (an explicit ntfy Click wins).
CLICK_BY_TITLE = {"Porządki w vaulcie": "/vault", "Link preview": "/server", "Serwer": "/server",
                  "Kopia frrr.pl": "/frrr", "PC z RTX": "/pc"}
_lock = threading.Lock()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _private_key():
    with _lock:
        if not os.path.exists(KEY_FILE):
            pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
        with open(KEY_FILE, "rb") as f:
            return serialization.load_pem_private_key(f.read(), None)


def public_key() -> str:
    """applicationServerKey for pushManager.subscribe: the uncompressed P-256 point, base64url."""
    return _b64(_private_key().public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def subscriptions() -> list[dict]:
    return _load(SUBS_FILE, [])


def subscribe(sub: dict, label: str = "") -> None:
    endpoint, keys = sub.get("endpoint"), sub.get("keys") or {}
    if not (isinstance(endpoint, str) and endpoint.startswith("https://") and keys.get("p256dh") and keys.get("auth")):
        raise ValueError("Niepoprawna subskrypcja push")
    with _lock:
        subs = [s for s in subscriptions() if s["endpoint"] != endpoint]
        subs.append({"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]},
                     "label": label[:120], "created": int(time.time())})
        _save(SUBS_FILE, subs)


def unsubscribe(endpoint: str) -> None:
    with _lock:
        _save(SUBS_FILE, [s for s in subscriptions() if s["endpoint"] != endpoint])


def send(title: str, body: str, url: str = "/", tag: str | None = None) -> int:
    """Push to every subscribed device; returns how many accepted it. Drops subscriptions the push
    service reports gone (404/410), e.g. after notifications were turned off in Android settings."""
    from pywebpush import WebPushException, webpush

    payload = json.dumps({"title": title or "Odysseus", "body": body or "", "url": url or "/", "tag": tag},
                         ensure_ascii=False)
    _private_key()  # creates KEY_FILE on first use; pywebpush reads a PEM only from a file path
    sent, gone = 0, []
    for s in subscriptions():
        try:
            webpush({"endpoint": s["endpoint"], "keys": s["keys"]}, payload, vapid_private_key=KEY_FILE,
                    vapid_claims={"sub": CONTACT}, ttl=24 * 3600, timeout=10,
                    headers={"Urgency": "high"})  # normal urgency waits for the phone to leave Doze
            sent += 1
        except WebPushException as exc:
            code = getattr(exc.response, "status_code", None)
            if code in (404, 410):
                gone.append(s["endpoint"])
            else:
                logger.warning("web push failed (%s): %s", code, exc)
        except Exception as exc:  # one dead device must not stop the others
            logger.warning("web push failed: %s", exc)
    for endpoint in gone:
        unsubscribe(endpoint)
    return sent


def click_url(msg: dict) -> str:
    click = msg.get("click") or ""
    if click.startswith("/"):
        return click
    return CLICK_BY_TITLE.get(msg.get("title") or "", "/")


def _ntfy_source():
    """(topic URL, headers) of the ntfy integration reminders use, or None."""
    from src.ntfy_push import _integration
    from src.settings import load_settings

    intg = _integration()
    if intg is None:
        return None
    topic = load_settings().get("reminder_ntfy_topic") or "reminders"
    headers = {"Authorization": f'Bearer {intg["api_key"]}'} if intg.get("api_key") else {}
    return f'{intg["base_url"].rstrip("/")}/{topic}', headers


async def bridge_loop():
    """Follow the ntfy topic and forward each message. Resumes from the last forwarded id after a
    restart, so a message that arrived during a deploy is still delivered (ntfy caches 12 h)."""
    while True:
        try:
            source = _ntfy_source()
            if source is None or not subscriptions():
                await asyncio.sleep(60)
                continue
            url, headers = source
            since = _load(STATE_FILE, {}).get("last_id") or "10m"
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None)) as client:
                async with client.stream("GET", f"{url}/json", params={"since": since}, headers=headers) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        msg = json.loads(line) if line.strip() else {}
                        if msg.get("event") != "message":
                            continue
                        await asyncio.to_thread(send, msg.get("title") or "Odysseus", msg.get("message") or "",
                                                click_url(msg), msg.get("id"))
                        _save(STATE_FILE, {"last_id": msg["id"]})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.info("web push bridge reconnecting: %s", exc)
        await asyncio.sleep(10)
