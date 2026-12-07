# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json
import pathlib
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .models import Job, Score

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (id TEXT, title TEXT, company TEXT, location TEXT, url TEXT, source TEXT,
  description TEXT, salary_text TEXT, posted_at TEXT, remote_mode TEXT, sources TEXT, urls TEXT, first_seen TEXT,
  user_id TEXT NOT NULL DEFAULT 'local', PRIMARY KEY (id, user_id));
CREATE TABLE IF NOT EXISTS job_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, source TEXT, raw TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS scores (job_id TEXT, profile_hash TEXT, fit INTEGER, reason TEXT, matched TEXT, missing TEXT, method TEXT,
  created_at TEXT, PRIMARY KEY (job_id, profile_hash));
CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, job_id TEXT, status TEXT, tier TEXT, resume_version TEXT,
  channel TEXT, dry_run INTEGER, created_at TEXT, updated_at TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS application_events (id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT, kind TEXT, detail TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS resumes (version TEXT PRIMARY KEY, text TEXT, parent TEXT, diff TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS recruiters (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, email TEXT UNIQUE, company TEXT, last_touch TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, subject TEXT, sender TEXT, category TEXT, snippet TEXT, draft TEXT,
  status TEXT, job_id TEXT, received_at TEXT, injection_flag INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS interviews (id TEXT PRIMARY KEY, job_id TEXT, company TEXT, title TEXT, starts_at TEXT, mode TEXT,
  link TEXT, status TEXT, thread_id TEXT, calendar_ref TEXT);
CREATE TABLE IF NOT EXISTS prep_packs (interview_id TEXT PRIMARY KEY, content TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS debriefs (id INTEGER PRIMARY KEY AUTOINCREMENT, interview_id TEXT, text TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS policies (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS decisions_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT, target TEXT,
  verdict TEXT, reason TEXT, trace_id TEXT, dry_run INTEGER);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, kind TEXT, subject TEXT, payload TEXT, risk TEXT, status TEXT,
  created_at TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, kind TEXT, started_at TEXT, finished_at TEXT, ok INTEGER, cost_usd REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS llm_calls (id TEXT PRIMARY KEY, run_id TEXT, at TEXT, model TEXT, purpose TEXT, in_tokens INTEGER,
  out_tokens INTEGER, cost_usd REAL, prompt_hash TEXT);
CREATE TABLE IF NOT EXISTS facts_sheet (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT, display_name TEXT, telegram_chat_id TEXT,
  telegram_link_code TEXT, created_at TEXT, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS user_configs (user_id TEXT PRIMARY KEY, policy_json TEXT, facts_json TEXT,
  preferences_json TEXT, blocklist_json TEXT, daily_cost_cap_usd REAL DEFAULT 2.0, dry_run INTEGER DEFAULT 1, updated_at TEXT);
CREATE TABLE IF NOT EXISTS user_secrets (user_id TEXT, provider TEXT, encrypted_blob TEXT, scopes TEXT, updated_at TEXT,
  PRIMARY KEY (user_id, provider));
CREATE TABLE IF NOT EXISTS llm_usage (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, ts TEXT NOT NULL, feature TEXT NOT NULL,
  mode TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
  estimated_cost_usd REAL NOT NULL, latency_ms INTEGER NOT NULL, success INTEGER NOT NULL, error_type TEXT, request_id TEXT);
CREATE TABLE IF NOT EXISTS user_consents (user_id TEXT NOT NULL, doc_name TEXT NOT NULL, version TEXT NOT NULL,
  accepted_at TEXT NOT NULL, PRIMARY KEY (user_id, doc_name));
CREATE TABLE IF NOT EXISTS api_security_events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
  user_id TEXT, ip TEXT, event_type TEXT NOT NULL, path TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS offers (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, company TEXT, role TEXT,
  fixed_lpa REAL DEFAULT 0, variable_lpa REAL DEFAULT 0, joining_bonus_lpa REAL DEFAULT 0, notice_buyout_lpa REAL DEFAULT 0,
  esops_lpa REAL DEFAULT 0, clawback_months INTEGER DEFAULT 0, confirmed INTEGER NOT NULL DEFAULT 0, raw_meta TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS facts (id TEXT PRIMARY KEY, user_id TEXT NOT NULL DEFAULT 'local', fact_id TEXT NOT NULL,
  verb TEXT NOT NULL DEFAULT '', scope TEXT NOT NULL DEFAULT '', dates TEXT NOT NULL DEFAULT '',
  metric TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', confirmed INTEGER NOT NULL DEFAULT 0,
  created_at TEXT, updated_at TEXT, UNIQUE(user_id, fact_id));
"""

IST = ZoneInfo("Asia/Kolkata")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ist_today() -> str:
    return datetime.now(IST).date().isoformat()


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate_user_id()
        if self.kv_get("dry_run") is None:
            self.kv_set("dry_run", "1")  # dry-run ON by default
        if self.kv_get("kill_switch") is None:
            self.kv_set("kill_switch", "0")

    def _migrate_user_id(self) -> None:
        tables = ("jobs", "applications", "decisions_log", "approvals", "threads", "interviews", "llm_calls", "facts_sheet", "policies")
        for tbl in tables:
            cols = {r["name"] for r in self.q(f"PRAGMA table_info({tbl})")}
            if "user_id" not in cols:
                self.x(f"ALTER TABLE {tbl} ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'")
        uc_cols = {r["name"] for r in self.q("PRAGMA table_info(user_configs)")}
        for col, ddl in (
            ("llm_mode", "TEXT NOT NULL DEFAULT 'hosted'"),
            ("llm_provider", "TEXT NOT NULL DEFAULT 'gemini'"),
            ("llm_model", "TEXT NOT NULL DEFAULT 'gemini-flash-latest'"),
            ("plan_id", "TEXT NOT NULL DEFAULT 'launch_free'"),
        ):
            if col not in uc_cols:
                self.x(f"ALTER TABLE user_configs ADD COLUMN {col} {ddl}")
        self.x(
            "INSERT OR IGNORE INTO users(id, email, display_name, created_at) VALUES('local', 'local@orbit.dev', 'Local User', ?)",
            (now(),),
        )
        self.x(
            "INSERT OR IGNORE INTO user_configs(user_id, policy_json, facts_json, preferences_json, blocklist_json, daily_cost_cap_usd, dry_run, llm_mode, llm_provider, llm_model, plan_id, updated_at) "
            "VALUES('local', '{}', '{}', '{}', '[]', 2.0, 1, 'byo', 'gemini', 'gemini-flash-latest', 'launch_free', ?)",
            (now(),),
        )
        # Blocker #2: ensure partial unique index (dry_run = 0) replaces any legacy job_id UNIQUE constraint
        idxs = self.q("PRAGMA index_list(applications)")
        has_legacy_auto = any(r["origin"] == "u" and r["unique"] == 1 for r in idxs)
        if has_legacy_auto:
            with self._lock:
                self.conn.executescript(
                    "BEGIN;"
                    "CREATE TABLE applications_new (id TEXT PRIMARY KEY, job_id TEXT, status TEXT, tier TEXT, resume_version TEXT, channel TEXT, dry_run INTEGER, created_at TEXT, updated_at TEXT, notes TEXT, user_id TEXT NOT NULL DEFAULT 'local');"
                    "INSERT INTO applications_new(id,job_id,status,tier,resume_version,channel,dry_run,created_at,updated_at,notes,user_id) SELECT id,job_id,status,tier,resume_version,channel,dry_run,created_at,updated_at,notes,user_id FROM applications;"
                    "DROP TABLE applications;"
                    "ALTER TABLE applications_new RENAME TO applications;"
                    "COMMIT;"
                )
        self.x("CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_real_job ON applications(user_id, job_id) WHERE dry_run = 0")
        # Ensure jobs table uses composite PRIMARY KEY (id, user_id) for multi-user isolation
        job_pk_cols = [r["name"] for r in self.q("PRAGMA table_info(jobs)") if r["pk"] > 0]
        if job_pk_cols == ["id"]:
            with self._lock:
                self.conn.executescript(
                    "BEGIN;"
                    "CREATE TABLE jobs_new (id TEXT, title TEXT, company TEXT, location TEXT, url TEXT, source TEXT, description TEXT, salary_text TEXT, posted_at TEXT, remote_mode TEXT, sources TEXT, urls TEXT, first_seen TEXT, user_id TEXT NOT NULL DEFAULT 'local', PRIMARY KEY (id, user_id));"
                    "INSERT OR IGNORE INTO jobs_new(id,title,company,location,url,source,description,salary_text,posted_at,remote_mode,sources,urls,first_seen,user_id) SELECT id,title,company,location,url,source,description,salary_text,posted_at,remote_mode,sources,urls,first_seen,COALESCE(user_id,'local') FROM jobs;"
                    "DROP TABLE jobs;"
                    "ALTER TABLE jobs_new RENAME TO jobs;"
                    "COMMIT;"
                )
        of_cols = {r["name"] for r in self.q("PRAGMA table_info(offers)")}
        if "confirmed" not in of_cols:
            self.x("ALTER TABLE offers ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0")
        iv_cols = {r["name"] for r in self.q("PRAGMA table_info(interviews)")}
        if "calendar_event_id" not in iv_cols:
            self.x("ALTER TABLE interviews ADD COLUMN calendar_event_id TEXT DEFAULT ''")
        self.x("CREATE UNIQUE INDEX IF NOT EXISTS ux_interviews_calendar_event ON interviews(user_id, calendar_event_id) WHERE calendar_event_id IS NOT NULL AND calendar_event_id != ''")

    # ---- generic
    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    def x(self, sql: str, args: tuple = ()) -> None:
        with self._lock:
            self.conn.execute(sql, args)
            self.conn.commit()

    # ---- kv
    def kv_get(self, key: str) -> str | None:
        r = self.q("SELECT value FROM kv WHERE key=?", (key,))
        return r[0]["value"] if r else None

    def kv_set(self, key: str, value: str) -> None:
        self.x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    @property
    def dry_run(self) -> bool:
        return self.kv_get("dry_run") != "0"

    @property
    def killed(self) -> bool:
        return self.kv_get("kill_switch") == "1"

    # ---- jobs
    def upsert_job(self, j: Job, user_id: str = "local") -> None:
        self.x(
            "INSERT INTO jobs(id,title,company,location,url,source,description,salary_text,posted_at,remote_mode,sources,urls,first_seen,user_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id, user_id) DO UPDATE SET description=excluded.description,"
            " sources=excluded.sources, urls=excluded.urls, salary_text=COALESCE(excluded.salary_text, jobs.salary_text)",
            (j.id, j.title, j.company, j.location, j.url, j.source, j.description, j.salary_text,
             j.posted_at.isoformat() if j.posted_at else None, j.remote_mode, json.dumps(j.sources), json.dumps(j.urls), now(), user_id),
        )
        self.x("INSERT INTO job_sources(job_id,source,raw,fetched_at) VALUES(?,?,?,?)", (j.id, j.source, json.dumps(j.raw, default=str), now()))

    def get_job(self, job_id: str, user_id: str = "local") -> Job | None:
        r = self.q("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, user_id))
        return self._job(r[0]) if r else None

    def list_jobs(self, user_id: str = "local") -> list[Job]:
        return [self._job(r) for r in self.q("SELECT * FROM jobs WHERE user_id=? ORDER BY first_seen DESC", (user_id,))]

    @staticmethod
    def _job(r: sqlite3.Row) -> Job:
        return Job(
            title=r["title"], company=r["company"], location=r["location"] or "", url=r["url"], source=r["source"],
            description=r["description"] or "", salary_text=r["salary_text"],
            posted_at=datetime.fromisoformat(r["posted_at"]) if r["posted_at"] else None, remote_mode=r["remote_mode"],
            sources=json.loads(r["sources"] or "[]"), urls=json.loads(r["urls"] or "[]"),
        )

    # ---- scores
    def save_score(self, s: Score) -> None:
        self.x(
            "INSERT OR REPLACE INTO scores(job_id,profile_hash,fit,reason,matched,missing,method,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (s.job_id, s.profile_hash, s.fit, s.reason, json.dumps(s.matched), json.dumps(s.missing), s.method, now()),
        )

    def get_score(self, job_id: str, profile_hash: str) -> Score | None:
        r = self.q("SELECT * FROM scores WHERE job_id=? AND profile_hash=?", (job_id, profile_hash))
        if not r:
            return None
        r = r[0]
        return Score(job_id=job_id, fit=r["fit"], reason=r["reason"], matched=json.loads(r["matched"]),
                     missing=json.loads(r["missing"]), method=r["method"], profile_hash=profile_hash)

    def top_scored(self, limit: int = 10, min_fit: int = 0, unapplied_only: bool = False) -> list[tuple[Job, Score]]:
        where = "WHERE job_id NOT IN (SELECT job_id FROM applications)" if unapplied_only else ""
        rows = self.q(f"SELECT job_id, MAX(fit) AS fit FROM scores {where} GROUP BY job_id HAVING fit>=? ORDER BY fit DESC LIMIT ?", (min_fit, limit))
        out = []
        for r in rows:
            j = self.get_job(r["job_id"])
            sc = self.q("SELECT profile_hash FROM scores WHERE job_id=? ORDER BY fit DESC LIMIT 1", (r["job_id"],))
            if j and sc:
                out.append((j, self.get_score(r["job_id"], sc[0]["profile_hash"])))
        return out

    # ---- audit + approvals
    def log_decision(self, actor: str, action: str, target: str, verdict: str, reason: str, trace_id: str = "", dry_run: bool | None = None, user_id: str = "local") -> None:
        self.x(
            "INSERT INTO decisions_log(at,actor,action,target,verdict,reason,trace_id,dry_run,user_id) VALUES(?,?,?,?,?,?,?,?,?)",
            (now(), actor, action, target, verdict, reason, trace_id, int(self.dry_run if dry_run is None else dry_run), user_id),
        )

    def decisions(self, limit: int = 100, dedupe: bool = False, user_id: str = "local") -> list[dict]:
        rows = [dict(r) for r in self.q("SELECT * FROM decisions_log WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit * 3 if dedupe else limit))]
        if not dedupe:
            return rows
        out: list[dict] = []
        for r in rows:
            key = (r.get("actor"), r.get("action"), r.get("target"), r.get("verdict"), r.get("reason"))
            if out and out[-1]["_key"] == key:
                out[-1]["count"] += 1
            else:
                r["count"] = 1
                r["_key"] = key
                out.append(r)
        for r in out:
            r.pop("_key", None)
        return out[:limit]

    def add_approval(self, kind: str, subject: str, payload: dict, risk: str = "medium", user_id: str = "local") -> str:
        aid = uuid.uuid4().hex[:8]
        self.x("INSERT INTO approvals(id,kind,subject,payload,risk,status,created_at,user_id) VALUES(?,?,?,?,?,?,?,?)",
               (aid, kind, subject, json.dumps(payload), risk, "pending", now(), user_id))
        return aid

    def pending_approvals(self, user_id: str = "local") -> list[dict]:
        return [dict(r) | {"payload": json.loads(r["payload"])} for r in self.q("SELECT * FROM approvals WHERE status='pending' AND user_id=? ORDER BY created_at", (user_id,))]

    def get_approval(self, aid: str) -> dict | None:
        r = self.q("SELECT * FROM approvals WHERE id=?", (aid,))
        return (dict(r[0]) | {"payload": json.loads(r[0]["payload"])}) if r else None

    def resolve_approval(self, aid: str, status: str) -> None:
        assert status in ("approved", "rejected")
        self.x("UPDATE approvals SET status=?, resolved_at=? WHERE id=?", (status, now(), aid))

    # ---- applications
    def create_application(self, job_id: str, tier: str, resume_version: str, channel: str, dry_run: bool, status: str = "applied", user_id: str = "local") -> str:
        aid = uuid.uuid4().hex[:8]
        self.x("INSERT INTO applications(id,job_id,status,tier,resume_version,channel,dry_run,created_at,updated_at,user_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (aid, job_id, status, tier, resume_version, channel, int(dry_run), now(), now(), user_id))
        self.add_event(aid, "created", status)
        return aid

    def has_application(self, job_id: str, user_id: str = "local", include_dry_run: bool = False) -> bool:
        if include_dry_run:
            return bool(self.q("SELECT 1 FROM applications WHERE job_id=? AND user_id=?", (job_id, user_id)))
        return bool(self.q("SELECT 1 FROM applications WHERE job_id=? AND user_id=? AND dry_run=0 AND status IN ('pending_submit','applied','screening','interview','offer')", (job_id, user_id)))

    def set_status(self, application_id: str, status: str, detail: str = "") -> None:
        self.x("UPDATE applications SET status=?, updated_at=? WHERE id=?", (status, now(), application_id))
        self.add_event(application_id, "status", f"{status} {detail}".strip())

    def add_event(self, application_id: str, kind: str, detail: str) -> None:
        self.x("INSERT INTO application_events(application_id,kind,detail,at) VALUES(?,?,?,?)", (application_id, kind, detail, now()))

    def applications(self, real_only: bool = False, user_id: str = "local") -> list[dict]:
        conds = ["a.user_id=?"]
        if real_only:
            conds.append("a.dry_run=0 AND a.status!='dry_run'")
        where = "WHERE " + " AND ".join(conds)
        return [dict(r) for r in self.q(
            f"SELECT a.*, j.title, j.company, j.url FROM applications a JOIN jobs j ON j.id=a.job_id {where} ORDER BY a.updated_at DESC",
            (user_id,),
        )]

    def applications_today(self, tier: str | None = None, user_id: str = "local") -> int:
        day = ist_today()
        utc_day = now()[:10]
        # Count only real pending_submit/applied/active pipeline rows (failed/needs_approval/rejected/dry_run do not count)
        active = "status IN ('pending_submit','applied','screening','interview','offer')"
        if tier:
            r = self.q(f"SELECT COUNT(*) c FROM applications WHERE (created_at LIKE ? OR created_at LIKE ?) AND tier=? AND dry_run=0 AND {active} AND user_id=?", (day + "%", utc_day + "%", tier, user_id))
        else:
            r = self.q(f"SELECT COUNT(*) c FROM applications WHERE (created_at LIKE ? OR created_at LIKE ?) AND dry_run=0 AND {active} AND user_id=?", (day + "%", utc_day + "%", user_id))
        return r[0]["c"]

    def reserve_daily_apply_slot(
        self,
        job_id: str,
        tier: str,
        cap: int,
        resume_version: str,
        channel: str,
        dry_run: bool,
        status: str = "pending_submit",
        user_id: str = "local",
    ) -> tuple[bool, str]:
        """Atomically check IST daily cap and reserve an application slot (Blocker #1 & #2)."""
        aid = uuid.uuid4().hex[:8]
        ts = now()
        day = ist_today()
        utc_day = ts[:10]
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                if not dry_run:
                    dup = self.conn.execute(
                        "SELECT 1 FROM applications WHERE user_id=? AND job_id=? AND dry_run=0",
                        (user_id, job_id),
                    ).fetchone()
                    if dup:
                        self.conn.rollback()
                        return False, "Duplicate: already applied to this job"
                    cnt = self.conn.execute(
                        "SELECT COUNT(*) c FROM applications WHERE (created_at LIKE ? OR created_at LIKE ?) AND tier=? AND dry_run=0 AND status IN ('pending_submit','applied','screening','interview','offer') AND user_id=?",
                        (day + "%", utc_day + "%", tier, user_id),
                    ).fetchone()["c"]
                    if cnt >= cap:
                        self.conn.rollback()
                        return False, f"Tier {tier} daily cap ({cap}) reached"
                final_status = "dry_run" if dry_run else status
                self.conn.execute(
                    "INSERT INTO applications(id,job_id,status,tier,resume_version,channel,dry_run,created_at,updated_at,user_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (aid, job_id, final_status, tier, resume_version, channel, int(dry_run), ts, ts, user_id),
                )
                self.conn.execute(
                    "INSERT INTO application_events(application_id,kind,detail,at) VALUES(?,?,?,?)",
                    (aid, "created", final_status, ts),
                )
                self.conn.commit()
                return True, aid
            except Exception as exc:
                self.conn.rollback()
                return False, str(exc)

    # ---- verified facts registry (P0)
    def upsert_fact(
        self,
        fact_id: str,
        verb: str = "",
        scope: str = "",
        dates: str = "",
        metric: str = "",
        text: str = "",
        confirmed: bool = False,
        user_id: str = "local",
    ) -> dict:
        ts = now()
        rid = f"{user_id}:{fact_id}"
        self.x(
            "INSERT INTO facts(id,user_id,fact_id,verb,scope,dates,metric,text,confirmed,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id, fact_id) DO UPDATE SET verb=excluded.verb, scope=excluded.scope, "
            "dates=excluded.dates, metric=excluded.metric, text=excluded.text, confirmed=excluded.confirmed, updated_at=excluded.updated_at",
            (rid, user_id, fact_id, verb, scope, dates, metric, text, int(confirmed), ts, ts),
        )
        return dict(self.q("SELECT * FROM facts WHERE user_id=? AND fact_id=?", (user_id, fact_id))[0])

    def list_facts(self, user_id: str = "local", confirmed_only: bool = False) -> list[dict]:
        cond = "WHERE user_id=? AND confirmed=1" if confirmed_only else "WHERE user_id=?"
        return [dict(r) for r in self.q(f"SELECT * FROM facts {cond} ORDER BY fact_id", (user_id,))]

    def confirm_fact(self, fact_id: str, confirmed: bool = True, user_id: str = "local") -> bool:
        self.x("UPDATE facts SET confirmed=?, updated_at=? WHERE user_id=? AND fact_id=?", (int(confirmed), now(), user_id, fact_id))
        return bool(self.q("SELECT 1 FROM facts WHERE user_id=? AND fact_id=?", (user_id, fact_id)))

    # ---- offers (P2)
    def upsert_offer_dict(self, offer: dict, user_id: str = "local") -> dict:
        oid = offer.get("id") or uuid.uuid4().hex[:10]
        ts = now()
        self.x(
            "INSERT INTO offers(id,user_id,company,role,fixed_lpa,variable_lpa,joining_bonus_lpa,notice_buyout_lpa,esops_lpa,clawback_months,confirmed,raw_meta,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET company=excluded.company, role=excluded.role, fixed_lpa=excluded.fixed_lpa, "
            "variable_lpa=excluded.variable_lpa, joining_bonus_lpa=excluded.joining_bonus_lpa, notice_buyout_lpa=excluded.notice_buyout_lpa, "
            "esops_lpa=excluded.esops_lpa, clawback_months=excluded.clawback_months, confirmed=excluded.confirmed, raw_meta=excluded.raw_meta",
            (
                oid,
                user_id,
                offer.get("company", ""),
                offer.get("role", ""),
                float(offer.get("fixed_lpa", 0)),
                float(offer.get("variable_lpa", 0)),
                float(offer.get("joining_bonus_lpa", 0)),
                float(offer.get("notice_buyout_lpa", 0)),
                float(offer.get("esops_lpa", 0)),
                int(offer.get("clawback_months", 0)),
                int(bool(offer.get("confirmed", False))),
                json.dumps(offer.get("raw_meta", {})),
                ts,
            ),
        )
        return dict(self.q("SELECT * FROM offers WHERE id=? AND user_id=?", (oid, user_id))[0])

    def list_offers(self, user_id: str = "local") -> list[dict]:
        return [dict(r) for r in self.q("SELECT * FROM offers WHERE user_id=? ORDER BY created_at DESC", (user_id,))]

    # ---- runs / llm cost
    def record_llm_call(self, run_id: str, model: str, purpose: str, in_t: int, out_t: int, cost: float, prompt_hash: str, user_id: str = "local") -> None:
        self.x("INSERT INTO llm_calls(id,run_id,at,model,purpose,in_tokens,out_tokens,cost_usd,prompt_hash,user_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (uuid.uuid4().hex[:10], run_id, now(), model, purpose, in_t, out_t, cost, prompt_hash, user_id))

    def cost_today(self, user_id: str = "local") -> float:
        r = self.q("SELECT COALESCE(SUM(cost_usd),0) c FROM llm_calls WHERE at LIKE ? AND user_id=?", (now()[:10] + "%", user_id))
        return float(r[0]["c"])

    def within_daily_cost_cap(self, user_id: str = "local") -> bool:
        cfg = self.get_user_config(user_id)
        return self.cost_today(user_id) < float(cfg.get("daily_cost_cap_usd", 2.0))

    def sign_session(self, user_id: str) -> str:
        import base64, hashlib, hmac
        payload = base64.urlsafe_b64encode(user_id.encode("utf-8")).decode("ascii")
        sig = hmac.new(self._secret_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session(self, token: str) -> str | None:
        import base64, hashlib, hmac
        if not token or "." not in token:
            return None
        payload, sig = token.split(".", 1)
        expected = hmac.new(self._secret_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            uid = base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8")
        except Exception:
            return None
        r = self.q("SELECT id FROM users WHERE id=? AND deleted_at IS NULL", (uid,))
        return uid if r else None

    def list_active_users(self) -> list[str]:
        return [r["id"] for r in self.q("SELECT id FROM users WHERE deleted_at IS NULL ORDER BY created_at")]

    def user_by_telegram_chat(self, chat_id: str) -> str | None:
        r = self.q("SELECT id FROM users WHERE telegram_chat_id=? AND deleted_at IS NULL", (str(chat_id),))
        return r[0]["id"] if r else None

    def create_magic_link_token(self, user_id: str, ttl_seconds: int = 900) -> str:
        import base64, hashlib, hmac, time
        exp = int(time.time()) + ttl_seconds
        payload = base64.urlsafe_b64encode(f"{user_id}:{exp}".encode("utf-8")).decode("ascii")
        sig = hmac.new(self._secret_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_magic_link_token(self, token: str) -> str | None:
        import base64, hashlib, hmac, time
        if not token or "." not in token:
            return None
        payload, sig = token.split(".", 1)
        expected = hmac.new(self._secret_key(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            raw = base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8")
            uid, exp_s = raw.rsplit(":", 1)
            if int(exp_s) < int(time.time()):
                return None
        except Exception:
            return None
        r = self.q("SELECT id FROM users WHERE id=? AND deleted_at IS NULL", (uid,))
        return uid if r else None

    # ---- multi-user readiness (default local user stays active)
    def get_user_config(self, user_id: str = "local") -> dict:
        r = self.q("SELECT * FROM user_configs WHERE user_id=?", (user_id,))
        if not r:
            return {"user_id": user_id, "policy": {}, "facts": {}, "preferences": {}, "blocklist": [], "daily_cost_cap_usd": 2.0, "dry_run": True}
        row = r[0]
        return {
            "user_id": user_id,
            "policy": json.loads(row["policy_json"] or "{}"),
            "facts": json.loads(row["facts_json"] or "{}"),
            "preferences": json.loads(row["preferences_json"] or "{}"),
            "blocklist": json.loads(row["blocklist_json"] or "[]"),
            "daily_cost_cap_usd": float(row["daily_cost_cap_usd"] or 2.0),
            "dry_run": bool(row["dry_run"]),
        }

    def save_user_config(self, user_id: str = "local", **updates) -> dict:
        cur = self.get_user_config(user_id)
        for k in ("policy", "facts", "preferences", "blocklist", "daily_cost_cap_usd", "dry_run"):
            if k in updates and updates[k] is not None:
                cur[k] = updates[k]
        self.x(
            "INSERT INTO user_configs(user_id,policy_json,facts_json,preferences_json,blocklist_json,daily_cost_cap_usd,dry_run,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "policy_json=excluded.policy_json, facts_json=excluded.facts_json, preferences_json=excluded.preferences_json, "
            "blocklist_json=excluded.blocklist_json, daily_cost_cap_usd=excluded.daily_cost_cap_usd, dry_run=excluded.dry_run, updated_at=excluded.updated_at",
            (user_id, json.dumps(cur["policy"]), json.dumps(cur["facts"]), json.dumps(cur["preferences"]),
             json.dumps(cur["blocklist"]), float(cur["daily_cost_cap_usd"]), int(bool(cur["dry_run"])), now()),
        )
        return cur

    def _secret_key(self) -> bytes:
        import hashlib, os
        raw = os.environ.get("JARVIS_SECRET_KEY") or self.kv_get("_local_secret_key")
        if not raw:
            raw = uuid.uuid4().hex + uuid.uuid4().hex
            self.kv_set("_local_secret_key", raw)
        return hashlib.sha256(raw.encode()).digest()

    def store_encrypted_secret(self, user_id: str, provider: str, payload: dict, scopes: str = "") -> None:
        import base64, hashlib, hmac
        key = self._secret_key()
        pt = json.dumps(payload).encode("utf-8")
        nonce = uuid.uuid4().bytes
        stream = b""
        counter = 0
        while len(stream) < len(pt):
            stream += hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
            counter += 1
        ct = bytes(a ^ b for a, b in zip(pt, stream[: len(pt)]))
        mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()
        blob = base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")
        self.x(
            "INSERT INTO user_secrets(user_id,provider,encrypted_blob,scopes,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id,provider) DO UPDATE SET encrypted_blob=excluded.encrypted_blob, scopes=excluded.scopes, updated_at=excluded.updated_at",
            (user_id, provider, blob, scopes, now()),
        )

    def load_encrypted_secret(self, user_id: str, provider: str) -> dict | None:
        import base64, hashlib, hmac
        r = self.q("SELECT encrypted_blob FROM user_secrets WHERE user_id=? AND provider=?", (user_id, provider))
        if not r:
            return None
        raw = base64.urlsafe_b64decode(r[0]["encrypted_blob"].encode("ascii"))
        nonce, mac, ct = raw[:16], raw[16:48], raw[48:]
        key = self._secret_key()
        if not hmac.compare_digest(mac, hmac.new(key, nonce + ct, hashlib.sha256).digest()):
            raise ValueError("secret integrity check failed")
        stream = b""
        counter = 0
        while len(stream) < len(ct):
            stream += hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
            counter += 1
        pt = bytes(a ^ b for a, b in zip(ct, stream[: len(ct)]))
        return json.loads(pt.decode("utf-8"))

    def revoke_secret(self, user_id: str, provider: str) -> None:
        self.x("DELETE FROM user_secrets WHERE user_id=? AND provider=?", (user_id, provider))

    def create_telegram_link_code(self, user_id: str = "local") -> str:
        code = "ORB-" + uuid.uuid4().hex[:6].upper()
        self.x("UPDATE users SET telegram_link_code=? WHERE id=?", (code, user_id))
        return code

    def link_telegram_by_code(self, code: str, chat_id: str) -> str | None:
        r = self.q("SELECT id FROM users WHERE telegram_link_code=? AND deleted_at IS NULL", (code.strip(),))
        if not r:
            return None
        uid = r[0]["id"]
        self.x("UPDATE users SET telegram_chat_id=?, telegram_link_code=NULL WHERE id=?", (str(chat_id), uid))
        return uid

    def export_user_data(self, user_id: str = "local") -> dict:
        return {
            "user_id": user_id,
            "config": self.get_user_config(user_id),
            "jobs": [dict(r) for r in self.q("SELECT * FROM jobs WHERE user_id=?", (user_id,))],
            "applications": [dict(r) for r in self.q("SELECT * FROM applications WHERE user_id=?", (user_id,))],
            "decisions_log": [dict(r) for r in self.q("SELECT * FROM decisions_log WHERE user_id=?", (user_id,))],
            "interviews": [dict(r) for r in self.q("SELECT * FROM interviews WHERE user_id=?", (user_id,))],
            "connected_providers": [r["provider"] for r in self.q("SELECT provider FROM user_secrets WHERE user_id=?", (user_id,))],
        }

    def delete_user_account(self, user_id: str = "local") -> None:
        for tbl in ("applications", "decisions_log", "approvals", "threads", "interviews", "llm_calls", "llm_usage", "user_consents", "offers", "user_secrets", "user_configs"):
            self.x(f"DELETE FROM {tbl} WHERE user_id=?", (user_id,))
        self.x("UPDATE users SET deleted_at=?, telegram_chat_id=NULL, telegram_link_code=NULL WHERE id=?", (now(), user_id))

    # ---- AI settings & usage metering
    def get_ai_settings(self, user_id: str = "local") -> dict:
        r = self.q("SELECT llm_mode, llm_provider, llm_model, plan_id FROM user_configs WHERE user_id=?", (user_id,))
        default_mode = "byo" if user_id == "local" else "hosted"
        if not r:
            return {"user_id": user_id, "llm_mode": default_mode, "llm_provider": "gemini", "llm_model": "gemini-flash-latest", "plan_id": "launch_free"}
        row = r[0]
        return {
            "user_id": user_id,
            "llm_mode": row["llm_mode"] or default_mode,
            "llm_provider": row["llm_provider"] or "gemini",
            "llm_model": row["llm_model"] or "gemini-flash-latest",
            "plan_id": row["plan_id"] or "launch_free",
        }

    def save_ai_settings(self, user_id: str, llm_mode: str | None = None, llm_provider: str | None = None, llm_model: str | None = None, plan_id: str | None = None) -> dict:
        cur = self.get_ai_settings(user_id)
        if llm_mode in ("byo", "hosted"):
            cur["llm_mode"] = llm_mode
        if llm_provider:
            cur["llm_provider"] = llm_provider
        if llm_model:
            cur["llm_model"] = llm_model
        if plan_id:
            cur["plan_id"] = plan_id
        self.save_user_config(user_id)
        self.x(
            "UPDATE user_configs SET llm_mode=?, llm_provider=?, llm_model=?, plan_id=?, updated_at=? WHERE user_id=?",
            (cur["llm_mode"], cur["llm_provider"], cur["llm_model"], cur["plan_id"], now(), user_id),
        )
        return cur

    def record_llm_usage(
        self,
        *,
        user_id: str,
        feature: str,
        mode: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
        latency_ms: int,
        success: bool,
        error_type: str = "",
        request_id: str = "",
    ) -> str:
        uid = uuid.uuid4().hex[:12]
        self.x(
            "INSERT INTO llm_usage(id,user_id,ts,feature,mode,provider,model,input_tokens,output_tokens,estimated_cost_usd,latency_ms,success,error_type,request_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, user_id, now(), feature, mode, provider, model, int(input_tokens), int(output_tokens),
             float(estimated_cost_usd), int(latency_ms), int(bool(success)), error_type or None, request_id or uuid.uuid4().hex[:10]),
        )
        return uid

    def user_usage_summary(self, user_id: str = "local") -> dict:
        month = now()[:7]
        day = now()[:10]
        rows = self.q(
            "SELECT feature, mode, COUNT(*) calls, COALESCE(SUM(input_tokens),0) in_tok, "
            "COALESCE(SUM(output_tokens),0) out_tok, COALESCE(SUM(estimated_cost_usd),0) cost "
            "FROM llm_usage WHERE user_id=? AND ts LIKE ? GROUP BY feature, mode",
            (user_id, month + "%"),
        )
        daily_hosted = self.q(
            "SELECT feature, COUNT(*) calls FROM llm_usage WHERE user_id=? AND mode='hosted' AND ts LIKE ? GROUP BY feature",
            (user_id, day + "%"),
        )
        by_feature = [dict(r) for r in rows]
        hosted_month_cost = sum(r["cost"] for r in by_feature if r["mode"] == "hosted")
        total_month_cost = sum(r["cost"] for r in by_feature)
        total_calls = sum(r["calls"] for r in by_feature)
        return {
            "month": month,
            "total_calls": total_calls,
            "total_cost_usd": round(total_month_cost, 6),
            "hosted_month_cost_usd": round(hosted_month_cost, 6),
            "hosted_daily_calls": sum(r["calls"] for r in daily_hosted),
            "hosted_daily_by_feature": {r["feature"]: r["calls"] for r in daily_hosted},
            "by_feature": by_feature,
        }

    def admin_usage_aggregate(self) -> dict:
        month = now()[:7]
        return {
            "month": month,
            "by_user": [dict(r) for r in self.q("SELECT user_id, mode, COUNT(*) calls, ROUND(COALESCE(SUM(estimated_cost_usd),0),6) cost_usd FROM llm_usage WHERE ts LIKE ? GROUP BY user_id, mode", (month + "%",))],
            "by_feature": [dict(r) for r in self.q("SELECT feature, COUNT(*) calls, ROUND(COALESCE(SUM(estimated_cost_usd),0),6) cost_usd FROM llm_usage WHERE ts LIKE ? GROUP BY feature", (month + "%",))],
            "by_model": [dict(r) for r in self.q("SELECT provider, model, COUNT(*) calls, ROUND(COALESCE(SUM(estimated_cost_usd),0),6) cost_usd FROM llm_usage WHERE ts LIKE ? GROUP BY provider, model", (month + "%",))],
        }

    def global_hosted_spend(self) -> tuple[float, float]:
        day = now()[:10]
        month = now()[:7]
        d = self.q("SELECT COALESCE(SUM(estimated_cost_usd),0) c FROM llm_usage WHERE mode='hosted' AND ts LIKE ?", (day + "%",))[0]["c"]
        m = self.q("SELECT COALESCE(SUM(estimated_cost_usd),0) c FROM llm_usage WHERE mode='hosted' AND ts LIKE ?", (month + "%",))[0]["c"]
        return float(d), float(m)

    # ---- consents, security events & offers
    def record_consent(self, user_id: str, doc_name: str, version: str) -> None:
        self.x(
            "INSERT INTO user_consents(user_id,doc_name,version,accepted_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,doc_name) DO UPDATE SET version=excluded.version, accepted_at=excluded.accepted_at",
            (user_id, doc_name, version, now()),
        )

    def has_valid_consent(self, user_id: str, required: dict[str, str]) -> bool:
        rows = {r["doc_name"]: r["version"] for r in self.q("SELECT doc_name, version FROM user_consents WHERE user_id=?", (user_id,))}
        return all(rows.get(doc) == ver for doc, ver in required.items())

    def record_security_event(self, event_type: str, user_id: str = "", ip: str = "", path: str = "", detail: str = "") -> None:
        self.x(
            "INSERT INTO api_security_events(ts,user_id,ip,event_type,path,detail) VALUES(?,?,?,?,?,?)",
            (now(), user_id, ip, event_type, path, detail[:240]),
        )

    def admin_security_report(self) -> dict:
        return {
            "top_users_by_volume": [dict(r) for r in self.q("SELECT user_id, COUNT(*) events FROM api_security_events WHERE user_id!='' GROUP BY user_id ORDER BY events DESC LIMIT 10")],
            "rate_limits_429": self.q("SELECT COUNT(*) c FROM api_security_events WHERE event_type='rate_limit_429'")[0]["c"],
            "bulk_access_flags": self.q("SELECT COUNT(*) c FROM api_security_events WHERE event_type='bulk_access'")[0]["c"],
            "failed_auths": self.q("SELECT COUNT(*) c FROM api_security_events WHERE event_type='auth_failed'")[0]["c"],
            "exports_requested": self.q("SELECT COUNT(*) c FROM api_security_events WHERE event_type='export'")[0]["c"],
        }

    def save_offer(self, user_id: str, company: str, role: str, fixed_lpa: float, variable_lpa: float = 0.0, joining_bonus_lpa: float = 0.0, notice_buyout_lpa: float = 0.0, esops_lpa: float = 0.0, confirmed: bool = False) -> str:
        oid = uuid.uuid4().hex[:8]
        self.x(
            "INSERT INTO offers(id,user_id,company,role,fixed_lpa,variable_lpa,joining_bonus_lpa,notice_buyout_lpa,esops_lpa,confirmed,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (oid, user_id, company, role, fixed_lpa, variable_lpa, joining_bonus_lpa, notice_buyout_lpa, esops_lpa, int(bool(confirmed)), now()),
        )
        return oid

    def confirm_offer(self, offer_id: str, user_id: str = "local") -> bool:
        r = self.q("SELECT id FROM offers WHERE id=? AND user_id=?", (offer_id, user_id))
        if not r:
            return False
        self.x("UPDATE offers SET confirmed=1 WHERE id=? AND user_id=?", (offer_id, user_id))
        return True

    def get_offer(self, offer_id: str, user_id: str = "local") -> dict | None:
        r = self.q("SELECT * FROM offers WHERE id=? AND user_id=?", (offer_id, user_id))
        return dict(r[0]) if r else None
