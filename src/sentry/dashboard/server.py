"""F31 — Live dashboard: FastAPI + one HTML page + SSE over the audit log.

The dashboard is a MONITOR, not a control panel: it tails audit/audit.jsonl
and the traces/ directory. Its one control is the big violet kill button,
which writes the STOP file (F24) — the same kill switch as the CLI.

It also hosts the optional F4 webhook receiver (POST /webhook): GitHub
deliveries are HMAC-verified and trigger the same review path watch mode
uses. With no WEBHOOK_SECRET in the environment the endpoint is disabled.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from ..config import load_config
from ..safety.audit import AuditLog
from ..safety.budget import Budget
from ..safety.killswitch import KillSwitch
from ..state import State

ROOT = Path.cwd()
CFG = load_config(ROOT)
INDEX = Path(__file__).with_name("index.html")

app = FastAPI(title="PR Sentry Dashboard")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX.read_text(encoding="utf-8")


@app.get("/api/state")
def state() -> JSONResponse:
    log = AuditLog(CFG.audit_file)
    tail = log.tail(30)
    st = State(CFG.state_file)
    budget = Budget(CFG.limits, st)
    kill = KillSwitch(CFG.stop_file)
    traces = []
    if CFG.traces_dir.exists():
        for f in sorted(CFG.traces_dir.glob("*.json"),
                        key=lambda p: p.stat().st_mtime, reverse=True)[:6]:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                traces.append({"run_id": d.get("run_id"), "pr": d.get("pr"),
                               "outcome": d.get("outcome"),
                               "labels": d.get("labels"),
                               "duration_s": d.get("duration_s")})
            except (json.JSONDecodeError, OSError):
                continue
    current = tail[-1] if tail else {}
    return JSONResponse({
        "repo": CFG.repo,
        "provider": CFG.provider,
        "dry_run": CFG.dry_run,
        "kill_triggered": kill.is_triggered(),
        "kill_source": kill.triggered_source(),
        "current_state": current.get("state", "IDLE"),
        "current_run": current.get("run", "-"),
        "audit_tail": tail,
        "budget": budget.meters(),
        "traces": traces,
    })


@app.get("/events")
async def events() -> StreamingResponse:
    async def stream():
        seen = 0
        while True:
            lines: list[str] = []
            if CFG.audit_file.exists():
                lines = [ln for ln in CFG.audit_file.read_text(
                    encoding="utf-8").splitlines() if ln.strip()]
            for ln in lines[seen:]:
                seen += 1
                yield f"data: {ln}\n\n"
            if seen == 0:
                yield ": connected\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/api/kill")
def kill() -> JSONResponse:
    CFG.stop_file.parent.mkdir(parents=True, exist_ok=True)
    CFG.stop_file.write_text("halted by operator (dashboard kill button)\n",
                             encoding="utf-8")
    AuditLog(CFG.audit_file).append("-", "IDLE", "operator", "kill_switch",
                                    {"via": "dashboard"}, verdict="halted",
                                    result="STOP file written from dashboard")
    return JSONResponse({"killed": True})


@app.post("/api/reset")
def reset() -> JSONResponse:
    for candidate in (CFG.stop_file, Path("STOP")):
        if candidate.exists():
            candidate.unlink()
    return JSONResponse({"reset": True})


# ---------------------------------------------------------------------------
# F4 — Webhook receiver (optional). GitHub POSTs pull_request events here;
# the HMAC signature is verified against WEBHOOK_SECRET, and a reviewable
# event queues the exact review path watch mode uses (F3 idempotency,
# F27 budget and the F24 kill switch all enforce themselves downstream).
# ---------------------------------------------------------------------------
REVIEWABLE_ACTIONS = ("opened", "synchronize", "reopened")


def _review_pr(number: int) -> None:
    """Run one live review for a webhook-triggered PR. Never raises:
    a webhook review must not be able to crash the dashboard process."""
    try:
        from ..controller import Controller
        from ..llm.provider import make_provider
        from ..tools.github import GitHub
        if not CFG.github_token or not CFG.repo:
            return
        github = GitHub(CFG.github_token, CFG.repo)
        Controller(CFG, make_provider(CFG.provider), github).run_live_pr(
            number, force=False)
    except Exception:
        return


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks) -> JSONResponse:
    secret = os.environ.get("WEBHOOK_SECRET", "")
    if not secret:
        return JSONResponse(
            {"error": "webhook disabled: WEBHOOK_SECRET is not set"},
            status_code=503)
    body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body,
                                    hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        return JSONResponse({"error": "bad signature"}, status_code=401)
    event = request.headers.get("X-GitHub-Event", "")
    if event == "ping":
        return JSONResponse({"pong": True})
    if event != "pull_request":
        return JSONResponse({"ignored": f"event '{event}' is not handled"})
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    action = payload.get("action")
    repo_name = (payload.get("repository") or {}).get("full_name", "")
    number = (payload.get("pull_request") or {}).get("number")
    if action not in REVIEWABLE_ACTIONS or repo_name != CFG.repo or not number:
        return JSONResponse(
            {"ignored": "not a reviewable pull_request event for the watched repo"})
    number = int(number)
    AuditLog(CFG.audit_file).append("-", "IDLE", "github", "webhook",
                                    {"event": event, "action": action,
                                     "pr": number, "repo": repo_name},
                                    verdict="allowed",
                                    result="review queued (background)")
    background.add_task(_review_pr, number)
    return JSONResponse({"accepted": True, "pr": number}, status_code=202)
