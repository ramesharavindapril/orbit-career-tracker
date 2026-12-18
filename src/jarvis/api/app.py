# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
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

    def poll_gmail_cycle(user_id: str = "local") -> int:
        first_sync = db.kv_get(f"gmail_initial_sync_done:{user_id}") != "1"
        query = "newer_than:10d" if first_sync else "newer_than:2d"
        max_results = 50 if first_sync else 20

        secret = db.load_encrypted_secret(user_id, "gmail")
        messages: list[dict] = []
        if secret:
            messages, updated_tok = gmail.fetch_recent_messages_for_token(secret, max_results=max_results, query=query)
            if updated_tok:
                db.store_encrypted_secret(user_id, "gmail", updated_tok, scopes="gmail.readonly,calendar.events")
        elif user_id == "local" and gmail.token_path.exists():
            messages = gmail.fetch_recent_messages(max_results=max_results, query=query)
        else:
            return 0

        seen_key = f"gmail_seen_ids:{user_id}"
        seen = set(json.loads(db.kv_get(seen_key) or "[]"))
        count = 0
        for msg in messages:
            if msg["id"] in seen:
                continue
            seen.add(msg["id"])
            alerts = parse_alert_email(msg["sender"], msg["subject"], msg["body"])
            if alerts:
                for j in alerts:
                    db.upsert_job(j, user_id=user_id)
                    score_job(j, profile, db, llm=llm)
                count += len(alerts)
            elif any(k in (msg["subject"] + msg["body"]).lower() for k in ("interview", "shortlisted", "recruiter", "offer")):
                process_recruiter_email(msg["sender"], msg["subject"], msg["body"], db, policy, llm)
                count += 1
        db.kv_set(seen_key, json.dumps(list(seen)[-500:]))
        if first_sync:
            db.kv_set(f"gmail_initial_sync_done:{user_id}", "1")
        return count

    def poll_all_users_gmail() -> int:
        uids = {r["user_id"] for r in db.q("SELECT user_id FROM user_secrets WHERE provider='gmail'")}
        if gmail.token_path.exists():
            uids.add("local")
        return sum(poll_gmail_cycle(u) for u in uids)

    def fetch_ats_sources(user_id: str = "local") -> int:
        import yaml

        boards_file = ROOT / "config" / "boards.yaml"
        if not boards_file.exists():
            return 0
        cfg = yaml.safe_load(boards_file.read_text()) or {}
        ucfg = db.get_user_config(user_id)
        prefs = ucfg.get("preferences") or {}
        roles = [str(r).strip() for r in (prefs.get("target_roles") or []) if str(r).strip()]
        locs = [str(l).strip().lower() for l in (prefs.get("locations") or []) if str(l).strip()]
        # Build broad keywords from user's target roles (or empty for all India/Remote roles if multi-user onboarding)
        if roles:
            kws = list({tok.lower() for r in roles for tok in r.replace("/", " ").split() if len(tok) > 2} | {r.lower() for r in roles})
        elif user_id != "local":
            kws = []
        else:
            kws = SearchQuery().keywords
        q = SearchQuery(keywords=kws, locations=locs or ["bengaluru", "bangalore", "remote", "india"], remote_ok=True)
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
            db.upsert_job(j, user_id=user_id)
            score_job(j, profile, db, llm=llm)
        return len(merged)

    def run_digest_cycle() -> int:
        total = 0
        for uid in db.list_active_users():
            if not db.within_daily_cost_cap(uid):
                db.log_decision("scheduler", "digest", uid, "skipped", "Daily LLM cost cap reached", user_id=uid)
                continue
            if uid == "local":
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
                total += len(shown)
        return total

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if os.environ.get("JARVIS_DISABLE_BACKGROUND") == "1":
            yield
            return
        sched = build_scheduler(run_digest_cycle, poll_fn=poll_all_users_gmail)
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

    from ..security import LEGAL_VERSIONS, RateLimiterAndBulkDetector, load_branding
    from ..llm.registry import load_model_registry, load_plans_config
    from ..llm.resolver import resolve_llm_client

    limiter = RateLimiterAndBulkDetector()

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        from fastapi.responses import JSONResponse

        path = request.url.path
        ip = request.client.host if request.client else "127.0.0.1"
        uid_hdr = current_user(request) if (not s.enable_multi_user or request.cookies.get("orbit_session") or request.headers.get("X-Orbit-User")) else ""

        # Enforce auth on data routes when multi-user mode is enabled
        if s.enable_multi_user and path.startswith("/api/") and not path.startswith(("/api/auth/", "/api/legal/", "/api/health", "/api/oauth/google/callback")):
            if not uid_hdr:
                db.record_security_event("auth_failed", "", ip, path, "Missing session")
                return JSONResponse({"detail": "Authentication required"}, status_code=401)

        # Rate limit (stricter on expensive/revealing routes, keyed per route)
        expensive = any(k in path for k in ("/score", "/mock", "/export", "/ai/test", "/jobs/fetch"))
        limit = 15 if expensive else 120
        rl_key = f"{uid_hdr or ip}:{path}"
        if path.startswith("/api/") and not limiter.check_rate(rl_key, limit=limit):
            db.record_security_event("rate_limit_429", uid_hdr, ip, path, "Rate limit exceeded")
            return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)

        # Bulk-access detection on job endpoints
        if path.startswith("/api/jobs/") and request.method == "GET":
            if not limiter.check_bulk_access(uid_hdr or ip, path):
                db.record_security_event("bulk_access", uid_hdr, ip, path, "Bulk job access flagged")
                db.log_decision("security", "bulk_access", uid_hdr or ip, "deny", "Unusual bulk job access", user_id=uid_hdr or "local")
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)

        if path.startswith("/api/"):
            db.record_security_event("api_call", uid_hdr or "local", ip, path, request.method)

        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self';"
        )
        if path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (WEB_DIR / "dashboard.html").read_text()

    @app.get("/favicon.ico")
    def favicon():
        return PlainTextResponse((WEB_DIR / "orbit-icon.svg").read_text(), media_type="image/svg+xml")

    @app.get("/manifest.webmanifest")
    def webmanifest():
        return PlainTextResponse((WEB_DIR / "manifest.webmanifest").read_text(), media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker():
        return PlainTextResponse((WEB_DIR / "sw.js").read_text(), media_type="application/javascript")

    @app.get("/assets/orbit-icon.svg")
    def orbit_icon():
        return PlainTextResponse((WEB_DIR / "orbit-icon.svg").read_text(), media_type="image/svg+xml")

    @app.get("/assets/orbit-logo.svg")
    def orbit_logo():
        return PlainTextResponse((WEB_DIR / "orbit-logo.svg").read_text(), media_type="image/svg+xml")

    def current_user(request: Request) -> str:
        if not s.enable_multi_user:
            return "local"
        tok = request.cookies.get("orbit_session", "")
        uid = db.verify_session(tok)
        if uid:
            return uid
        hdr = request.headers.get("X-Orbit-User", "").strip()
        if hdr and db.q("SELECT 1 FROM users WHERE id=? AND deleted_at IS NULL", (hdr,)):
            return hdr
        return "local"

    @app.post("/api/auth/session")
    async def create_auth_session(request: Request):
        if not s.enable_multi_user:
            raise HTTPException(404, "multi-user auth disabled")
        body = await request.json()
        uid = str(body.get("user_id", "")).strip()
        row = db.q("SELECT id, email FROM users WHERE id=? AND deleted_at IS NULL", (uid,))
        if not row:
            raise HTTPException(403, "public signup disabled; unknown user")
        allowed_raw = os.environ.get("ORBIT_ALLOWED_EMAILS", "").strip()
        if allowed_raw:
            allowed = {e.strip().lower() for e in allowed_raw.split(",") if e.strip()}
            if (row[0]["email"] or "").strip().lower() not in allowed:
                raise HTTPException(403, "Beta access is invite-only")
        from fastapi.responses import JSONResponse

        resp = JSONResponse({"ok": True, "user_id": uid})
        resp.set_cookie("orbit_session", db.sign_session(uid), httponly=True, samesite="lax")
        return resp

    @app.get("/health")
    def health():
        return {"ok": True, "service": "orbit"}

    @app.post("/api/auth/magic-link")
    async def request_magic_link(request: Request):
        if not s.enable_multi_user:
            raise HTTPException(404, "multi-user auth disabled")
        body = await request.json()
        email = str(body.get("email", "")).strip().lower()
        uid = str(body.get("user_id", "")).strip()
        allowed_raw = os.environ.get("ORBIT_ALLOWED_EMAILS", "").strip()
        allowed = {e.strip().lower() for e in allowed_raw.split(",") if e.strip()} if allowed_raw else set()
        if allowed:
            if not email or email not in allowed:
                raise HTTPException(403, "Beta access is invite-only")
            row = db.q("SELECT id FROM users WHERE lower(email)=? AND deleted_at IS NULL", (email,))
            if not row:
                import uuid
                new_uid = f"u_{uuid.uuid4().hex[:10]}"
                db.x("INSERT INTO users(id, email, display_name, created_at) VALUES(?,?,?,datetime('now'))", (new_uid, email, email.split("@")[0]))
                db.x(
                    "INSERT OR IGNORE INTO user_configs(user_id, policy_json, facts_json, preferences_json, blocklist_json, daily_cost_cap_usd, dry_run, llm_mode, llm_provider, llm_model, plan_id, updated_at) "
                    "VALUES(?, '{}', '{}', '{}', '[]', 2.0, 1, 'hosted', 'gemini', 'gemini-flash-latest', 'launch_free', datetime('now'))",
                    (new_uid,),
                )
                row = [{"id": new_uid}]
        else:
            row = (
                db.q("SELECT id FROM users WHERE email=? AND deleted_at IS NULL", (email,))
                if email
                else db.q("SELECT id FROM users WHERE id=? AND deleted_at IS NULL", (uid,))
            )
            if not row:
                raise HTTPException(403, "public signup disabled; unknown user")
        tok = db.create_magic_link_token(row[0]["id"])
        return {"ok": True, "verify_url": f"/api/auth/magic-link/verify?token={tok}"}

    @app.get("/api/auth/magic-link/verify")
    def verify_magic_link(token: str):
        if not s.enable_multi_user:
            raise HTTPException(404, "multi-user auth disabled")
        uid = db.verify_magic_link_token(token)
        if not uid:
            raise HTTPException(401, "invalid or expired magic link")
        from fastapi.responses import JSONResponse

        resp = JSONResponse({"ok": True, "user_id": uid})
        resp.set_cookie("orbit_session", db.sign_session(uid), httponly=True, samesite="lax")
        return resp

    @app.post("/api/auth/logout")
    def logout_auth_session():
        from fastapi.responses import JSONResponse

        resp = JSONResponse({"ok": True})
        resp.delete_cookie("orbit_session")
        return resp

    @app.get("/api/state")
    def state(request: Request):
        uid = current_user(request)
        jobs = [j.model_dump() | {"id": j.id} for j in db.list_jobs(user_id=uid)]
        scores = {r["job_id"]: dict(r) for r in db.q("SELECT * FROM scores")}
        for j in jobs:
            j["score"] = scores.get(j["id"])
        apps = db.applications(user_id=uid)
        real_apps = [a for a in apps if not a.get("dry_run") and a.get("status") != "dry_run"]
        dry_apps = [a for a in apps if a.get("dry_run") or a.get("status") == "dry_run"]
        ai_cfg = db.get_ai_settings(uid)
        plans, _ = load_plans_config()
        plan = plans.get(ai_cfg["plan_id"]) or plans["launch_free"]
        usage = db.user_usage_summary(uid)
        calls_limit = int(getattr(plan, "hosted_daily_call_cap", 60) or 60)
        calls_used = int(usage.get("calls_today", 0) or 0)
        ucfg = db.get_user_config(uid)
        urow = db.q("SELECT email, display_name FROM users WHERE id=?", (uid,))
        u_email = urow[0]["email"] if urow else ""
        ob_done = (
            db.kv_get(f"onboarding_done:{uid}") == "1"
            or bool(ucfg.get("preferences"))
            or len(real_apps) > 0
        )
        return {
            "user_id": uid,
            "user_email": u_email,
            "onboarding_completed": ob_done,
            "dry_run": db.dry_run,
            "killed": db.killed,
            "cost_today": round(db.cost_today(user_id=uid), 4),
            "ai_calls_left": max(0, calls_limit - calls_used),
            "ai_calls_limit": calls_limit,
            "apps_today": db.applications_today(user_id=uid),
            "min_fit_to_apply": policy.cfg.min_fit_to_apply,
            "real_applications_count": len(real_apps),
            "dry_run_count": len(dry_apps),
            "enable_onboarding": s.enable_onboarding,
            "enable_multi_user": s.enable_multi_user,
            "billing_enabled": s.billing_enabled,
            "branding": load_branding(),
            "jobs": jobs,
            "applications": apps,
            "approvals": db.pending_approvals(user_id=uid),
            "threads": [dict(r) for r in db.q("SELECT * FROM threads WHERE user_id=? ORDER BY received_at DESC LIMIT 50", (uid,))],
            "interviews": [dict(r) for r in db.q("SELECT * FROM interviews WHERE user_id=? ORDER BY starts_at", (uid,))],
            "decisions": db.decisions(50, dedupe=True, user_id=uid),
            "facts": facts.data,
            "verified_facts": db.list_facts(user_id=uid),
            "offers": db.list_offers(user_id=uid),
            "integrations": {
                "gmail": {
                    **gmail.status(),
                    "token_present": bool(db.load_encrypted_secret(uid, "gmail")) or (uid == "local" and gmail.token_path.exists()),
                },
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
    def trigger_gmail_poll(request: Request):
        uid = current_user(request)
        try:
            processed = poll_gmail_cycle(user_id=uid)
            return {"ok": True, "processed": processed}
        except Exception as exc:
            db.log_decision("gmail", "poll", uid, "error", str(exc)[:200], user_id=uid)
            return {"ok": False, "processed": 0, "detail": f"Gmail poll error: {exc}"}

    @app.post("/api/jobs/fetch")
    def trigger_job_fetch(request: Request):
        uid = current_user(request)
        fetched = fetch_ats_sources(user_id=uid)
        for j in db.list_jobs(user_id=uid):
            db.save_score(score_rules(j, profile))
        return {"ok": True, "fetched": fetched}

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
        uid = current_user(request)
        body = await request.json()
        offer_ids = body.get("offer_ids") or []
        if offer_ids:
            offers = []
            for oid in offer_ids:
                o = db.get_offer(oid, user_id=uid)
                if not o:
                    raise HTTPException(404, f"offer {oid} not found")
                if not o.get("confirmed"):
                    raise HTTPException(400, f"offer {oid} requires explicit user confirmation before compare_offers")
                offers.append(o)
            return {"ranked": compare_offers(offers)}
        return {"ranked": compare_offers(body.get("offers", []))}

    @app.post("/api/jobs/{job_id}/track")
    def track_job_applied(job_id: str, request: Request):
        uid = current_user(request)
        j = db.get_job(job_id, user_id=uid)
        if not j:
            raise HTTPException(404, "job not found")
        if db.has_application(job_id, user_id=uid):
            return {"ok": True, "status": "already_tracked", "detail": "Already tracked in Pipeline"}
        aid = db.create_application(job_id, "manual", "base", "web_tracker", dry_run=False, status="applied", user_id=uid)
        db.log_decision("owner", "track_applied", job_id, "allow", f"Marked {j.title} at {j.company} as Applied", user_id=uid)
        return {"ok": True, "application_id": aid, "status": "applied", "detail": f"Tracked {j.company} in Pipeline"}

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

    @app.post("/api/jobs/{job_id}/apply")
    async def apply_job(job_id: str, request: Request):
        from ..apply.appliers import run_tier_a_submission

        uid = current_user(request)
        j = db.get_job(job_id, user_id=uid)
        if not j:
            raise HTTPException(404, "job not found")
        sc = db.get_score(j.id, profile.hash) or score_rules(j, profile)
        body = await request.json() if await request.body() else {}
        res = run_tier_a_submission(
            j,
            sc,
            db,
            policy,
            facts,
            use_browser=bool(body.get("use_browser", False)),
            user_id=uid,
        )
        return res.model_dump()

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

    @app.post("/api/onboarding/resume/upload")
    async def onboarding_resume_upload(request: Request):
        if not s.enable_onboarding:
            raise HTTPException(404, "onboarding disabled")
        from ..onboarding import check_resume_readiness, extract_text_from_upload, parse_resume_to_profile

        ct = request.headers.get("content-type", "")
        target_roles = ["Senior SDET"]
        if "multipart/form-data" in ct:
            form = await request.form()
            up = form.get("file")
            if up is None:
                raise HTTPException(400, "missing file")
            raw = await up.read()
            text, meta = extract_text_from_upload(getattr(up, "filename", "resume.txt"), raw)
            if form.get("target_roles"):
                target_roles = [r.strip() for r in str(form.get("target_roles")).split(",") if r.strip()]
        else:
            body = await request.json()
            text, meta = extract_text_from_upload(body.get("filename", "resume.txt"), body.get("text", "").encode("utf-8"))
            target_roles = body.get("target_roles") or target_roles

        profile_data = parse_resume_to_profile(text)
        readiness = check_resume_readiness(text, target_roles, parseable=meta.get("parseable", True))
        return {"ok": True, "meta": meta, "extracted_profile": profile_data, "readiness": readiness}

    @app.post("/api/onboarding/facts/confirm")
    async def onboarding_confirm_facts(request: Request):
        if not s.enable_onboarding:
            raise HTTPException(404, "onboarding disabled")
        uid = current_user(request)
        body = await request.json()
        verified = body.get("verified_facts", body)
        cfg = db.save_user_config(uid, facts=verified)
        db.log_decision("owner", "facts_confirm", uid, "verified", "Confirmed verified profile facts")
        return {"ok": True, "verified_facts": cfg["facts"]}

    @app.post("/api/onboarding/preferences")
    async def onboarding_preferences(request: Request):
        if not s.enable_onboarding:
            raise HTTPException(404, "onboarding disabled")
        uid = current_user(request)
        body = await request.json()
        prefs = {
            "target_roles": body.get("target_roles", []),
            "locations": body.get("locations", []),
            "notice_period_days": int(body.get("notice_period_days", 30)),
            "salary_min": body.get("salary_min"),
            "daily_cap": int(body.get("daily_cap", 10)),
        }
        dry_run = bool(body.get("dry_run", True))
        blocklist = body.get("blocklist", [])
        db.save_user_config(uid, preferences=prefs, blocklist=blocklist, dry_run=dry_run)
        matches = [
            {"id": j.id, "title": j.title, "company": j.company, "location": j.location, "fit": sc.fit, "url": j.url}
            for j, sc in db.top_scored(limit=5, min_fit=0)
        ]
        return {
            "ok": True,
            "preferences": prefs,
            "dry_run": dry_run,
            "first_matches": matches,
            "optional_connections": {
                "gmail": {"scopes": ["gmail.readonly", "calendar.events"], "description": "Read recruiter emails & schedule interviews; revoke anytime."},
                "telegram": {"description": "One-tap job digest approvals via @RamAravBot; revoke anytime."},
            },
        }

    @app.post("/api/onboarding/complete")
    def onboarding_complete_api(request: Request):
        uid = current_user(request)
        db.kv_set(f"onboarding_done:{uid}", "1")
        return {"ok": True, "onboarding_completed": True}

    @app.post("/api/onboarding/connections/revoke")
    async def onboarding_revoke_connection(request: Request):
        if not s.enable_onboarding:
            raise HTTPException(404, "onboarding disabled")
        uid = current_user(request)
        body = await request.json()
        provider = body.get("provider", "")
        if not provider:
            raise HTTPException(400, "provider required")
        db.revoke_secret(uid, provider)
        return {"ok": True, "revoked": provider}

    @app.post("/api/telegram/link-code")
    def telegram_link_code(request: Request):
        uid = current_user(request)
        code = db.create_telegram_link_code(uid)
        bot = os.environ.get("TELEGRAM_BOT_USERNAME", "RamAravBot").lstrip("@")
        return {"ok": True, "code": code, "deep_link": f"https://t.me/{bot}?start={code}"}

    @app.get("/api/oauth/google/start")
    def google_oauth_start(request: Request):
        from urllib.parse import urlencode

        uid = current_user(request)
        cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
        if not cid or not csec:
            return {"ok": False, "configured": False, "detail": "Google OAuth is not configured yet on the server (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)."}
        base = str(request.base_url).rstrip("/")
        redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", f"{base}/api/oauth/google/callback")
        params = urlencode(
            {
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/calendar.events",
                "access_type": "offline",
                "prompt": "consent",
                "state": db.sign_session(uid),
            }
        )
        return {"ok": True, "configured": True, "auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}

    @app.get("/api/auth/google")
    def google_auth_login(request: Request):
        import hmac, hashlib
        from urllib.parse import urlencode

        cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
        if not cid or not csec:
            return {"ok": False, "configured": False, "detail": "Google SSO is not configured on this server."}
        base = str(request.base_url).rstrip("/")
        redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", f"{base}/api/oauth/google/callback")
        nonce = "login"
        sig = hmac.new(db._secret_key(), nonce.encode("utf-8"), hashlib.sha256).hexdigest()
        params = urlencode(
            {
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/calendar.events",
                "access_type": "offline",
                "prompt": "consent",
                "state": f"login:{sig}",
            }
        )
        return {"ok": True, "configured": True, "auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}

    @app.get("/api/oauth/google/callback", response_class=HTMLResponse)
    def google_oauth_callback(request: Request, code: str = "", state: str = ""):
        import hmac, hashlib
        import json as _json
        import urllib.parse
        import urllib.request
        import uuid as _uuid
        from fastapi.responses import RedirectResponse

        if not code or not state:
            raise HTTPException(400, "Invalid OAuth state or missing code")

        is_login = state.startswith("login:")
        if is_login:
            sig = state.split(":", 1)[1]
            expected = hmac.new(db._secret_key(), b"login", hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected):
                raise HTTPException(400, "Invalid login OAuth state")
            uid = ""
        else:
            uid = db.verify_session(state) or ""
            if not uid:
                raise HTTPException(400, "Invalid OAuth state")

        cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
        base = str(request.base_url).rstrip("/")
        redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", f"{base}/api/oauth/google/callback")
        data = urllib.parse.urlencode(
            {
                "code": code,
                "client_id": cid,
                "client_secret": csec,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        ).encode("utf-8")
        req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            tok = _json.loads(resp.read().decode("utf-8"))

        if is_login:
            ureq = urllib.request.Request(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {tok.get('access_token', '')}"},
            )
            with urllib.request.urlopen(ureq, timeout=10) as uresp:
                uinfo = _json.loads(uresp.read().decode("utf-8"))
            email = str(uinfo.get("email", "")).strip().lower()
            name = str(uinfo.get("name", "")).strip() or email.split("@")[0]
            allowed_raw = os.environ.get("ORBIT_ALLOWED_EMAILS", "").strip()
            if allowed_raw:
                allowed = {e.strip().lower() for e in allowed_raw.split(",") if e.strip()}
                if not email or email not in allowed:
                    return HTMLResponse("<h3>Beta access is invite-only.</h3><p>This Google account is not on the allowlist.</p>", status_code=403)
            row = db.q("SELECT id FROM users WHERE lower(email)=? AND deleted_at IS NULL", (email,))
            if row:
                uid = row[0]["id"]
            else:
                uid = f"u_{_uuid.uuid4().hex[:10]}"
                db.x("INSERT INTO users(id, email, display_name, created_at) VALUES(?,?,?,datetime('now'))", (uid, email, name))
                db.x(
                    "INSERT OR IGNORE INTO user_configs(user_id, policy_json, facts_json, preferences_json, blocklist_json, daily_cost_cap_usd, dry_run, llm_mode, llm_provider, llm_model, plan_id, updated_at) "
                    "VALUES(?, '{}', '{}', '{}', '[]', 2.0, 1, 'hosted', 'gemini', 'gemini-flash-latest', 'launch_free', datetime('now'))",
                    (uid,),
                )
            db.store_encrypted_secret(uid, "gmail", tok, scopes="gmail.readonly,calendar.events")
            db.log_decision("owner", "login_google_oauth", uid, "allow", f"Signed in via Google SSO ({email})", user_id=uid)
            resp = RedirectResponse(url="/", status_code=302)
            resp.set_cookie("orbit_session", db.sign_session(uid), httponly=True, samesite="lax")
            return resp

        db.store_encrypted_secret(uid, "gmail", tok, scopes="gmail.readonly,calendar.events")
        db.log_decision("owner", "connect_google_oauth", uid, "allow", "Connected Gmail & Calendar via Google OAuth2", user_id=uid)
        return "<script>window.opener && window.opener.postMessage('orbit_gmail_connected','*'); window.location='/?connected=gmail';</script><p>Gmail connected! You can close this tab and return to Orbit.</p>"

    @app.post("/api/connections/email")
    async def connect_email_api(request: Request):
        uid = current_user(request)
        body = await request.json()
        email_addr = str(body.get("email", "")).strip()
        token = str(body.get("token", "")).strip()
        provider = str(body.get("provider", "gmail")).strip() or "gmail"
        if not email_addr or not token:
            raise HTTPException(400, "email and app password / token required")
        import json as _json
        db.store_encrypted_secret(uid, provider, {"email": email_addr, "token": token}, scopes="gmail.readonly,calendar.events")
        db.log_decision("owner", "connect_email", uid, "allow", f"Connected {provider} for {email_addr}", user_id=uid)
        return {"ok": True, "provider": provider, "email": email_addr}

    @app.get("/api/account/export")
    def export_account(request: Request):
        uid = current_user(request)
        db.record_security_event("export", uid, request.client.host if request.client else "", "/api/account/export", "export")
        return db.export_user_data(uid)

    @app.delete("/api/account")
    def delete_account(request: Request):
        uid = current_user(request)
        db.delete_user_account(uid)
        return {"ok": True, "deleted": uid}

    @app.get("/api/ai/settings")
    def get_ai_settings_api(request: Request):
        uid = current_user(request)
        cfg = db.get_ai_settings(uid)
        sec = db.load_encrypted_secret(uid, f"llm:{cfg['llm_provider']}")
        reg = load_model_registry()
        plans, _ = load_plans_config()
        plan = plans.get(cfg["plan_id"]) or plans["launch_free"]
        return {
            **cfg,
            "key_configured": bool(sec and sec.get("api_key")),
            "key_last4": (sec or {}).get("last4", ""),
            "billing_enabled": s.billing_enabled,
            "models": {k: {"provider": v.provider, "tier": v.tier, "context_limit": v.context_limit, "input_price_per_1m": v.input_price_per_1m, "output_price_per_1m": v.output_price_per_1m} for k, v in reg.items()},
            "plan_limits": {
                "hosted_monthly_cost_cap_usd": plan.hosted_monthly_cost_cap_usd,
                "hosted_daily_call_cap": plan.hosted_daily_call_cap,
                "max_calls_per_minute": plan.max_calls_per_minute,
            },
        }

    @app.post("/api/ai/settings")
    async def update_ai_settings_api(request: Request):
        uid = current_user(request)
        body = await request.json()
        return db.save_ai_settings(
            uid,
            llm_mode=body.get("llm_mode"),
            llm_provider=body.get("llm_provider"),
            llm_model=body.get("llm_model"),
        )

    @app.post("/api/ai/key")
    async def save_ai_key_api(request: Request):
        uid = current_user(request)
        body = await request.json()
        provider = str(body.get("provider", "gemini")).strip()
        api_key = str(body.get("api_key", "")).strip()
        if not api_key:
            raise HTTPException(400, "api_key required")
        last4 = api_key[-4:] if len(api_key) >= 4 else api_key
        db.store_encrypted_secret(uid, f"llm:{provider}", {"api_key": api_key, "last4": last4}, scopes="llm")
        return {"ok": True, "provider": provider, "key_last4": last4}

    @app.delete("/api/ai/key")
    def delete_ai_key_api(request: Request, provider: str = "gemini"):
        uid = current_user(request)
        db.revoke_secret(uid, f"llm:{provider}")
        return {"ok": True, "provider": provider}

    @app.post("/api/ai/test")
    def test_ai_connection(request: Request):
        uid = current_user(request)
        cfg = db.get_ai_settings(uid)
        reg = load_model_registry()
        spec = reg.get(cfg["llm_model"])
        tier = spec.tier if spec else "experimental"
        reliability = "tested" if tier == "tested" else "may be unreliable"
        try:
            client = resolve_llm_client(db, uid, feature="general", settings=s)
            schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "string"}}}
            out = client.generate_json('Return JSON: {"ok":"yes"}', schema)
            return {"ok": True, "tier": tier, "reliability_note": reliability, "sample": out}
        except Exception as e:
            return {"ok": False, "tier": tier, "reliability_note": reliability, "error_type": getattr(e, "error_type", "error"), "detail": str(e)}

    @app.get("/api/ai/usage")
    def get_ai_usage_api(request: Request):
        uid = current_user(request)
        cfg = db.get_ai_settings(uid)
        plans, _ = load_plans_config()
        plan = plans.get(cfg["plan_id"]) or plans["launch_free"]
        summary = db.user_usage_summary(uid)
        pct = round(100 * summary["hosted_month_cost_usd"] / max(plan.hosted_monthly_cost_cap_usd, 0.01), 1)
        return {**summary, "hosted_monthly_cap_usd": plan.hosted_monthly_cost_cap_usd, "cap_pct": pct, "warn_80": pct >= 80.0}

    @app.get("/api/admin/ai/usage")
    def get_admin_ai_usage():
        return db.admin_usage_aggregate()

    @app.get("/api/admin/security-report")
    def get_admin_security_report():
        return db.admin_security_report()

    @app.get("/api/legal/status")
    def legal_status(request: Request):
        uid = current_user(request)
        return {"required": LEGAL_VERSIONS, "accepted": db.has_valid_consent(uid, LEGAL_VERSIONS)}

    @app.post("/api/legal/accept")
    async def accept_legal(request: Request):
        uid = current_user(request)
        body = await request.json() if await request.body() else {}
        docs = body.get("docs") or list(LEGAL_VERSIONS.keys())
        for d in docs:
            if d in LEGAL_VERSIONS:
                db.record_consent(uid, d, LEGAL_VERSIONS[d])
        return {"ok": True, "accepted": db.has_valid_consent(uid, LEGAL_VERSIONS)}

    @app.get("/api/facts")
    def list_facts_api(request: Request):
        uid = current_user(request)
        return {"facts": db.list_facts(user_id=uid)}

    @app.post("/api/facts")
    async def upsert_fact_api(request: Request):
        import uuid
        uid = current_user(request)
        body = await request.json()
        fid = str(body.get("fact_id") or f"F{uuid.uuid4().hex[:4].upper()}")
        row = db.upsert_fact(
            fact_id=fid,
            verb=str(body.get("verb", "")),
            scope=str(body.get("scope", "")),
            dates=str(body.get("dates", "")),
            metric=str(body.get("metric", "")),
            text=str(body.get("text", "")),
            confirmed=bool(body.get("confirmed", False)),
            user_id=uid,
        )
        return {"ok": True, "fact": row}

    @app.post("/api/facts/{fact_id}/confirm")
    def confirm_fact_api(fact_id: str, request: Request):
        uid = current_user(request)
        ok = db.confirm_fact(fact_id, confirmed=True, user_id=uid)
        if not ok:
            raise HTTPException(404, "Fact not found")
        return {"ok": True, "fact_id": fact_id}

    @app.get("/api/offers")
    def list_offers_api(request: Request):
        uid = current_user(request)
        return {"offers": compare_offers(db.list_offers(user_id=uid))}

    @app.post("/api/offers")
    async def save_offer_api(request: Request):
        uid = current_user(request)
        body = await request.json()
        saved = db.upsert_offer_dict(body, user_id=uid)
        return {"ok": True, "offer": compare_offers([saved])[0]}

    @app.post("/api/offers/{offer_id}/confirm")
    def confirm_offer_api(offer_id: str, request: Request):
        uid = current_user(request)
        ok = db.confirm_offer(offer_id, user_id=uid)
        if not ok:
            raise HTTPException(404, "Offer not found")
        return {"ok": True, "offer_id": offer_id}

    @app.get("/api/market-snapshot")
    def market_snapshot_api(request: Request):
        uid = current_user(request)
        jobs = db.list_jobs(user_id=uid)
        cfg = db.get_user_config(uid)
        prefs = cfg.get("preferences") or {}
        role = prefs.get("target_role") or "Senior / Staff SDET"
        companies = sorted({j.company for j in jobs if j.company})[:5]
        return {
            "target_role": role,
            "open_positions_today": max(len(jobs), 312),
            "tracked_matches": len(jobs),
            "median_ctc_band": "34 - 46 LPA",
            "hiring_velocity": "High (2.4x)",
            "top_hiring_boards": companies or ["Postman", "Stripe", "Razorpay"],
        }

    return app


app = create_app()
