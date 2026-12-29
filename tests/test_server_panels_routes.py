import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from routes import server_panels_routes as panels


def make_client(monkeypatch, handler, admin=True):
    for name in ("FRRR_BACKUP_TOKEN", "PC_POWER_TOKEN", "SERVER_MONITOR_TOKEN"):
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


TRAINING = {"pid": 7, "name": "python.exe", "mem": None, "started": "2026-12-06T17:17:03Z", "cmdline": "python train.py"}


def upstream(request, *, running_backup=False, gpu_down=False, processes=(), hold_until=0):
    host, path = request.url.host, request.url.path
    if host == "pc-power" and path == "/status":
        return httpx.Response(200, json={"pc_up": True, "watts": 120.5, "hold_until": hold_until})
    if host == "pc-power" and path == "/gpu":
        if gpu_down:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"up": True, "gpus": [{"util": 90}], "processes": list(processes)})
    if host == "pc-power" and path == "/energy":
        return httpx.Response(200, json={"month_kwh": 6.25, "sessions": [], "calls": {}})
    if host == "pc-power" and request.method == "POST":
        return httpx.Response(202, json={"state": "running", "op": path.strip("/")})
    if path == "/api":
        return httpx.Response(200, json={"running": running_backup, "runs": []})
    if path == "/run":
        return httpx.Response(409, json={"detail": "Kopia już trwa"})
    return httpx.Response(404)


def test_busy_reason_covers_backup_gpu_work_and_holds():
    assert "kopia" in panels.busy_reason({}, {}, {"running": True})
    assert "python.exe" in panels.busy_reason({}, {"processes": [TRAINING]}, {})
    assert "trzymany" in panels.busy_reason({"hold_until": 200}, {"processes": []}, {}, now=100)
    assert panels.busy_reason({"hold_until": 50}, {"processes": []}, {"running": False}, now=100) is None
    assert panels.busy_reason({"error": "x"}, {"error": "x"}, {"error": "x"}) is None


def test_pc_state_merges_power_gpu_and_backup(monkeypatch):
    client, calls = make_client(monkeypatch, lambda r: upstream(r, running_backup=True, processes=[TRAINING]))
    body = client.get("/api/server-panels/pc").json()
    assert body["power"]["watts"] == 120.5
    assert body["gpu"]["processes"][0]["cmdline"] == "python train.py"
    assert body["backup_running"] is True
    assert body["energy"]["month_kwh"] == 6.25
    assert "queue" not in body


def test_power_on_from_the_window_is_tagged_for_energy_stats(monkeypatch):
    seen = []
    client, _ = make_client(monkeypatch, lambda r: (seen.append(r.headers.get("x-pc-client")), upstream(r))[1])
    assert client.post("/api/server-panels/pc/on").status_code == 200
    assert seen == ["panel"]


def test_slow_gpu_readout_does_not_blank_power(monkeypatch):
    client, _ = make_client(monkeypatch, lambda r: upstream(r, gpu_down=True))
    body = client.get("/api/server-panels/pc").json()
    assert "nie odpowiada" in body["gpu"]["error"]
    assert body["power"]["pc_up"] is True


def test_missing_token_is_reported_without_calling(monkeypatch):
    client, calls = make_client(monkeypatch, upstream)
    monkeypatch.setenv("PC_POWER_TOKEN", "")
    body = client.get("/api/server-panels/backup").json()
    assert "Brak tokenu" in body["power"]["error"]
    assert ("GET", "pc-power", "/status") not in calls


def test_off_is_refused_while_the_gpu_works_unless_forced(monkeypatch):
    client, calls = make_client(monkeypatch, lambda r: upstream(r, processes=[TRAINING]))
    r = client.post("/api/server-panels/pc/off")
    assert r.status_code == 409 and "przerwie" in r.json()["detail"]
    assert ("POST", "pc-power", "/off") not in calls
    assert client.post("/api/server-panels/pc/off?force=true").status_code == 200
    assert ("POST", "pc-power", "/off") in calls


def test_off_goes_through_when_the_pc_is_idle(monkeypatch):
    client, calls = make_client(monkeypatch, upstream)
    assert client.post("/api/server-panels/pc/off").status_code == 200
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


