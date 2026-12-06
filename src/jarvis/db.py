from __future__ import annotations

import json
import pathlib
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from .models import Job, Score

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT, url TEXT, source TEXT,
  description TEXT, salary_text TEXT, posted_at TEXT, remote_mode TEXT, sources TEXT, urls TEXT, first_seen TEXT);
CREATE TABLE IF NOT EXISTS job_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, source TEXT, raw TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS scores (job_id TEXT, profile_hash TEXT, fit INTEGER, reason TEXT, matched TEXT, missing TEXT, method TEXT,
  created_at TEXT, PRIMARY KEY (job_id, profile_hash));
CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, job_id TEXT UNIQUE, status TEXT, tier TEXT, resume_version TEXT,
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
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        if self.kv_get("dry_run") is None:
            self.kv_set("dry_run", "1")  # dry-run ON by default
        if self.kv_get("kill_switch") is None:
            self.kv_set("kill_switch", "0")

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
    def upsert_job(self, j: Job) -> None:
        self.x(
            "INSERT INTO jobs(id,title,company,location,url,source,description,salary_text,posted_at,remote_mode,sources,urls,first_seen)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET description=excluded.description,"
            " sources=excluded.sources, urls=excluded.urls, salary_text=COALESCE(excluded.salary_text, jobs.salary_text)",
            (j.id, j.title, j.company, j.location, j.url, j.source, j.description, j.salary_text,
             j.posted_at.isoformat() if j.posted_at else None, j.remote_mode, json.dumps(j.sources), json.dumps(j.urls), now()),
        )
        self.x("INSERT INTO job_sources(job_id,source,raw,fetched_at) VALUES(?,?,?,?)", (j.id, j.source, json.dumps(j.raw, default=str), now()))

    def get_job(self, job_id: str) -> Job | None:
        r = self.q("SELECT * FROM jobs WHERE id=?", (job_id,))
        return self._job(r[0]) if r else None

    def list_jobs(self) -> list[Job]:
        return [self._job(r) for r in self.q("SELECT * FROM jobs ORDER BY first_seen DESC")]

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
    def log_decision(self, actor: str, action: str, target: str, verdict: str, reason: str, trace_id: str = "", dry_run: bool | None = None) -> None:
        self.x(
            "INSERT INTO decisions_log(at,actor,action,target,verdict,reason,trace_id,dry_run) VALUES(?,?,?,?,?,?,?,?)",
            (now(), actor, action, target, verdict, reason, trace_id, int(self.dry_run if dry_run is None else dry_run)),
        )

    def decisions(self, limit: int = 100, dedupe: bool = False) -> list[dict]:
        rows = [dict(r) for r in self.q("SELECT * FROM decisions_log ORDER BY id DESC LIMIT ?", (limit * 3 if dedupe else limit,))]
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

    def add_approval(self, kind: str, subject: str, payload: dict, risk: str = "medium") -> str:
        aid = uuid.uuid4().hex[:8]
        self.x("INSERT INTO approvals(id,kind,subject,payload,risk,status,created_at) VALUES(?,?,?,?,?,?,?)",
               (aid, kind, subject, json.dumps(payload), risk, "pending", now()))
        return aid

    def pending_approvals(self) -> list[dict]:
        return [dict(r) | {"payload": json.loads(r["payload"])} for r in self.q("SELECT * FROM approvals WHERE status='pending' ORDER BY created_at")]

    def get_approval(self, aid: str) -> dict | None:
        r = self.q("SELECT * FROM approvals WHERE id=?", (aid,))
        return (dict(r[0]) | {"payload": json.loads(r[0]["payload"])}) if r else None

    def resolve_approval(self, aid: str, status: str) -> None:
        assert status in ("approved", "rejected")
        self.x("UPDATE approvals SET status=?, resolved_at=? WHERE id=?", (status, now(), aid))

    # ---- applications
    def create_application(self, job_id: str, tier: str, resume_version: str, channel: str, dry_run: bool, status: str = "applied") -> str:
        aid = uuid.uuid4().hex[:8]
        self.x("INSERT INTO applications(id,job_id,status,tier,resume_version,channel,dry_run,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
               (aid, job_id, status, tier, resume_version, channel, int(dry_run), now(), now()))
        self.add_event(aid, "created", status)
        return aid

    def has_application(self, job_id: str) -> bool:
        return bool(self.q("SELECT 1 FROM applications WHERE job_id=?", (job_id,)))

    def set_status(self, application_id: str, status: str, detail: str = "") -> None:
        self.x("UPDATE applications SET status=?, updated_at=? WHERE id=?", (status, now(), application_id))
        self.add_event(application_id, "status", f"{status} {detail}".strip())

    def add_event(self, application_id: str, kind: str, detail: str) -> None:
        self.x("INSERT INTO application_events(application_id,kind,detail,at) VALUES(?,?,?,?)", (application_id, kind, detail, now()))

    def applications(self, real_only: bool = False) -> list[dict]:
        where = "WHERE a.dry_run=0 AND a.status!='dry_run'" if real_only else ""
        return [dict(r) for r in self.q(
            f"SELECT a.*, j.title, j.company, j.url FROM applications a JOIN jobs j ON j.id=a.job_id {where} ORDER BY a.updated_at DESC")]

    def applications_today(self, tier: str | None = None) -> int:
        day = now()[:10]
        if tier:
            r = self.q("SELECT COUNT(*) c FROM applications WHERE created_at LIKE ? AND tier=? AND dry_run=0", (day + "%", tier))
        else:
            r = self.q("SELECT COUNT(*) c FROM applications WHERE created_at LIKE ? AND dry_run=0", (day + "%",))
        return r[0]["c"]

    # ---- runs / llm cost
    def record_llm_call(self, run_id: str, model: str, purpose: str, in_t: int, out_t: int, cost: float, prompt_hash: str) -> None:
        self.x("INSERT INTO llm_calls(id,run_id,at,model,purpose,in_tokens,out_tokens,cost_usd,prompt_hash) VALUES(?,?,?,?,?,?,?,?,?)",
               (uuid.uuid4().hex[:10], run_id, now(), model, purpose, in_t, out_t, cost, prompt_hash))

    def cost_today(self) -> float:
        r = self.q("SELECT COALESCE(SUM(cost_usd),0) c FROM llm_calls WHERE at LIKE ?", (now()[:10] + "%",))
        return float(r[0]["c"])
