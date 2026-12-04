from __future__ import annotations

import asyncio
import json
import os
import pathlib

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

from ..config import Settings
from ..db import Store
from ..facts import Facts, Profile
from ..gmail import GmailClient
from ..interviews import log_debrief
from ..notify import ConsoleNotifier, verify_meta_signature
from ..policy import PolicyEngine

WEB_DIR = pathlib.Path(__file__).resolve().parents[1] / "web"


def create_app(store: Store | None = None, settings: Settings | None = None) -> FastAPI:
    s = settings or Settings.load()
    db = store or Store(s.db_path)
    profile = Profile.load(s.profile_path)
    facts = Facts.load(s.facts_path)
    policy = PolicyEngine(db, profile)
    gmail = GmailClient()
    notifier = ConsoleNotifier()

    app = FastAPI(title="Jarvis — Personal Job-Hunt Agent", telemetry={"tracing": False, "logs": False, "metrics": False})
    app.state.store = db
    app.state.settings = s
    app.state.profile = profile
    app.state.facts = facts
    app.state.policy = policy
    app.state.notifier = notifier

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (WEB_DIR / "dashboard.html").read_text()

    @app.get("/api/state")
    def state():
        jobs = [j.model_dump() | {"id": j.id} for j in db.list_jobs()]
        scores = {r["job_id"]: dict(r) for r in db.q("SELECT * FROM scores")}
        for j in jobs:
            j["score"] = scores.get(j["id"])
        return {
            "dry_run": db.dry_run,
            "killed": db.killed,
            "cost_today": round(db.cost_today(), 4),
            "apps_today": db.applications_today(),
            "jobs": jobs,
            "applications": db.applications(),
            "approvals": db.pending_approvals(),
            "threads": [dict(r) for r in db.q("SELECT * FROM threads ORDER BY received_at DESC LIMIT 50")],
            "interviews": [dict(r) for r in db.q("SELECT * FROM interviews ORDER BY starts_at")],
            "decisions": db.decisions(50),
            "facts": facts.data,
            "integrations": {
                "gmail": gmail.status(),
                "telegram": {"configured": bool(os.environ.get("TELEGRAM_BOT_TOKEN"))},
                "whatsapp": {"configured": bool(os.environ.get("WA_TOKEN"))},
                "llm": {"provider": s.llm_provider},
            },
        }

    @app.post("/api/kill")
    async def toggle_kill(request: Request):
        body = await request.json() if await request.body() else {}
        val = "1" if body.get("killed", not db.killed) else "0"
        db.kv_set("kill_switch", val)
        db.log_decision("owner", "kill_switch", "global", "activated" if val == "1" else "cleared", "Dashboard toggle")
        return {"killed": db.killed}

    @app.post("/api/dry-run")
    async def toggle_dry_run(request: Request):
        body = await request.json() if await request.body() else {}
        val = "1" if body.get("dry_run", not db.dry_run) else "0"
        db.kv_set("dry_run", val)
        db.log_decision("owner", "dry_run", "global", f"dry_run={val}", "Dashboard toggle")
        return {"dry_run": db.dry_run}

    @app.post("/api/applications/{app_id}/status")
    async def update_app_status(app_id: str, request: Request):
        body = await request.json()
        db.set_status(app_id, body["status"], body.get("detail", "dashboard"))
        return {"ok": True}

    @app.post("/api/approvals/{aid}/{action}")
    def resolve_approval(aid: str, action: str):
        if action not in ("approve", "reject"):
            raise HTTPException(400, "invalid action")
        ap = db.get_approval(aid)
        if not ap:
            raise HTTPException(404, "approval not found")
        db.resolve_approval(aid, "approved" if action == "approve" else "rejected")
        db.log_decision("owner", "approval", aid, action, ap["subject"])
        return {"ok": True, "status": action}

    @app.post("/api/interviews/{iid}/debrief")
    async def save_debrief(iid: str, request: Request):
        body = await request.json()
        log_debrief(iid, body.get("notes", ""), db)
        return {"ok": True}

    @app.get("/api/stream")
    async def stream():
        async def gen():
            last_id = 0
            while True:
                rows = db.q("SELECT * FROM decisions_log WHERE id > ? ORDER BY id ASC LIMIT 20", (last_id,))
                for r in rows:
                    last_id = r["id"]
                    yield f"data: {json.dumps(dict(r))}\n\n"
                await asyncio.sleep(1.0)
        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/webhooks/whatsapp")
    def wa_verify(request: Request):
        p = request.query_params
        if p.get("hub.mode") == "subscribe" and p.get("hub.verify_token") == os.environ.get("WA_VERIFY_TOKEN", ""):
            return PlainTextResponse(p.get("hub.challenge", ""))
        raise HTTPException(403, "verify failed")

    @app.post("/webhooks/whatsapp")
    async def wa_inbound(request: Request, x_hub_signature_256: str = Header(default="")):
        raw = await request.body()
        secret = os.environ.get("WA_APP_SECRET", "")
        if secret and not verify_meta_signature(secret, raw, x_hub_signature_256):
            raise HTTPException(403, "invalid signature")
        db.log_decision("whatsapp", "webhook", "inbound", "received", f"{len(raw)} bytes")
        return {"ok": True}

    return app


app = create_app()
