"""Server panels: the weekly frrr.pl backup and the GPU PC (power, GPU load, report queue).

Odysseus only relays: the backup service runs on the host (~/server-ops/ops/frrr-backup-api.py),
pc-power and report-queue are containers on the odysseus_default network. Every call is admin-only,
because the buttons power a real computer on and off. Each upstream failing is reported in its own
section, so a sleeping report queue never blanks the power readout.
"""
import asyncio
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.middleware import require_admin

TIMEOUT = httpx.Timeout(8.0, connect=3.0)
JOB_FIELDS = ("id", "title", "state", "executor", "created", "queued", "started", "error")


class HoldRequest(BaseModel):
    minutes: int = Field(60, ge=1, le=180)


def _upstreams():
    return {
        "backup": (os.getenv("FRRR_BACKUP_URL", "http://172.23.0.1:7120"), os.getenv("FRRR_BACKUP_TOKEN", "")),
        "power": (os.getenv("PC_POWER_URL", "http://pc-power:7100"), os.getenv("PC_POWER_TOKEN", "")),
        "queue": (os.getenv("REPORT_QUEUE_URL", "http://report-queue:7110"), os.getenv("REPORT_QUEUE_TOKEN", "")),
    }


def summarize_jobs(jobs):
    """Report-queue job list -> what the PC window shows: the running job, the waiting line, the last results."""
    slim = [{k: j.get(k) for k in JOB_FIELDS} for j in jobs if isinstance(j, dict)]
    for j in slim:
        if j["error"]:
            j["error"] = str(j["error"])[:300]
    return {
        "running": [j for j in slim if j["state"] == "running"],
        "queued": sorted((j for j in slim if j["state"] == "queued"), key=lambda j: j["queued"] or 0),
        "recent": sorted((j for j in slim if j["state"] in ("done", "error")),
                         key=lambda j: j["started"] or j["created"] or 0, reverse=True)[:5],
    }


def setup_server_panels_routes(transport=None):
    router = APIRouter(prefix="/api/server-panels", tags=["server-panels"])

    async def call(name, method, path, json=None):
        base, token = _upstreams()[name]
        if not token:
            return {"error": f"Brak tokenu dla usługi {name} w konfiguracji Odysseusa."}
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, transport=transport) as client:
                r = await client.request(method, base.rstrip("/") + path, json=json,
                                         headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            return {"error": f"Usługa {name} nie odpowiada ({type(exc).__name__})."}
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400:
            detail = body.get("detail") or body.get("message") if isinstance(body, dict) else None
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
        power, gpu, jobs, backup = await asyncio.gather(
            call("power", "GET", "/status"), call("power", "GET", "/gpu"),
            call("queue", "GET", "/jobs"), call("backup", "GET", "/api"))
        queue = jobs if isinstance(jobs, dict) else summarize_jobs(jobs)
        backup_running = bool(isinstance(backup, dict) and backup.get("running"))
        return {"power": power, "gpu": gpu, "queue": queue, "backup_running": backup_running}

    @router.post("/pc/{action}")
    async def pc_power(action: str, request: Request, body: HoldRequest | None = None, force: bool = False):
        require_admin(request)
        if action not in ("on", "off", "hold"):
            raise HTTPException(status_code=404, detail="Nieznana akcja.")
        if action == "off" and not force:
            # Shutting down mid-job loses the work: the report run or the backup download.
            jobs, backup = await asyncio.gather(call("queue", "GET", "/jobs"), call("backup", "GET", "/api"))
            busy = isinstance(jobs, list) and summarize_jobs(jobs)["running"]
            if busy or (isinstance(backup, dict) and backup.get("running")):
                raise HTTPException(status_code=409, detail="Na PC trwa zadanie. Wyłączenie je przerwie.")
        payload = {"minutes": (body or HoldRequest()).minutes} if action == "hold" else None
        result = await call("power", "POST", f"/{action}", json=payload)
        if isinstance(result, dict) and result.get("status") == 409:
            raise HTTPException(status_code=409, detail="PC jest właśnie włączany albo wyłączany.")
        return _raise_on_error(result)

    return router
