# Jarvis — Personal Job-Hunt Agent: Complete Design

Human-in-the-loop job-hunt agent with a dashboard, reachable on Telegram and WhatsApp.
Owner: Ramesh Aravind (Senior SDET, Bengaluru). Deadline pressure: current role ends 31 Dec 2026.

## 1. Principles
1. **Policy in code, not prompts.** Every side effect goes through `PolicyEngine`. The LLM only proposes.
2. **Facts sheet is the only source of truth about the user.** Unknown form question => pause + ask. Never guess CTC, notice, visa.
3. **Untrusted input.** Job posts and recruiter emails never trigger tools or change settings. Injection attempts are logged and flagged.
4. **Dry-run by default**, global kill switch, full audit log (`decisions_log`) with reason and trace id.
5. **Adapters behind Protocols**, contract-tested; one canonical `Job` record with dedupe.
6. **Cost guards:** keyword pre-filter, cached scores, cheap model for scoring/parsing, stronger for drafting.
7. **Privacy:** third parties get a trimmed profile; phone/CTC only when a form requires it and policy allows.

## 2. Decisions (fixed)
- Backend: Python, FastAPI, SQLite (Postgres-ready), Pydantic, APScheduler, Playwright (Python).
- LLM: provider interface, `anthropic` and `gemini` selectable in config; `fake` provider for tests/offline.
- Channels: Telegram bot first (fully tested); WhatsApp Cloud API adapter built, activates when Meta credentials are provided. Both behind `Notifier`.
- Dashboard: FastAPI-served, server-rendered (Jinja + HTMX + SSE), dark-first, mobile-responsive PWA. (Next.js deferred; API is JSON-first so a Next.js frontend can be added later.)
- Gmail via official Google APIs (polling in dev); job-alert parsing is the safe way to "monitor" LinkedIn/Naukri.
- Tiering: Tier A (company ATS forms: Greenhouse/Lever/Ashby) auto-apply when policy allows. Tier B (LinkedIn Easy Apply/Naukri) is **handoff by default** (prepare package + one-tap link); `auto` mode exists behind config with low caps and stops on any challenge. Default OFF.

## 3. Architecture
```
Triggers: Scheduler | Gmail/portal events | Telegram/WhatsApp webhook
        -> Orchestrator (LLM tool-use loop, proposes actions)
        -> POLICY LAYER (plain Python)
              allowed + low risk -> execute -> log -> receipt
              high risk / blocked / low confidence -> approval card
        -> Adapters: Sources | Appliers | Notifiers | Calendar | Email
        -> State DB + audit log + traces
```
Package layout: `src/jarvis/{models,db,config,sources,scoring,policy,llm,notify,gmail,triage,interviews,resume,apply,routing,analytics,agent,api,web,evals}`.

## 4. Data model (SQLite)
`jobs`, `job_sources` (raw per-source), `scores`, `applications`, `application_events`, `resumes` (versions), `recruiters`, `threads`, `interviews`, `prep_packs`, `debriefs`, `policies`, `decisions_log`, `approvals`, `runs` (cost), `facts_sheet`, `kv` (kill switch, dry-run).

## 5. Policy layer
- Tiers A/B, min fit score, daily/weekly caps per platform, dedupe (company+role), company blocklist.
- Facts-sheet gating; resume tailoring never fabricates (reviewer step checks claims vs base resume, shows diff).
- Recruiter replies: auto-send only routine (interest, availability). Salary/negotiation/competing offers/unusual => approval.
- Kill switch: `STOP` command or UI button; enforced in `PolicyEngine.check` before any action.
- Dry-run ON by default; actions recorded as `would_do`.

## 6. Features (all phases)
Fit scoring; morning digest with Apply/Skip/Details; application tracker auto-updated from Gmail; recruiter triage + drafts; interview detection + calendar + prep pack; resume tailoring with diff + ATS keyword check; routing (apply/referral/outreach/skip); referral finder + outreach drafts; source bake-off; resume A/B; follow-up nudges; interview mock/debrief; skill-gap radar; offer comparator; ghost-job flags; weekly report; NL queries; skip-learning; post-job reuse hooks.

## 7. Channel UX
Digest = summary + up to 5 job cards with Apply/Skip/Details. Commands: `STOP`, `status`, `pending`, `apply 1,3`, `skip 2`, free text. Priorities: interview invite = immediate; digest = routine; low-value recruiter = silent.
WhatsApp: business-initiated messages outside 24h need an approved template.

## 8. Dashboard
Pages: Command Center, Approvals, Jobs (+drawer), Pipeline (kanban), Inbox, Interviews, Agent Console (live SSE), Sources & Experiments, Analytics, Settings & Policy. Dark-first (#0B0F14 / #121821 / #1A2230), accent cyan #22D3EE, violet for AI suggestions, WCAG AA, keyboard nav, reduced-motion respected.

## 9. Testing and evals
Golden datasets (JDs, recruiter emails), policy tests (caps, kill switch, no-invention), prompt-injection tests, adapter contract tests, Playwright E2E for dashboard, cost/trace observability.

## 10. Agent kit
`jarvis.kit` exposes the scheduler, notifier loop, policy engine, LLM cost/trace layer for reuse in other projects (e.g. approve-before-publish pipelines).

## 11. Inputs required from the owner (cannot be done by the agent)
See `docs/INPUTS_NEEDED.md`.
