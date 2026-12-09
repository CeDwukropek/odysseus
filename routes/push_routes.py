"""Web Push subscriptions for the admin's devices (see src/web_push.py). Admin-only: the pushes carry
server alerts, so another account must not be able to subscribe to them."""
import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.middleware import require_admin
from src import web_push


class Subscription(BaseModel):
    subscription: dict
    label: str = ""


class Endpoint(BaseModel):
    endpoint: str


def setup_push_routes():
    router = APIRouter(prefix="/api/push", tags=["push"])

    @router.get("/key")
    async def key(request: Request):
        require_admin(request)
        return {"public_key": await asyncio.to_thread(web_push.public_key)}

    @router.post("/subscribe")
    async def subscribe(body: Subscription, request: Request):
        require_admin(request)
        try:
            web_push.subscribe(body.subscription, body.label)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"devices": len(web_push.subscriptions())}

    @router.post("/unsubscribe")
    async def unsubscribe(body: Endpoint, request: Request):
        require_admin(request)
        web_push.unsubscribe(body.endpoint)
        return {"devices": len(web_push.subscriptions())}

    @router.post("/test")
    async def test(request: Request):
        require_admin(request)
        sent = await asyncio.to_thread(web_push.send, "Odysseus", "Powiadomienia działają na tym urządzeniu.", "/")
        return {"sent": sent, "devices": len(web_push.subscriptions())}

    return router
