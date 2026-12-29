"""Server panels: the weekly frrr.pl backup, the GPU PC (power, what the graphics card is busy with),
the whole-server monitor and the vault move plans the agent proposed (they run only when approved here).

Odysseus only relays: the backup and monitor services run on the host (~/server-ops/ops/frrr-backup-api.py,
server-monitor-api.py; it can start, stop and restart containers and publish them through Tailscale, but only for a person: see require_person),
pc-power is a container on the odysseus_default network. Every call is admin-only, because the buttons
power a real computer on and off. Each upstream failing is reported in its own section, so a stuck
GPU readout never blanks the power state.
"""
import asyncio
import os
import re
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.middleware import INTERNAL_TOOL_HEADER, require_admin
from src import vault

CONTAINER_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
TIMEOUT = httpx.Timeout(8.0, connect=3.0)


class HoldRequest(BaseModel):
    minutes: int = Field(60, ge=1, le=180)


def require_person(request: Request):
    """Admin, and not the agent: its loopback calls pass require_admin with the internal token.
    Container logs can hold secrets and text written by strangers, and a stopped container is an outage."""
    if INTERNAL_TOOL_HEADER in request.headers:
        raise HTTPException(status_code=403, detail="Kontenerami steruje tylko człowiek w oknie Serwer.")
    require_admin(request)


def _upstreams():
    return {
        "backup": (os.getenv("FRRR_BACKUP_URL", "http://172.23.0.1:7120"), os.getenv("FRRR_BACKUP_TOKEN", "")),
        "power": (os.getenv("PC_POWER_URL", "http://pc-power:7100"), os.getenv("PC_POWER_TOKEN", "")),
        "monitor": (os.getenv("SERVER_MONITOR_URL", "http://172.23.0.1:7121"), os.getenv("SERVER_MONITOR_TOKEN", "")),
    }


def busy_reason(power, gpu, backup, now=None):
    """Why powering off now would lose work, or None. A hold is set by `pc run`/`pc ssh` and the report queue."""
    if isinstance(backup, dict) and backup.get("running"):
        return "Trwa kopia frrr.pl."
    procs = gpu.get("processes") if isinstance(gpu, dict) else None
    if procs:
        return f"Na karcie graficznej liczy {len(procs)} proces(y), np. {procs[0].get('name') or 'nieznany'}."
    hold = power.get("hold_until") if isinstance(power, dict) else None
    if hold and hold > (now or time.time()):
        return "PC jest trzymany włączony (zdalna praca lub zadanie)."
    return None


