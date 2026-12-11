"""Serves browser-tool screenshots saved by src/tool_screenshots.py. Admin-only, like the MCP tools that
take them (other accounts get no MCP tools)."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from core.middleware import require_admin
from src import tool_screenshots


def setup_screenshot_routes():
    router = APIRouter(tags=["screenshots"])

    @router.get("/api/screenshots/{name}")
    async def screenshot(name: str, request: Request):
        require_admin(request)
        path = tool_screenshots.path_for(name)
        if path is None:
            raise HTTPException(404, "Nie ma takiego zrzutu")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    return router
