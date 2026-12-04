"""Backlog definition. Run `python tracker/backlog.py` to (re)generate tasks.json.

Existing statuses in tasks.json are preserved by task key so progress is never lost.
Tuple: (key, phase, epic, title, priority, blocked_on)
"""
import json
import pathlib

PH = {
    0: "Phase 0: Foundations + bake-off",
    1: "Phase 1: Channel loop",
    2: "Phase 2: Tracker, triage, interviews, dashboard",
    3: "Phase 3: Auto-apply + resume tailoring",
    4: "Phase 4: Routing, analytics, prep",
    5: "Phase 5: Evals, security, polish",
}

T = [
    # Phase 0
    ("skeleton", 0, "Foundation", "Project skeleton, config, pyproject, CI", "P0", ""),
    ("job-model", 0, "Foundation", "Canonical Job model + dedupe (fuzzy + canonical URL)", "P0", ""),
    ("db", 0, "Foundation", "SQLite schema + repositories for all tables", "P0", ""),
    ("facts-sheet", 0, "Foundation", "Facts sheet loader (only quotable facts) + local override", "P0", ""),
    ("llm-layer", 0, "Foundation", "LLM provider interface (anthropic, gemini, fake) + cost/trace", "P0", ""),
    ("src-ats", 0, "Sources", "Greenhouse, Lever, Ashby public-board sources", "P0", ""),
    ("src-gmail-alerts", 0, "Sources", "Job-alert email parser (LinkedIn, Naukri, Instahyre)", "P0", ""),
    ("src-loopcv", 0, "Sources", "LoopCV source adapter + bake-off script and report", "P1", "LOOPCV_API_KEY"),
    ("src-jobspy", 0, "Sources", "python-jobspy adapter (optional, ToS-flagged)", "P2", ""),
    ("contract-tests", 0, "Sources", "Adapter contract tests every source must pass", "P0", ""),
    ("scorer", 0, "Scoring", "Fit scorer: keyword pre-filter + LLM score, reason, missing skills, cache", "P0", ""),
    ("digest-console", 0, "Scoring", "Console digest renderer", "P1", ""),
    # Phase 1
    ("policy", 1, "Policy", "PolicyEngine: tiers, caps, dedupe, blocklist, kill switch, dry-run", "P0", ""),
    ("audit-log", 1, "Policy", "decisions_log + approvals queue", "P0", ""),
    ("notifier-iface", 1, "Channels", "Notifier interface + command parser (apply/skip/status/STOP)", "P0", ""),
    ("telegram", 1, "Channels", "Telegram notifier + webhook/poll handler", "P0", "TELEGRAM_BOT_TOKEN"),
    ("whatsapp", 1, "Channels", "WhatsApp Cloud API notifier + signature-verified webhook + templates", "P1", "WA credentials"),
    ("digest-flow", 1, "Channels", "Morning digest job with Apply/Skip/Details cards + approve flow", "P0", ""),
    ("scheduler", 1, "Channels", "APScheduler jobs (digest, polling, nudges) with run/cost records", "P1", ""),
    # Phase 2
    ("gmail-client", 2, "Email", "Gmail client (OAuth, poll) + label handling", "P0", "Google OAuth"),
    ("triage", 2, "Email", "Recruiter email triage classifier (interview/screen/reject/spam/needs-human)", "P0", ""),
    ("reply-drafts", 2, "Email", "Draft replies + routine auto-send rules via policy", "P1", ""),
    ("status-updates", 2, "Tracker", "Application status auto-updates from email events", "P0", ""),
    ("interviews", 2, "Interviews", "Interview detection + ICS/calendar event creation + reminders", "P0", "Google OAuth"),
    ("prep-pack", 2, "Interviews", "Prep pack generator (company brief, questions, STAR stories)", "P1", ""),
    ("api", 2, "Dashboard", "FastAPI JSON API + SSE activity stream", "P0", ""),
    ("dash-shell", 2, "Dashboard", "Dashboard shell: dark/light theme, nav, agent orb, kill switch, Cmd+K", "P0", ""),
    ("dash-command", 2, "Dashboard", "Command Center page", "P0", ""),
    ("dash-approvals", 2, "Dashboard", "Approvals queue with diff/preview, always-allow", "P0", ""),
    ("dash-jobs", 2, "Dashboard", "Jobs table + detail drawer with fit ring and reason chips", "P0", ""),
    ("dash-pipeline", 2, "Dashboard", "Pipeline kanban with drag status", "P1", ""),
    ("dash-inbox", 2, "Dashboard", "Inbox page with draft editor", "P1", ""),
    ("dash-interviews", 2, "Dashboard", "Interviews page with prep pack + debrief form", "P1", ""),
    ("dash-console", 2, "Dashboard", "Agent Console live feed", "P1", ""),
    ("dash-settings", 2, "Dashboard", "Settings and Policy page (facts, caps, integrations health)", "P1", ""),
    # Phase 3
    ("resume-tailor", 3, "Resume", "Resume tailoring (reorder/emphasize only) + diff + ATS keyword check", "P0", ""),
    ("honesty-check", 3, "Resume", "Reviewer step: verify every claim against base resume", "P0", ""),
    ("apply-iface", 3, "Apply", "Applier interface + ApplicationPackage + ApplyResult", "P0", ""),
    ("apply-greenhouse", 3, "Apply", "Tier A applier: Greenhouse (Playwright, dry-run safe)", "P0", ""),
    ("apply-lever", 3, "Apply", "Tier A applier: Lever", "P1", ""),
    ("apply-ashby", 3, "Apply", "Tier A applier: Ashby", "P1", ""),
    ("apply-tier-b", 3, "Apply", "Tier B handoff (default) + gated auto mode with challenge stop", "P1", ""),
    ("form-qa", 3, "Apply", "Form question answering strictly from facts sheet; pause+ask otherwise", "P0", ""),
    # Phase 4
    ("routing", 4, "Routing", "Route each job: auto-apply / referral / outreach / skip", "P1", ""),
    ("referral", 4, "Routing", "Referral finder + outreach drafts", "P2", ""),
    ("company-health", 4, "Routing", "Company health + ghost-job flags", "P2", ""),
    ("analytics", 4, "Analytics", "Source bake-off stats, resume A/B, funnel, weekly report", "P1", ""),
    ("nudges", 4, "Analytics", "Follow-up nudges (applied N days, no reply)", "P1", ""),
    ("mock-debrief", 4, "Prep", "Mock interview questions + debrief logging + thank-you drafts", "P2", ""),
    ("skill-gap", 4, "Prep", "Skill-gap radar from JDs and debriefs", "P2", ""),
    ("offer-compare", 4, "Prep", "Offer comparator (CTC breakdown, buyout, joining bonus)", "P2", ""),
    ("nl-query", 4, "Agent", "Natural-language queries over pipeline", "P2", ""),
    ("skip-learning", 4, "Agent", "Learn from skips to adjust scoring weights", "P2", ""),
    # Phase 5
    ("golden-sets", 5, "Quality", "Golden datasets (JDs, recruiter emails) + eval runner", "P0", ""),
    ("policy-tests", 5, "Quality", "Policy tests: caps, kill switch, no-invention, escalation", "P0", ""),
    ("injection-tests", 5, "Quality", "Prompt-injection tests for JDs/emails", "P0", ""),
    ("e2e", 5, "Quality", "Playwright E2E tests for dashboard", "P1", ""),
    ("observability", 5, "Quality", "Structured logs, traces, cost per run", "P1", ""),
    ("agent-kit", 5, "Reuse", "Extract jarvis.kit (scheduler, notifier loop, policy, cost layer)", "P2", ""),
    ("docs-demo", 5, "Docs", "README, runbook, sanitized demo data, portfolio write-up", "P1", ""),
]

here = pathlib.Path(__file__).parent
out = here / "tasks.json"
old = {}
if out.exists():
    old = {t["key"]: t for t in json.loads(out.read_text())["tasks"]}

tasks = []
for i, (key, ph, epic, title, pri, blocked) in enumerate(T, 1):
    prev = old.get(key, {})
    tasks.append({
        "id": f"JRV-{i:03d}",
        "key": key,
        "phase": ph,
        "phase_name": PH[ph],
        "epic": epic,
        "title": title,
        "priority": pri,
        "blocked_on": blocked,
        "status": prev.get("status", "todo"),
        "notes": prev.get("notes", ""),
        "issue": prev.get("issue"),
    })

out.write_text(json.dumps({"phases": PH, "tasks": tasks}, indent=2))
print(f"wrote {len(tasks)} tasks")
