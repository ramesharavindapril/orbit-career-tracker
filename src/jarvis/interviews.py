# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from .db import Store, now


def create_ics(title: str, company: str, starts_at_iso: str, duration_min: int = 45, location: str = "") -> str:
    dt = datetime.fromisoformat(starts_at_iso.replace("Z", "+00:00")).astimezone(timezone.utc)
    end = dt + timedelta(minutes=duration_min)
    fmt = "%Y%m%dT%H%M%SZ"
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Jarvis//JobAgent//EN\r\nBEGIN:VEVENT\r\n"
        f"UID:{uuid.uuid4().hex}@jarvis.local\r\n"
        f"DTSTAMP:{datetime.now(timezone.utc).strftime(fmt)}\r\n"
        f"DTSTART:{dt.strftime(fmt)}\r\nDTEND:{end.strftime(fmt)}\r\n"
        f"SUMMARY:{title} — {company}\r\nLOCATION:{location}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def detect_and_schedule_interview(
    company: str,
    title: str,
    email_body: str,
    store: Store,
    job_id: str | None = None,
    thread_id: str | None = None,
    calendar_event_id: str = "",
    starts_at_iso: str | None = None,
    user_id: str = "local",
) -> dict:
    m_link = re.search(r"https?://(?:meet\.google\.com|[\w.-]*zoom\.us)/\S+", email_body)
    link = m_link.group(0) if m_link else ""
    starts = starts_at_iso or (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0).isoformat()
    mode = "video" if link else "onsite/tbd"
    ics = create_ics(title, company, starts, location=link or "Bengaluru")

    if calendar_event_id:
        existing = store.q(
            "SELECT id FROM interviews WHERE user_id=? AND calendar_event_id=?",
            (user_id, calendar_event_id),
        )
        if existing:
            iid = existing[0]["id"]
            store.x(
                "UPDATE interviews SET starts_at=?, mode=?, link=?, status='rescheduled', calendar_ref=? WHERE id=?",
                (starts, mode, link, ics, iid),
            )
            return {"id": iid, "company": company, "title": title, "starts_at": starts, "link": link, "rescheduled": True}

    iid = uuid.uuid4().hex[:8]
    store.x(
        "INSERT INTO interviews(id,job_id,company,title,starts_at,mode,link,status,thread_id,calendar_ref,user_id,calendar_event_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (iid, job_id or "", company, title, starts, mode, link, "scheduled", thread_id or "", ics, user_id, calendar_event_id),
    )
    prep = generate_prep_pack(iid, company, title, store)
    return {"id": iid, "company": company, "title": title, "starts_at": starts, "link": link, "prep": prep, "rescheduled": False}


def generate_prep_pack(interview_id: str, company: str, title: str, store: Store) -> str:
    content = (
        f"# Prep Pack: {title} @ {company}\n\n"
        "## Key STAR Stories (from verified base resume)\n"
        "- **StreamGuard (Hinge Health):** Automated 34 manual video QA checks using Python, OpenCV, Whisper, FFmpeg, Temporal on AWS EKS.\n"
        "- **Testing 2.0 4-Layer CI/CD Gates:** Cut regression detection from 4 days to <30 min across 200+ daily CI runs; flake rate ~10%+ -> <0.5%.\n"
        "- **Adobe Admin Console:** Built REST Assured & Postman contract suites catching 3 critical mismatches; Jenkins CI cut manual QA by 30%.\n\n"
        "## Questions to Ask\n"
        "1. How do engineering and QA share ownership of CI/CD release gates and flake budgets?\n"
        "2. What are the biggest quality/reliability bottlenecks over the next 2 quarters?\n"
    )
    store.x("INSERT OR REPLACE INTO prep_packs(interview_id,content,created_at) VALUES(?,?,?)", (interview_id, content, now()))
    return content


def log_debrief(interview_id: str, notes: str, store: Store) -> None:
    store.x("INSERT INTO debriefs(interview_id,text,created_at) VALUES(?,?,?)", (interview_id, notes, now()))


def generate_mock_questions(title: str, company: str) -> list[str]:
    return [
        f"For {title} at {company}: Walk through how you designed the 4-layer CI/CD quality gates and cut flake rate from ~10%+ to <0.5%.",
        "How did you architect StreamGuard on Temporal + AWS EKS so 34 video QA checks run reliably without blocking releases?",
        "Show how you structure Playwright fixtures, TypeScript types, and OpenAPI contract checks to catch regressions before staging.",
    ]


def generate_thank_you_draft(company: str, interviewer: str = "Team", role: str = "Senior SDET") -> str:
    return (
        f"Hi {interviewer},\n\n"
        f"Thank you for taking the time to speak with me today about the {role} role at {company}. "
        "I enjoyed discussing your quality engineering roadmap and CI/CD architecture, and I'm excited about the opportunity to contribute.\n\n"
        "Best regards,\nRamesh Aravind"
    )


