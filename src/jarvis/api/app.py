from __future__ import annotations

import asyncio
import json
import os
import pathlib
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

from ..agent.digest_flow import handle_inbound_command, load_last_digest, send_morning_digest
from ..analytics import compare_offers, find_stale_applications, learn_from_skip, skill_gap_radar, source_bakeoff_stats
from ..config import ROOT, Settings
from ..db import Store
from ..dedupe import dedupe
from ..facts import Facts, Profile
from ..gmail import GmailClient
from ..interviews import evaluate_mock_answer, generate_mock_question, log_debrief
from ..llm import get_llm
from ..models import Job, SearchQuery
from ..notify import ConsoleNotifier, TelegramNotifier, verify_meta_signature
from ..policy import PolicyEngine
from ..scheduler import build_scheduler
from ..scoring import score_job, score_rules
from ..sources import AshbySource, GreenhouseSource, LeverSource, parse_alert_email
from ..triage import process_recruiter_email

WEB_DIR = pathlib.Path(__file__).resolve().parents[1] / "web"


def create_app(store: Store | None = None, settings: Settings | None = None) -> FastAPI:
    s = settings or Settings.load()
    db = store or Store(s.db_path)
    profile = Profile.load(s.profile_path)
    facts = Facts.load(s.facts_path)
    policy = PolicyEngine(db, profile)
    gmail = GmailClient()
    tg = TelegramNotifier()
    notifier = tg if (s.notifier == "telegram" and tg.configured()) else ConsoleNotifier()
    llm = get_llm(s, db)

    def handle_tg_cmd(text: str) -> str:
        shown, scores = load_last_digest(db, profile.hash)
        return handle_inbound_command(text, shown, scores, db, policy, notifier)

    def poll_gmail_cycle() -> int:
        if not gmail.token_path.exists():
            return 0
        seen = set(json.loads(db.kv_get("gmail_seen_ids") or "[]"))
        count = 0
        for msg in gmail.fetch_recent_messages(max_results=10):
            if msg["id"] in seen:
                continue
            seen.add(msg["id"])
            alerts = parse_alert_email(msg["sender"], msg["subject"], msg["body"])
            if alerts:
                for j in alerts:
                    db.upsert_job(j)
                    score_job(j, profile, db, llm=llm)
                count += len(alerts)
            elif any(k in (msg["subject"] + msg["body"]).lower() for k in ("interview", "shortlisted", "recruiter", "offer")):
                process_recruiter_email(msg["sender"], msg["subject"], msg["body"], db, policy, llm)
                count += 1
        db.kv_set("gmail_seen_ids", json.dumps(list(seen)[-200:]))
        return count

    def fetch_ats_sources() -> int:
        import yaml

        boards_file = ROOT / "config" / "boards.yaml"
        if not boards_file.exists():
            return 0
        cfg = yaml.safe_load(boards_file.read_text()) or {}
        q = SearchQuery()
        fetched: list[Job] = []
        for src in (
            GreenhouseSource(cfg.get("greenhouse", [])),
            LeverSource(cfg.get("lever", [])),
            AshbySource(cfg.get("ashby", [])),
        ):
            try:
                fetched.extend(src.fetch(q))
            except Exception:
                pass
        merged = dedupe(fetched)
        for j in merged:
            db.upsert_job(j)
            score_job(j, profile, db, llm=llm)
        return len(merged)

    def run_digest_cycle() -> int:
        try:
            poll_gmail_cycle()
        except Exception:
            pass
        try:
            fetch_ats_sources()
        except Exception:
            pass
        candidates = db.top_scored(limit=5, min_fit=45, unapplied_only=True)
        shown = send_morning_digest(candidates, notifier, limit=5, store=db)
        return len(shown)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if os.environ.get("JARVIS_DISABLE_BACKGROUND") == "1":
            yield
            return
        sched = build_scheduler(run_digest_cycle, poll_fn=poll_gmail_cycle)
        sched.start()
        stop_ev = asyncio.Event()

        async def tg_loop():
            while not stop_ev.is_set():
                try:
                    if tg.configured():
                        await asyncio.to_thread(tg.poll_once, db, handle_tg_cmd)
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(stop_ev.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    pass

        task = asyncio.create_task(tg_loop())
        try:
            yield
        finally:
            stop_ev.set()
            task.cancel()
            sched.shutdown(wait=False)

    app = FastAPI(
        title="Orbit — Career Mission Control",
        telemetry={"tracing": False, "logs": False, "metrics": False},
        lifespan=lifespan,
    )
    app.state.store = db
    app.state.settings = s
    app.state.profile = profile
    app.state.facts = facts
    app.state.policy = policy
    app.state.notifier = notifier

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (WEB_DIR / "dashboard.html").read_text()

    @app.get("/favicon.ico")
    def favicon():
        return PlainTextResponse((WEB_DIR / "orbit-icon.svg").read_text(), media_type="image/svg+xml")

    @app.get("/assets/orbit-icon.svg")
    def orbit_icon():
        return PlainTextResponse((WEB_DIR / "orbit-icon.svg").read_text(), media_type="image/svg+xml")

    @app.get("/assets/orbit-logo.svg")
    def orbit_logo():
        return PlainTextResponse((WEB_DIR / "orbit-logo.svg").read_text(), media_type="image/svg+xml")

    @app.get("/api/state")
    def state():
        jobs = [j.model_dump() | {"id": j.id} for j in db.list_jobs()]
        scores = {r["job_id"]: dict(r) for r in db.q("SELECT * FROM scores")}
        for j in jobs:
            j["score"] = scores.get(j["id"])
        apps = db.applications()
        real_apps = [a for a in apps if not a.get("dry_run") and a.get("status") != "dry_run"]
        dry_apps = [a for a in apps if a.get("dry_run") or a.get("status") == "dry_run"]
        return {
            "dry_run": db.dry_run,
            "killed": db.killed,
            "cost_today": round(db.cost_today(), 4),
            "apps_today": db.applications_today(),
            "min_fit_to_apply": policy.cfg.min_fit_to_apply,
            "real_applications_count": len(real_apps),
            "dry_run_count": len(dry_apps),
            "jobs": jobs,
            "applications": apps,
            "approvals": db.pending_approvals(),
            "threads": [dict(r) for r in db.q("SELECT * FROM threads ORDER BY received_at DESC LIMIT 50")],
            "interviews": [dict(r) for r in db.q("SELECT * FROM interviews ORDER BY starts_at")],
            "decisions": db.decisions(50, dedupe=True),
            "facts": facts.data,
            "integrations": {
                "gmail": gmail.status(),
                "telegram": {"configured": tg.configured()},
                "whatsapp": {"configured": bool(os.environ.get("WA_TOKEN"))},
                "llm": {"provider": s.llm_provider},
            },
        }

    @app.post("/api/digest/run")
    def trigger_digest():
        count = run_digest_cycle()
        return {"ok": True, "sent": count}

    @app.post("/api/gmail/poll")
    def trigger_gmail_poll():
        processed = poll_gmail_cycle()
        return {"ok": True, "processed": processed}

    @app.get("/api/analytics")
    def analytics():
        return {
            "sources": source_bakeoff_stats(db),
            "skill_gaps": skill_gap_radar(db, limit=8),
            "stale": find_stale_applications(db, days=7),
            "skip_patterns": json.loads(db.kv_get("skip_patterns") or "{}"),
        }

    @app.post("/api/offers/compare")
    async def offers_compare(request: Request):
        body = await request.json()
        return {"ranked": compare_offers(body.get("offers", []))}

    @app.post("/api/jobs/add")
    async def add_job(request: Request):
        body = await request.json()
        j = Job(
            title=body["title"],
            company=body["company"],
            location=body.get("location", "Bengaluru"),
            url=body.get("url", "https://example.com"),
            source=body.get("source", "manual"),
            salary_text=body.get("salary_text"),
            description=body.get("description", ""),
        )
        db.upsert_job(j)
        db.save_score(score_rules(j, profile))
        if body.get("applied", True) and not db.has_application(j.id):
            db.create_application(j.id, "B", "v3", j.source, dry_run=False, status=body.get("status", "applied"))
        return {"ok": True, "id": j.id}

    @app.post("/api/jobs/{job_id}/skip")
    async def skip_job(job_id: str, request: Request):
        body = await request.json() if await request.body() else {}
        j = db.get_job(job_id)
        if not j:
            raise HTTPException(404, "job not found")
        patterns = learn_from_skip(j.company, j.title, body.get("reason", "skipped"), db)
        db.log_decision("owner", "skip", job_id, "skipped", body.get("reason", "UI skip"))
        return {"ok": True, "patterns": patterns}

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

    @app.post("/api/mock/question")
    async def mock_question(request: Request):
        body = await request.json()
        return generate_mock_question(
            body.get("role", "Senior SDET"),
            body.get("category", "CI/CD & Flake Control"),
            body.get("company", ""),
            llm=llm,
        )

    @app.post("/api/mock/evaluate")
    async def mock_evaluate(request: Request):
        body = await request.json()
        return evaluate_mock_answer(
            body.get("role", "Senior SDET"),
            body.get("category", "CI/CD & Flake Control"),
            body.get("question", ""),
            body.get("answer", ""),
            llm=llm,
            store=db,
        )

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