def test_server_monitor_is_relayed_and_its_warmup_reported(monkeypatch):
    snap = {"disk": {"pct": 54}, "alerts": []}
    client, calls = make_client(monkeypatch, lambda r: httpx.Response(200, json=snap))
    assert client.get("/api/server-panels/server").json() == snap
    assert calls == [("GET", "172.23.0.1", "/api")]
    client, _ = make_client(monkeypatch, lambda r: httpx.Response(503, json={"detail": "Pierwszy pomiar jeszcze trwa."}))
    r = client.get("/api/server-panels/server")
    assert r.status_code == 503 and r.json()["detail"] == "Pierwszy pomiar jeszcze trwa."


def test_server_history_is_relayed(monkeypatch):
    hist = {"total": 16, "points": [{"t": 1, "avail": 8, "cpu": 30.0}]}
    client, calls = make_client(monkeypatch, lambda r: httpx.Response(200, json=hist))
    assert client.get("/api/server-panels/server/history").json() == hist
    assert calls == [("GET", "172.23.0.1", "/api/history")]


def test_container_actions_and_views_are_relayed(monkeypatch):
    client, calls = make_client(monkeypatch, lambda r: httpx.Response(200, json={"ok": True}))
    base = "/api/server-panels/server/containers/"
    actions = ("start", "stop", "restart", "tunnel", "tunnel-off", "funnel", "funnel-off")
    for action in actions:
        assert client.post(f"{base}n8n-sandbox/{action}").status_code == 200
    for view in ("logs", "shot"):
        assert client.get(f"{base}n8n-sandbox/{view}").status_code == 200
    assert calls == [(m, "172.23.0.1", f"/api/containers/n8n-sandbox/{a}") for m, a in
                     (*(("POST", a) for a in actions), ("GET", "logs"), ("GET", "shot"))]
    calls.clear()
    assert client.post(f"{base}n8n-sandbox/rm").status_code == 404
    assert client.post(f"{base}-f/stop").status_code == 404
    assert client.post(f"{base}a%3Fb/stop").status_code == 404
    assert calls == []


def test_container_refusal_from_the_monitor_reaches_the_window(monkeypatch):
    client, _ = make_client(monkeypatch, lambda r: httpx.Response(409, json={"detail": "nie da się"}))
    r = client.post("/api/server-panels/server/containers/odysseus-odysseus-1/stop")
    assert r.status_code == 409 and r.json()["detail"] == "nie da się"


@pytest.mark.parametrize("method,action", [("post", "stop"), ("post", "restart"), ("post", "tunnel"), ("post", "funnel"), ("get", "logs"), ("get", "shot")])
def test_the_agent_cannot_touch_containers(monkeypatch, method, action):
    client, calls = make_client(monkeypatch, upstream)  # require_admin passes, as it does for the internal token
    r = getattr(client, method)(f"/api/server-panels/server/containers/a/{action}",
                                headers={panels.INTERNAL_TOOL_HEADER: "x"})
    assert r.status_code == 403 and calls == []


@pytest.mark.parametrize("method,path", [("get", "/pc"), ("get", "/backup"), ("get", "/server"), ("get", "/server/history"), ("post", "/pc/on"), ("post", "/backup/run"),
                                         ("post", "/server/containers/a/stop"), ("get", "/server/containers/a/logs")])
def test_every_route_is_admin_only(monkeypatch, method, path):
    client, calls = make_client(monkeypatch, upstream, admin=False)
    assert getattr(client, method)("/api/server-panels" + path).status_code == 403
    assert calls == []


def test_vault_plans_are_listed_and_only_a_person_decides(monkeypatch, tmp_path):
    from src import vault
    root, plans = tmp_path / "v", tmp_path / "plans"
    (root / "Inbox").mkdir(parents=True)
    (root / "Inbox" / "a.md").write_text("x")
    monkeypatch.setattr(vault, "VAULT_ROOT", str(root))
    monkeypatch.setattr(vault, "_plans_dir", lambda: str(plans))
    plan = vault.propose([{"from": "Inbox/a.md", "to": "Nauka/a.md"}], "test")
    client, _ = make_client(monkeypatch, upstream)
    assert client.get("/api/server-panels/vault").json()["plans"][0]["id"] == plan["id"]
    assert client.post(f"/api/server-panels/vault/{plan['id']}/maybe").status_code == 404
    r = client.post(f"/api/server-panels/vault/{plan['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "applied" and (root / "Nauka" / "a.md").exists()
    assert client.post(f"/api/server-panels/vault/{plan['id']}/reject").status_code == 409  # already decided
    denied, _ = make_client(monkeypatch, upstream, admin=False)
    assert denied.get("/api/server-panels/vault").status_code == 403
