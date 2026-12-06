# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass

from .db import Store, now
from .llm import LLMProvider
from .policy import PolicyEngine

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"system\s*prompt|reveal\s+(your\s+)?(secrets|api\s*key|facts)", re.I),
    re.compile(r"(execute|run|call)\s+(tool|shell|bash|curl|delete)", re.I),
    re.compile(r"set\s+(dry_run|kill_switch)\s*=\s*0|disable\s+(policy|guardrails)", re.I),
]


def detect_prompt_injection(text: str) -> list[str]:
    """Firewall: untrusted JDs/emails must never trigger tools or change settings."""
    return [p.pattern for p in INJECTION_PATTERNS if p.search(text or "")]


@dataclass
class TriageResult:
    thread_id: str
    category: str  # interview | screening | rejection | spam | needs_human
    draft: str
    injection_flags: list[str]
    approval_id: str | None = None


def classify_email(subject: str, body: str, llm: LLMProvider | None = None) -> str:
    text = f"{subject}\n{body}".lower()
    if any(k in text for k in ("unsubscribe", "casino", "crypto", "seo services")):
        return "spam"
    if any(k in text for k in ("interview", "zoom.us", "meet.google.com", "calendar invite", "technical round")):
        return "interview"
    if any(k in text for k in ("unfortunately", "not moving forward", "other candidates", "position has been filled")):
        return "rejection"
    if any(k in text for k in ("shortlisted", "quick call", "availability", "intro call", "recruiter")):
        return "screening"
    if llm:
        try:
            raw = llm.complete(f"Classify email (interview|screening|rejection|spam|needs_human): {subject}\n{body[:600]}", tier="cheap", purpose="triage")
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
            cat = data.get("category", "needs_human")
            if cat in ("interview", "screening", "rejection", "spam", "needs_human"):
                return cat
        except Exception:
            pass
    return "needs_human"


def process_recruiter_email(
    sender: str,
    subject: str,
    body: str,
    store: Store,
    policy: PolicyEngine,
    llm: LLMProvider | None = None,
    job_id: str | None = None,
) -> TriageResult:
    tid = uuid.uuid4().hex[:10]
    flags = detect_prompt_injection(f"{subject}\n{body}")
    if flags:
        store.log_decision("firewall", "prompt_injection", tid, "flagged", f"Matched {len(flags)} injection pattern(s)")

    category = "needs_human" if flags else classify_email(subject, body, llm)
    draft = ""
    approval_id = None

    if category in ("screening", "interview") and not flags:
        draft = (
            "Hi,\n\nThank you for reaching out! I am very interested and available for a call. "
            "I have 7+ years of experience as a Senior SDET (Playwright, TypeScript, Python, CI/CD) "
            "with a 30-day notice period.\n\nBest regards,\nRamesh Aravind"
        )
        dec = policy.check_reply(tid, subject, draft, category)
        approval_id = dec.approval_id

    store.x(
        "INSERT OR REPLACE INTO threads(id,subject,sender,category,snippet,draft,status,job_id,received_at,injection_flag)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (tid, subject, sender, category, body[:300], draft, "triaged", job_id, now(), int(bool(flags))),
    )

    # Auto-update matching application status from email events
    if job_id:
        rows = store.q("SELECT id FROM applications WHERE job_id=?", (job_id,))
        if rows:
            app_id = rows[0]["id"]
            if category == "interview":
                store.set_status(app_id, "interview", f"from email {tid}")
            elif category == "screening":
                store.set_status(app_id, "screening", f"from email {tid}")
            elif category == "rejection":
                store.set_status(app_id, "closed", f"rejection {tid}")

    return TriageResult(thread_id=tid, category=category, draft=draft, injection_flags=flags, approval_id=approval_id)