def setup_server_panels_routes(transport=None):
    router = APIRouter(prefix="/api/server-panels", tags=["server-panels"])

    async def call(name, method, path, json=None, headers=None, timeout=None):
        base, token = _upstreams()[name]
        if not token:
            return {"error": f"Brak tokenu dla usługi {name} w konfiguracji Odysseusa."}
        try:
            async with httpx.AsyncClient(timeout=timeout or TIMEOUT, transport=transport) as client:
                r = await client.request(method, base.rstrip("/") + path, json=json,
                                         headers={"Authorization": f"Bearer {token}", **(headers or {})})
        except httpx.HTTPError as exc:
            return {"error": f"Usługa {name} nie odpowiada ({type(exc).__name__})."}
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400:
            detail = (body.get("detail") or body.get("message") or body.get("error")) if isinstance(body, dict) else None
            return {"error": detail or f"Usługa {name} odpowiedziała {r.status_code}.", "status": r.status_code}
        return body

    def _raise_on_error(result):
        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=result.get("status", 502), detail=result["error"])
        return result

    @router.get("/backup")
    async def backup_state(request: Request):
        require_admin(request)
        backup, power = await asyncio.gather(call("backup", "GET", "/api"), call("power", "GET", "/status"))
        return {"backup": backup, "power": power}

    @router.post("/backup/run")
    async def backup_run(request: Request):
        require_admin(request)
        return _raise_on_error(await call("backup", "POST", "/run"))

    @router.get("/pc")
    async def pc_state(request: Request):
        require_admin(request)
        power, gpu, backup, energy = await asyncio.gather(
            call("power", "GET", "/status"), call("power", "GET", "/gpu"), call("backup", "GET", "/api"),
            call("power", "GET", "/energy"))  # cached plug reading: no extra eWeLink calls
        backup_running = bool(isinstance(backup, dict) and backup.get("running"))
        return {"power": power, "gpu": gpu, "backup_running": backup_running, "energy": energy}

    @router.get("/pc/models")
    async def pc_models(request: Request):
        require_admin(request)
        return _raise_on_error(await call("power", "GET", "/models", timeout=30))

    @router.post("/pc/models/settings")
    async def pc_model_settings(request: Request, body: dict):
        require_admin(request)
        return _raise_on_error(await call("power", "POST", "/models/settings", json=body, timeout=30))

    @router.post("/pc/models/reload")
    async def pc_model_reload(request: Request, body: dict):
        require_admin(request)  # unload + load of a 15 GB model takes ~20-60 s
        return _raise_on_error(await call("power", "POST", "/models/reload", json=body, timeout=300))

    @router.post("/pc/{action}")
    async def pc_power(action: str, request: Request, body: HoldRequest | None = None, force: bool = False):
        require_admin(request)
        if action not in ("on", "off", "hold"):
            raise HTTPException(status_code=404, detail="Nieznana akcja.")
        if action == "off" and not force:
            # Shutting down mid-run loses the work: a training run, the backup download, a remote session.
            power, gpu, backup = await asyncio.gather(
                call("power", "GET", "/status"), call("power", "GET", "/gpu"), call("backup", "GET", "/api"))
            reason = busy_reason(power, gpu, backup)
            if reason:
                raise HTTPException(status_code=409, detail=f"{reason} Wyłączenie to przerwie.")
        payload = {"minutes": (body or HoldRequest()).minutes} if action == "hold" else None
        # X-PC-Client: the energy stats count this wake under "button in the window"
        result = await call("power", "POST", f"/{action}", json=payload, headers={"X-PC-Client": "panel"})
        if isinstance(result, dict) and result.get("status") == 409:
            raise HTTPException(status_code=409, detail="PC jest właśnie włączany albo wyłączany.")
        return _raise_on_error(result)

    @router.get("/server")
    async def server_state(request: Request):
        require_admin(request)
        return _raise_on_error(await call("monitor", "GET", "/api"))

    @router.get("/server/history")
    async def server_history(request: Request):
        require_admin(request)
        return _raise_on_error(await call("monitor", "GET", "/api/history"))

    def _container_path(name, action):
        if not CONTAINER_NAME.fullmatch(name):
            raise HTTPException(status_code=404, detail="Nieznany kontener.")
        return f"/api/containers/{name}/{action}"

    @router.get("/server/containers/{name}/{view}")
    async def container_view(name: str, view: str, request: Request):
        require_person(request)
        if view not in ("logs", "shot"):
            raise HTTPException(status_code=404, detail="Nieznany widok.")
        return _raise_on_error(await call("monitor", "GET", _container_path(name, view), timeout=60))

    @router.post("/server/containers/{name}/{action}")
    async def container_action(name: str, action: str, request: Request):
        require_person(request)
        if action not in ("start", "stop", "restart", "tunnel", "tunnel-off", "funnel", "funnel-off"):
            raise HTTPException(status_code=404, detail="Nieznana akcja.")
        # the monitor gives the container 30 s to finish and then re-reads the list
        return _raise_on_error(await call("monitor", "POST", _container_path(name, action), timeout=100))

    @router.get("/vault")
    def vault_plans(request: Request):
        require_admin(request)
        plans = vault.list_plans()
        for p in plans:  # the window shows paths and short diffs; full note contents stay on the server
            p["edits"] = [{k: v for k, v in e.items() if k != "content"} for e in p.get("edits") or []]
        return {"plans": plans, "conflicts": vault.conflicts()}

    @router.post("/vault/{plan_id}/{decision}")
    def vault_decide(plan_id: str, decision: str, request: Request):
        # The only way a proposed move runs: a person clicking in the window, never the agent.
        require_admin(request)
        if decision not in ("approve", "reject"):
            raise HTTPException(status_code=404, detail="Nieznana decyzja.")
        try:
            return vault.apply_plan(plan_id) if decision == "approve" else vault.reject_plan(plan_id)
        except vault.VaultError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    return router
