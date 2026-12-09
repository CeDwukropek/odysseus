import asyncio
import base64
import json

import httpx
import pytest

pywebpush = pytest.importorskip("pywebpush")
from src import web_push  # noqa: E402

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "p", "auth": "a"}}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    for name in ("KEY_FILE", "SUBS_FILE", "STATE_FILE"):
        monkeypatch.setattr(web_push, name, str(tmp_path / name))


def test_public_key_is_a_stable_uncompressed_p256_point():
    key = web_push.public_key()
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    assert len(raw) == 65 and raw[0] == 4
    assert web_push.public_key() == key  # generated once, then reused


def test_subscribe_replaces_same_endpoint_and_rejects_junk():
    web_push.subscribe(SUB, "phone")
    web_push.subscribe(SUB, "phone again")
    assert [s["label"] for s in web_push.subscriptions()] == ["phone again"]
    for bad in ({}, {"endpoint": "http://x", "keys": SUB["keys"]}, {"endpoint": SUB["endpoint"], "keys": {}}):
        with pytest.raises(ValueError):
            web_push.subscribe(bad)


def test_send_drops_devices_the_push_service_reports_gone(monkeypatch):
    web_push.subscribe(SUB)
    web_push.subscribe({**SUB, "endpoint": "https://fcm.googleapis.com/fcm/send/gone"})
    calls = []

    def fake(sub, payload, **kw):
        from py_vapid import Vapid
        Vapid.from_file(kw["vapid_private_key"]).sign({**kw["vapid_claims"], "aud": "https://fcm.googleapis.com"})
        calls.append((sub["endpoint"], json.loads(payload), kw["vapid_claims"]))
        if sub["endpoint"].endswith("gone"):
            raise pywebpush.WebPushException("gone", response=httpx.Response(410))

    monkeypatch.setattr(pywebpush, "webpush", fake)
    assert web_push.send("Serwer", "dysk 90%", "/server") == 1
    assert calls[0][1] == {"title": "Serwer", "body": "dysk 90%", "url": "/server", "tag": None}
    assert calls[0][2]["sub"].startswith("mailto:")
    assert [s["endpoint"] for s in web_push.subscriptions()] == [SUB["endpoint"]]


def test_click_url_prefers_local_click_then_known_title():
    assert web_push.click_url({"click": "/vault", "title": "Serwer"}) == "/vault"
    assert web_push.click_url({"click": "https://evil.example", "title": "Serwer"}) == "/server"
    assert web_push.click_url({"title": "Przypomnienie"}) == "/"


def test_bridge_forwards_ntfy_messages_and_remembers_the_last_id(monkeypatch):
    web_push.subscribe(SUB)
    lines = "\n".join(json.dumps(m) for m in (
        {"event": "open"}, {"event": "message", "id": "m1", "title": "Link preview", "message": "dodany :8455"},
        {"event": "keepalive"}, {"event": "message", "id": "m2", "message": "bez tytułu"})) + "\n"
    seen_params = []

    def handler(request):
        seen_params.append(dict(request.url.params))
        return httpx.Response(200, text=lines)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(web_push.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(web_push, "_ntfy_source", lambda: ("http://ntfy/odysseus-emil", {}))
    sent = []
    monkeypatch.setattr(web_push, "send", lambda *a: sent.append(a) or 1)

    async def one_pass():
        task = asyncio.create_task(web_push.bridge_loop())
        while len(sent) < 2:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(asyncio.wait_for(one_pass(), 5))
    assert sent == [("Link preview", "dodany :8455", "/server", "m1"), ("Odysseus", "bez tytułu", "/", "m2")]
    assert seen_params[0]["since"] == "10m"
    assert json.load(open(web_push.STATE_FILE)) == {"last_id": "m2"}
