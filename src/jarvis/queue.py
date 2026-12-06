# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from .db import Store


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class JobQueue:
    """DB-backed job queue with lease locks, exponential backoff, dead-lettering, and kill-switch cancellation."""

    def __init__(self, store: Store):
        self.store = store
        self.store.x(
            "CREATE TABLE IF NOT EXISTS job_queue ("
            "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5, "
            "run_after TEXT NOT NULL, locked_until TEXT, locked_by TEXT, idempotency_key TEXT, last_error TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        self.store.x(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_job_queue_idem ON job_queue(user_id, idempotency_key) "
            "WHERE idempotency_key IS NOT NULL AND idempotency_key != ''"
        )

    def enqueue(self, user_id: str, kind: str, payload: dict, idempotency_key: str = "", max_attempts: int = 5) -> str:
        jid = uuid.uuid4().hex[:12]
        ts = _iso(datetime.now(timezone.utc))
        with self.store._lock:
            if idempotency_key:
                existing = self.store.conn.execute(
                    "SELECT id FROM job_queue WHERE user_id=? AND idempotency_key=?",
                    (user_id, idempotency_key),
                ).fetchone()
                if existing:
                    return existing["id"]
            self.store.conn.execute(
                "INSERT INTO job_queue(id,user_id,kind,payload,status,attempts,max_attempts,run_after,idempotency_key,created_at,updated_at) "
                "VALUES(?,?,?,?,'queued',0,?,?,?,?,?)",
                (jid, user_id, kind, json.dumps(payload), max_attempts, ts, idempotency_key, ts, ts),
            )
            self.store.conn.commit()
        return jid

    def claim_next(self, worker_id: str, lock_seconds: int = 120) -> dict | None:
        now_dt = datetime.now(timezone.utc)
        now_s = _iso(now_dt)
        lock_s = _iso(now_dt + timedelta(seconds=lock_seconds))
        with self.store._lock:
            self.store.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.store.conn.execute(
                    "SELECT * FROM job_queue WHERE (status='queued' AND run_after<=?) "
                    "OR (status='running' AND locked_until IS NOT NULL AND locked_until<=?) "
                    "ORDER BY created_at LIMIT 1",
                    (now_s, now_s),
                ).fetchone()
                if not row:
                    self.store.conn.rollback()
                    return None
                self.store.conn.execute(
                    "UPDATE job_queue SET status='running', locked_until=?, locked_by=?, attempts=attempts+1, updated_at=? WHERE id=?",
                    (lock_s, worker_id, now_s, row["id"]),
                )
                self.store.conn.commit()
                out = dict(row)
                out["attempts"] = row["attempts"] + 1
                out["payload"] = json.loads(out["payload"])
                return out
            except Exception:
                self.store.conn.rollback()
                raise

    def ack(self, job_id: str) -> None:
        self.store.x("UPDATE job_queue SET status='done', locked_until=NULL, updated_at=? WHERE id=?", (_iso(datetime.now(timezone.utc)), job_id))

    def fail(self, job_id: str, error: str, base_backoff_s: int = 15) -> str:
        row = self.store.q("SELECT attempts, max_attempts FROM job_queue WHERE id=?", (job_id,))
        if not row:
            return "missing"
        attempts = int(row[0]["attempts"])
        max_attempts = int(row[0]["max_attempts"])
        now_dt = datetime.now(timezone.utc)
        if attempts >= max_attempts:
            self.store.x(
                "UPDATE job_queue SET status='dead_letter', locked_until=NULL, last_error=?, updated_at=? WHERE id=?",
                (error[:500], _iso(now_dt), job_id),
            )
            return "dead_letter"
        delay = base_backoff_s * (2 ** max(0, attempts - 1))
        run_after = _iso(now_dt + timedelta(seconds=delay))
        self.store.x(
            "UPDATE job_queue SET status='queued', run_after=?, locked_until=NULL, last_error=?, updated_at=? WHERE id=?",
            (run_after, error[:500], _iso(now_dt), job_id),
        )
        return "queued"

    def cancel_user_jobs(self, user_id: str) -> int:
        with self.store._lock:
            cur = self.store.conn.execute(
                "UPDATE job_queue SET status='cancelled', locked_until=NULL, updated_at=? WHERE user_id=? AND status IN ('queued','running')",
                (_iso(datetime.now(timezone.utc)), user_id),
            )
            self.store.conn.commit()
            return int(cur.rowcount or 0)
