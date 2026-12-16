"""Settings and status of the Obsidian projects integration (calendar, reminders, digest, research)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from core.middleware import require_admin
from src import projects, projects_service


def setup_projects_routes() -> APIRouter:
    router = APIRouter(prefix="/api/projects", tags=["projects"])

    @router.get("/settings")
    def get_settings(request: Request):
        require_admin(request)
        try:
            all_projects = projects.load_all()
        except projects.vault.VaultError as exc:
            raise HTTPException(status_code=503, detail=f"Vault niedostępny: {exc}")
        tags = {}
        for p in all_projects:
            for t in p.tags + [t for task in p.tasks for t in task.tags]:
                tags[t] = tags.get(t, 0) + 1
        return {"settings": projects_service.settings(), "statuses": projects.STATUSES,
                "tags": sorted(tags, key=lambda t: -tags[t]),
                "projects": [{"name": p.name, "status": p.status} for p in all_projects],
                "status": projects_service.status()}

    @router.put("/settings")
    async def put_settings(request: Request):
        require_admin(request)
        body = await request.json()
        try:
            saved = projects_service.save_settings(body.get("settings", body))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Nieprawidłowe ustawienia: {exc}")
        counts = await asyncio.to_thread(projects_service.sync_calendar, True)
        return {"settings": saved, "sync": counts}

    @router.post("/sync")
    async def sync_now(request: Request):
        require_admin(request)
        return {"sync": await asyncio.to_thread(projects_service.sync_calendar, True)}

    @router.post("/digest/test")
    async def digest_test(request: Request):
        require_admin(request)
        from datetime import date
        s = projects_service.settings()
        text = await asyncio.to_thread(projects_service.digest_text, projects.load_all(), s, date.today())
        if not text:
            return {"sent": 0, "message": "Nic na dziś ani w najbliższych dniach."}
        sent = await asyncio.to_thread(projects_service._push, text[0], text[1], "/", "projects-digest")
        return {"sent": sent, "title": text[0], "body": text[1]}

    return router