MOCK_BANK: dict[str, list[str]] = {
    "Playwright & UI Architecture": [
        "How did you migrate from single-threaded Selenium to parallel Playwright + Cypress across Chrome, Firefox, and Safari without inflating flake rates?",
        "How do you design Playwright fixtures, auth state reuse, and locators so 500+ E2E tests stay maintainable across squads?",
    ],
    "CI/CD & Flake Control": [
        "Walk through your 4-layer CI/CD pipeline (22 checks, 200+ daily runs). How did you cut flake rate from ~10%+ to <0.5% without masking real bugs?",
        "How do you structure mutation testing and OpenAPI schema gates in GitHub Actions so CI stays under 10 minutes?",
    ],
    "API & Contract Testing": [
        "At Adobe, you caught 3 critical contract mismatches before production. How do you design contract and API fuzzing tests across microservices?",
        "How do you validate Kafka event-driven flows and Prisma/PostgreSQL state integrity in automated tests?",
    ],
    "System Design (StreamGuard)": [
        "Design StreamGuard from scratch: how do Temporal workflows, OpenCV, Whisper, FFmpeg, and AWS EKS coordinate 34 checks reliably?",
        "Tell me about the Next-Gen StreamGuard RFC and how you caught the InsightFace non-commercial license issue.",
    ],
    "Performance & Observability (k6/Datadog)": [
        "How do you integrate k6 latency/load thresholds with Datadog and Sentry signals as automated release gates?",
        "A p95 API regression slips into staging under load—how do you isolate whether it's DB/Prisma, Kafka lag, or service code?",
    ],
    "Behavioral / STAR": [
        "Tell me about a time you pushed back on a release or mentored junior SDETs through a high-pressure quality bottleneck.",
        "Why are you looking to move from vendor/contract roles into a direct full-time Senior/Lead SDET seat?",
    ],
}


def strip_llm_preamble(text: str) -> str:
    """Strip common LLM conversational preambles, dividers, and code fences."""
    t = (text or "").strip()
    t = re.sub(r"^```[\w-]*\s*|\s*```$", "", t, flags=re.S).strip()
    t = re.sub(
        r"^(?:here(?:'s| is)\s+(?:your|an?|the)\s+[^:\n]{0,60}:\s*)+",
        "",
        t,
        flags=re.I,
    ).strip()
    t = re.sub(r"^[-*_]{3,}\s*", "", t).strip()
    t = re.sub(r"\s*[-*_]{3,}$", "", t).strip()
    return t


def generate_mock_question(role: str, category: str, company: str = "", llm=None) -> dict:
    bank = MOCK_BANK.get(category, MOCK_BANK["CI/CD & Flake Control"])
    fallback = bank[0]
    if company:
        fallback = f"[{company} · {role}] {fallback}"
    if llm and getattr(llm, "name", "fake") != "fake":
        prompt = (
            f"You are a tough Staff/Principal SDET interviewer at {company or 'a tier-1 SaaS company'} interviewing for {role}.\n"
            f"Category: {category}.\n"
            f"Ask ONE sharp, realistic, non-trivial interview question tailored to a candidate with 7+ yrs in Playwright, TypeScript, Python, AWS EKS, k6, Datadog, and CI/CD quality gates."
        )
        try:
            q = strip_llm_preamble(llm.complete(prompt, tier="cheap", purpose="mock_question"))
            if q:
                return {"question": q, "role": role, "category": category, "company": company}
        except Exception:
            pass
    return {"question": fallback, "role": role, "category": category, "company": company}


def evaluate_mock_answer(role: str, category: str, question: str, answer: str, llm=None, store: Store | None = None) -> dict:
    import json

    ans = (answer or "").strip()
    if llm and getattr(llm, "name", "fake") != "fake" and len(ans) > 10:
        prompt = (
            f"Evaluate this {role} interview answer ({category}).\n"
            f"Question: {question}\nCandidate Answer: {ans}\n"
            'Return strict JSON: {"score": 0-100, "strengths": ["..."], "gaps": ["..."], "follow_up": "...", "improved_star": "...", "better_answer": "A concrete 3-5 sentence model answer showing how the candidate could answer this question much better with architecture + verified metrics."}'
        )
        try:
            raw = llm.complete(prompt, tier="strong", purpose="mock_eval")
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m.group(0) if m else raw)
            if "better_answer" not in data:
                data["better_answer"] = data.get("improved_star", "")
            if store:
                sc = int(data.get("score", 0))
                store.log_decision("mock_interview", category, role, f"score={sc}", f"{category} · score {sc}")
            return data
        except Exception:
            pass

    # Deterministic rubric fallback
    words = len(ans.split())
    signals = [k for k in ("playwright", "typescript", "ci", "flake", "k6", "datadog", "temporal", "eks", "metric", "%", "30", "200") if k in ans.lower()]
    score = min(95, 35 + min(30, words // 3) + len(signals) * 7)
    res = {
        "score": score,
        "strengths": [f"Referenced {s}" for s in signals[:4]] or ["Clear structure"],
        "gaps": ["Add concrete before/after metrics (e.g., 4 days -> <30 min, 200+ runs, <0.5% flake)"] if len(signals) < 3 else ["Tie outcome to business/release velocity"],
        "follow_up": "What trade-offs did you reject, and how would this scale 10x?",
        "improved_star": "Situation -> Task -> Action (architecture + policy/CI gates) -> Result (quantified impact on speed, flake rate, and compliance).",
        "better_answer": (
            f"For {category}, start with the baseline bottleneck (e.g., 4-day regression cycles and ~10%+ flake rate), "
            "then explain the 4-layer architecture you built (Playwright + contract/API checks + k6/telemetry gates on AWS EKS), "
            "and close with quantified impact: <30 min feedback across 200+ daily CI runs and <0.5% flake rate."
        ),
    }
    if store:
        store.log_decision("mock_interview", category, role, f"score={score}", f"{category} · score {score}")
    return res
