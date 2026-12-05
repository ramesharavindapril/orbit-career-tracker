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
) -> dict:
    m_link = re.search(r"https?://(?:meet\.google\.com|[\w.-]*zoom\.us)/\S+", email_body)
    link = m_link.group(0) if m_link else ""
    starts = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0).isoformat()
    iid = uuid.uuid4().hex[:8]
    mode = "video" if link else "onsite/tbd"
    ics = create_ics(title, company, starts, location=link or "Bengaluru")
    store.x(
        "INSERT INTO interviews(id,job_id,company,title,starts_at,mode,link,status,thread_id,calendar_ref) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (iid, job_id or "", company, title, starts, mode, link, "scheduled", thread_id or "", ics),
    )
    prep = generate_prep_pack(iid, company, title, store)
    return {"id": iid, "company": company, "title": title, "starts_at": starts, "link": link, "prep": prep}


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
