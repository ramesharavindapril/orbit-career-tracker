-- Orbit Phase 2 PostgreSQL Schema, FORCE RLS & DB-Backed Job Queue (TDD v1.2)
-- Run as migration owner; runtime web/worker connects as non-owner app_user.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
    CREATE ROLE app_user NOINHERIT LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'worker_claim_role') THEN
    CREATE ROLE worker_claim_role NOINHERIT LOGIN;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS job_queue (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
  locked_until TIMESTAMPTZ,
  locked_by TEXT,
  idempotency_key TEXT,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_job_queue_claim
  ON job_queue (status, run_after)
  WHERE status = 'queued';

CREATE UNIQUE INDEX IF NOT EXISTS ux_job_queue_idem
  ON job_queue (user_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL AND idempotency_key <> '';

CREATE TABLE IF NOT EXISTS deletion_tombstones (
  user_id TEXT PRIMARY KEY,
  deleted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  reason TEXT NOT NULL DEFAULT 'user_request'
);

-- Partial unique index for Blocker #2 (dry-run never blocks real application)
CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_real_job
  ON applications (user_id, job_id)
  WHERE dry_run = false;

-- Enforce tenant isolation via FORCE ROW LEVEL SECURITY (TDD v1.2 Section 4.1)
DO $$
DECLARE
  tbl TEXT;
  tenant_tables TEXT[] := ARRAY[
    'jobs', 'scores', 'applications', 'facts', 'offers',
    'interviews', 'threads', 'approvals', 'llm_usage',
    'user_configs', 'user_secrets'
  ];
BEGIN
  FOREACH tbl IN ARRAY tenant_tables LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY;', tbl);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY;', tbl);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I;', tbl);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (user_id = NULLIF(current_setting(''app.user_id'', true), '''')::text) WITH CHECK (user_id = NULLIF(current_setting(''app.user_id'', true), '''')::text);',
      tbl
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO app_user;', tbl);
  END LOOP;
END $$;
