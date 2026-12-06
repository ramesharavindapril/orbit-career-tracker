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
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT, display_name TEXT, telegram_chat_id TEXT,
  telegram_link_code TEXT, created_at TEXT, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS user_configs (user_id TEXT PRIMARY KEY, policy_json TEXT, facts_json TEXT,
  preferences_json TEXT, blocklist_json TEXT, daily_cost_cap_usd REAL DEFAULT 2.0, dry_run INTEGER DEFAULT 1, updated_at TEXT);
CREATE TABLE IF NOT EXISTS user_secrets (user_id TEXT, provider TEXT, encrypted_blob TEXT, scopes TEXT, updated_at TEXT,
  PRIMARY KEY (user_id, provider));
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
        self.x(
            "INSERT OR IGNORE INTO users(id, email, display_name, created_at) VALUES('local', 'local@orbit.dev', 'Local User', ?)",
            (now(),),
        )
        self.x(
            "INSERT OR IGNORE INTO user_configs(user_id, policy_json, facts_json, preferences_json, blocklist_json, daily_cost_cap_usd, dry_run, updated_at) "
            "VALUES('local', '{}', '{}', '{}', '[]', 2.0, 1, ?)",
            (now(),),
        )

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
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET description=excluded.description,"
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

    def has_application(self, job_id: str, user_id: str = "local") -> bool:
        return bool(self.q("SELECT 1 FROM applications WHERE job_id=? AND user_id=?", (job_id, user_id)))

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
        day = now()[:10]
        if tier:
            r = self.q("SELECT COUNT(*) c FROM applications WHERE created_at LIKE ? AND tier=? AND dry_run=0 AND user_id=?", (day + "%", tier, user_id))
        else:
            r = self.q("SELECT COUNT(*) c FROM applications WHERE created_at LIKE ? AND dry_run=0 AND user_id=?", (day + "%", user_id))
        return r[0]["c"]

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
        for tbl in ("applications", "decisions_log", "approvals", "threads", "interviews", "llm_calls", "user_secrets", "user_configs"):
            self.x(f"DELETE FROM {tbl} WHERE user_id=?", (user_id,))
        self.x("UPDATE users SET deleted_at=?, telegram_chat_id=NULL, telegram_link_code=NULL WHERE id=?", (now(), user_id))
