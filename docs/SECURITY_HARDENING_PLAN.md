# Orbit — Security & IP Hardening Implementation Plan

> Linked from **Orbit PRD v2.1 (Section 7)**. This document tracks engineering execution tasks; normative requirements and acceptance criteria live in the PRD.

## 1. Repo Hygiene & Licensing
- [x] Confirm GitHub repo visibility is Private.
- [x] Add proprietary `LICENSE` ("All rights reserved"), `SECURITY.md`, and `CONTRIBUTING.md`.
- [x] Run idempotent `scripts/add_copyright_headers.py` across `src/jarvis/*.py`.
- [x] Verify `.gitignore` and `.dockerignore` exclude `.env`, `secrets/`, `data/*.sqlite`, `evals/`, and `*.log`.
- [x] Add `gitleaks` pre-commit hook (`.pre-commit-config.yaml`) and CI workflow (`.github/workflows/ci.yml`).
- [ ] Rotate any real credentials if ever flagged in git history (current scan flagged only unit-test dummy strings).

## 2. Server-Side Logic & Headers
- [x] Audit `dashboard.html` and API responses so prompts, scoring weights/tables, and model pricing remain server-side.
- [x] Enforce security headers middleware (`X-Content-Type-Options: nosniff`, `Referrer-Policy`, `CSP`, `Cache-Control: no-store` on `/api/*`).
- [x] Add `SecretRedactingFilter` and `contains_sensitive_leak()` regression tests.

## 3. Abuse Controls, Legal & Monitoring
- [x] Enforce per-user and per-IP rate limiting (`429`) and bulk-access detection (`bulk_access` audit log).
- [x] Add legal templates (`docs/legal/*`, marked **needs lawyer review**) and `docs/TRADEMARK_CHECKLIST.md`.
- [x] Add consent versioning (`/api/legal/status`, `/api/legal/accept`), internal canary markers, and `/api/admin/security-report`.
