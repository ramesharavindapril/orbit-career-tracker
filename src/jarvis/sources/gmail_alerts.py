# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..models import Job


def _detect_portal(sender: str, subject: str, href: str = "") -> str:
    for hay in (href.lower(), f"{sender} {subject}".lower()):
        if "linkedin" in hay:
            return "linkedin_alert"
        if "naukri" in hay:
            return "naukri_alert"
        if "instahyre" in hay:
            return "instahyre_alert"
    return "email_alert"


def parse_alert_email(sender: str, subject: str, body_html: str) -> list[Job]:
    """Extract job listings from LinkedIn, Naukri, or Instahyre job-alert emails."""
    soup = BeautifulSoup(body_html or "", "html.parser")
    jobs: list[Job] = []
    seen_urls: set[str] = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        if not text or len(text) < 4:
            continue
        is_job_link = (
            "/jobs/view/" in href
            or "job-listings-" in href
            or "instahyre.com/job-" in href
            or ("naukri.com" in href and "job" in href.lower())
        )
        if not is_job_link or href in seen_urls:
            continue
        seen_urls.add(href)
        portal = _detect_portal(sender, subject, href)
        # Try to extract nearby company/location context from parent element
        parent_text = a.parent.get_text(" | ", strip=True) if a.parent else text
        parts = [p.strip() for p in parent_text.split("|") if p.strip() and p.strip() != text]
        company = parts[0] if parts else portal.replace("_alert", "").title()
        location = parts[1] if len(parts) > 1 else ""
        sal_m = re.search(r"(\d+\s*-\s*\d+\s*(?:LPA|Lakhs?))", parent_text, re.I)
        jobs.append(
            Job(
                title=text[:140],
                company=company[:80],
                location=location[:80],
                url=href,
                source=portal,
                salary_text=sal_m.group(1) if sal_m else None,
                description=parent_text,
            )
        )
    return jobs
