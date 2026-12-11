"""Agent-run code must not see the container's secrets (tokens, admin password, API keys)."""
import asyncio
import shutil
import time

import pytest

from src import tool_execution
from src.agent_tools import subprocess_tools

SECRET = "PREVIEW_LINK_TOKEN"


@pytest.fixture(autouse=True)
def fake_secret(monkeypatch, tmp_path):
    monkeypatch.setenv(SECRET, "s3cr3t-value")
    monkeypatch.setenv("ODYSSEUS_ADMIN_PASSWORD", "hunter2")
    monkeypatch.setattr(tool_execution, "agent_cwd", lambda: str(tmp_path), raising=False)


def test_allowlist_keeps_basics_and_drops_secrets():
    env = tool_execution.agent_subprocess_env()
    assert "PATH" in env and env["TERM"] == "xterm-256color"
    assert SECRET not in env and "ODYSSEUS_ADMIN_PASSWORD" not in env


def _run(tool, code, session_id=None):
    ctx = {"subproc_env": tool_execution.agent_subprocess_env(), "session_id": session_id}
    return asyncio.run(tool.execute(code, ctx))


def test_python_tool_cannot_read_secrets():
    out = _run(subprocess_tools.PythonTool(), "import os; print(sorted(os.environ))")["output"]
    assert "PATH" in out and SECRET not in out and "ODYSSEUS_ADMIN_PASSWORD" not in out


def test_bash_tool_cannot_read_secrets():
    out = _run(subprocess_tools.BashTool(), "env; echo done")["output"]
    assert "done" in out and "s3cr3t-value" not in out and "hunter2" not in out


@pytest.mark.skipif(not shutil.which("tmux"), reason="tmux not installed")
def test_persistent_tmux_shell_cannot_read_secrets():
    sid = f"envtest{int(time.time())}"
    try:
        out = _run(subprocess_tools.BashTool(), "env; echo done", session_id=sid)["output"]
        assert "done" in out and "s3cr3t-value" not in out and "hunter2" not in out
    finally:
        asyncio.run(subprocess_tools._run_exec("tmux", "kill-session", "-t", subprocess_tools._tmux_session_name(sid)))


def test_background_job_env_is_scrubbed(monkeypatch, tmp_path):
    from src import bg_jobs

    seen = {}

    class FakeProc:
        pid = 1

    def fake_popen(argv, **kw):
        seen.update(kw)
        return FakeProc()

    monkeypatch.setattr(bg_jobs.subprocess, "Popen", fake_popen)
    try:
        bg_jobs.launch("echo hi", session_id="s1", cwd=str(tmp_path))
    except Exception:
        pass  # bookkeeping after Popen is not under test
    assert "env" in seen and SECRET not in seen["env"] and "PATH" in seen["env"]
