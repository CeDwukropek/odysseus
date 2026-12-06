import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from routes import server_panels_routes as panels


JOBS = [
    {"id": "a", "title": "Lab 3", "state": "running", "executor": "rtx", "created": 1, "started": 5, "prompt": "x" * 999},
    {"id": "b", "title": "Lab 4", "state": "queued", "created": 2, "queued": 9},
    {"id": "c", "title": "Lab 5", "state": "queued", "created": 3, "queued": 7},
    {"id": "d", "title": "Lab 1", "state": "error", "created": 0, "started": 1, "error": "e" * 500},
    {"id": "e", "title": "Szkic", "state": "draft", "created": 4},
]


def make_client(monkeypatch, handler, admin=True):
    for name in ("FRRR_BACKUP_TOKEN", "PC_POWER_TOKEN", "REPORT_QUEUE_TOKEN"):
        monkeypatch.setenv(name, "t")

    def fake_admin(request):
        if not admin:
            raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(panels, "require_admin", fake_admin)
    calls = []

    def recorder(request):
        calls.append((request.method, request.url.host, request.url.path))
        assert request.headers["authorization"] == "Bearer t"
        return handler(request)

    app = FastAPI()
    app.include_router(panels.setup_server_panels_routes(transport=httpx.MockTransport(recorder)))
    return TestClient(app), calls


def upstream(request, *, running_backup=False, queue_down=False):
    host, path = request.url.host, request.url.path
    if host == "pc-power" and path == "/status":
        return httpx.Response(200, json={"pc_up": True, "watts": 120.5})
    if host == "pc-power" and path == "/gpu":
        return httpx.Response(200, json={"up": True, "gpus": [{"util": 90}], "processes": []})
    if host == "pc-power" and request.method == "POST":
        return httpx.Response(202, json={"state": "running", "op": path.strip("/")})
    if host == "report-queue":
        if queue_down:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json=JOBS)
    if path == "/api":
        return httpx.Response(200, json={"running": running_backup, "runs": []})
    if path == "/run":
        return httpx.Response(409, json={"detail": "Kopia już trwa"})
    return httpx.Response(404)


def test_summarize_jobs_splits_running_queued_recent_and_drops_prompts():
    out = panels.summarize_jobs(JOBS)
    assert [j["id"] for j in out["running"]] == ["a"]
    assert [j["id"] for j in out["queued"]] == ["c", "b"]  # oldest in line first
    assert [j["id"] for j in out["recent"]] == ["d"]
    assert "prompt" not in out["running"][0]
    assert len(out["recent"][0]["error"]) == 300


def test_pc_state_merges_power_gpu_queue_and_backup(monkeypatch):
    client, _ = make_client(monkeypatch, lambda r: upstream(r, running_backup=True))
    body = client.get("/api/server-panels/pc").json()
    assert body["power"]["watts"] == 120.5
    assert body["gpu"]["gpus"][0]["util"] == 90
    assert body["queue"]["running"][0]["title"] == "Lab 3"
    assert body["backup_running"] is True


def test_one_upstream_down_does_not_blank_the_rest(monkeypatch):
    client, _ = make_client(monkeypatch, lambda r: upstream(r, queue_down=True))
    body = client.get("/api/server-panels/pc").json()
    assert "nie odpowiada" in body["queue"]["error"]
    assert body["power"]["pc_up"] is True


def test_missing_token_is_reported_without_calling(monkeypatch):
    client, calls = make_client(monkeypatch, upstream)
    monkeypatch.setenv("PC_POWER_TOKEN", "")
    body = client.get("/api/server-panels/backup").json()
    assert "Brak tokenu" in body["power"]["error"]
    assert ("GET", "pc-power", "/status") not in calls


def test_off_is_refused_while_a_job_runs_unless_forced(monkeypatch):
    client, calls = make_client(monkeypatch, upstream)
    r = client.post("/api/server-panels/pc/off")
    assert r.status_code == 409 and "przerwie" in r.json()["detail"]
    assert ("POST", "pc-power", "/off") not in calls
    assert client.post("/api/server-panels/pc/off?force=true").status_code == 200
    assert ("POST", "pc-power", "/off") in calls


def test_hold_is_bounded_and_forwarded(monkeypatch):
    seen = []

    def handler(request):
        if request.method == "POST":
            seen.append(request.content)
        return upstream(request)

    client, _ = make_client(monkeypatch, handler)
    assert client.post("/api/server-panels/pc/hold", json={"minutes": 500}).status_code == 422
    assert client.post("/api/server-panels/pc/hold", json={"minutes": 30}).status_code == 200
    assert seen == [b'{"minutes":30}']


def test_backup_run_conflict_passes_through(monkeypatch):
    client, _ = make_client(monkeypatch, upstream)
    r = client.post("/api/server-panels/backup/run")
    assert r.status_code == 409 and r.json()["detail"] == "Kopia już trwa"


@pytest.mark.parametrize("method,path", [("get", "/pc"), ("get", "/backup"), ("post", "/pc/on"), ("post", "/backup/run")])
def test_every_route_is_admin_only(monkeypatch, method, path):
    client, calls = make_client(monkeypatch, upstream, admin=False)
    assert getattr(client, method)("/api/server-panels" + path).status_code == 403
    assert calls == []
