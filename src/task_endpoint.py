"""Shared resolver for background-task AI endpoints."""

import asyncio
import os
from urllib.parse import urlparse

import httpx

from src.endpoint_resolver import (
    resolve_endpoint,
    resolve_utility_fallback_candidates,
)
from src.llm_core import llm_call_async_with_fallback
from src.interactive_gate import wait_for_interactive_quiet


def resolve_task_endpoint(fallback_url=None, fallback_model=None, fallback_headers=None, owner=None):
    """Return (endpoint_url, model, headers) for background tasks.

    Reads task_endpoint_id / task_model from admin settings.
    Falls back to the provided values when the setting is empty or the
    endpoint cannot be resolved.
    """
    return resolve_endpoint("task", fallback_url, fallback_model, fallback_headers, owner=owner)


def resolve_task_candidates(
    fallback_url=None,
    fallback_model=None,
    fallback_headers=None,
    owner=None,
):
    """Return ordered background-task LLM candidates.

    Order:
    1. configured Background Tasks endpoint/model, or caller fallback
    2. Utility endpoint/model
    3. Default endpoint/model
    4. Utility fallback chain
    """
    candidates = []

    def _append(url, model, headers):
        if not url or not model:
            return
        key = (url, model)
        if any((u, m) == key for u, m, _ in candidates):
            return
        candidates.append((url, model, headers or {}))

    _append(*resolve_task_endpoint(fallback_url, fallback_model, fallback_headers, owner=owner))
    _append(*resolve_endpoint("utility", owner=owner))
    _append(*resolve_endpoint("default", owner=owner))
    for url, model, headers in resolve_utility_fallback_candidates(owner=owner):
        _append(url, model, headers)
    return candidates


EMAIL_MIN_TIMEOUT_S = 600


def resolve_email_candidates(owner=None):
    """Private email endpoint (email_endpoint_id / email_model) as the ONLY
    candidate, so mail content never falls back to a cloud model. [] when unset."""
    from src.settings import get_user_setting, load_settings
    if not (get_user_setting("email_endpoint_id", owner or "", load_settings().get("email_endpoint_id", "")) or "").strip():
        return []  # unset → resolve_endpoint would fall back to utility/default
    url, model, headers = resolve_endpoint("email", owner=owner)
    if not (url and model):
        raise RuntimeError("email_endpoint_id is set but unavailable; not falling back to other models")
    # pc-power tells these apart from chat, so /release never cuts a conversation
    return [(url, model, {**(headers or {}), "X-PC-Client": "email"})]


def _email_pc_power(owner=None):
    """(pc-power URL, auth headers) when the email model sits on the GPU PC behind pc-power, else None."""
    pp, token = os.getenv("PC_POWER_URL", ""), os.getenv("PC_POWER_TOKEN", "")
    cands = resolve_email_candidates(owner)
    if pp and token and cands and urlparse(cands[0][0]).hostname == urlparse(pp).hostname:
        return pp, {"Authorization": f"Bearer {token}"}
    return None


async def pc_model_down(url) -> bool:
    """True when `url` is the LM Studio proxy of pc-power and LM Studio is not up yet (the PC is off or
    booting), so the request will wait for a cold start. Any doubt (other host, no token, error) -> False."""
    pp, token = os.getenv("PC_POWER_URL", ""), os.getenv("PC_POWER_TOKEN", "")
    if not (pp and token and url) or urlparse(url).hostname != urlparse(pp).hostname:
        return False
    try:
        # /status takes ~4 s while the PC is off (pc-power waits out an SSH probe)
        async with httpx.AsyncClient(timeout=8) as client:
            st = (await client.get(f"{pp}/status", headers={"Authorization": f"Bearer {token}"})).json()
        return not st.get("lm_studio_up")
    except (httpx.HTTPError, ValueError):
        return False


async def wake_email_model(owner=None, progress_cb=None, wait_s=480):
    """Power the GPU PC on and wait for LM Studio, so manual runs and any schedule just work.
    Boot takes ~3 min, well under pc-power's 15 min idle auto-off, so no hold is needed."""
    pc = _email_pc_power(owner)
    if not pc:
        return
    pp, auth = pc
    async with httpx.AsyncClient(timeout=10) as client:
        for i in range(max(1, wait_s // 5)):
            st = (await client.get(f"{pp}/status", headers=auth)).json()
            if st.get("lm_studio_up"):
                return
            if i == 0:
                if progress_cb:
                    progress_cb("Waking the GPU PC for the email model…")
                if not st.get("pc_up"):
                    await client.post(f"{pp}/on", headers={**auth, "X-PC-Client": "email"})  # 409 = power job already running
            await asyncio.sleep(5)
    raise RuntimeError(f"GPU PC / LM Studio not up after {wait_s // 60} min; email model unavailable")


async def release_email_model(owner=None):
    """Tell pc-power we're done so a PC it powered on sleeps in ~1 min instead of 15."""
    pc = _email_pc_power(owner)
    if not pc:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(f"{pc[0]}/release", headers=pc[1])
    except httpx.HTTPError:
        pass  # worst case the PC idles out after the usual 15 min


async def task_llm_call_async(
    messages,
    *,
    fallback_url=None,
    fallback_model=None,
    fallback_headers=None,
    owner=None,
    email=False,
    **kwargs,
):
    """Call the shared background-task LLM candidate chain."""
    private = resolve_email_candidates(owner) if email else []
    candidates = private or resolve_task_candidates(
        fallback_url=fallback_url,
        fallback_model=fallback_model,
        fallback_headers=fallback_headers,
        owner=owner,
    )
    if not candidates:
        raise RuntimeError("No LLM endpoint available for background task")
    await wait_for_interactive_quiet("background task LLM")
    if private:
        # the private model may run on CPU: ~30 tok/s prompt, minutes per long mail
        kwargs["timeout"] = max(kwargs.get("timeout") or 0, EMAIL_MIN_TIMEOUT_S)
    kwargs.setdefault("workload", "background")
    return await llm_call_async_with_fallback(candidates, messages=messages, **kwargs)
