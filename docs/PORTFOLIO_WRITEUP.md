# Jarvis — Portfolio Case Study & Architecture Write-Up

**Jarvis** is a personal, human-in-the-loop job-hunt agent with a Mission Control dashboard, built in Python (FastAPI, Pydantic, SQLite, APScheduler, Playwright) and reachable on Telegram and WhatsApp.

## Why It Exists (SDET & AI Safety Engineering)
Most AI agent demos trust the LLM to call tools directly. Jarvis enforces **every guardrail in deterministic Python outside the model**:
1. **PolicyEngine (`src/jarvis/policy.py`):** Enforces daily platform caps, company blocklists, duplicate-application prevention, dry-run mode (ON by default), and a global kill switch (`STOP`).
2. **Facts-Sheet Gating (`src/jarvis/facts.py`):** Form-filling and email replies may only quote verified personal facts. Any unknown question pauses execution and asks the owner.
3. **Honest Resume Tailoring (`src/jarvis/resume.py`):** Reorders verified skills for each JD, computes a unified diff, and runs a claim-verification pass to block fabricated experience.
4. **Prompt-Injection Firewall (`src/jarvis/triage.py`):** Treats job descriptions and recruiter emails as untrusted input; flags and quarantines injection attempts before any tool or reply is proposed.
5. **Reusable Agent Kit (`src/jarvis/kit/__init__.py`):** Extracts the scheduler, notifier loop, policy engine, and LLM cost/trace tracker for reuse in other human-in-the-loop pipelines.

## Verification & Evals
- **Adapter Contract Tests:** Verify Greenhouse, Lever, Ashby, and Gmail alert parsers return canonical `Job` records.
- **Policy & Security Tests:** Verify kill switch, caps, dedupe, no-invention, and prompt-injection blocking.
- **Golden Eval Suite (`src/jarvis/evals/golden.py`):** Regression-tests JD scoring and email triage accuracy in CI.
