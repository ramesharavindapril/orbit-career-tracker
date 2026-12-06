# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from dataclasses import dataclass

from .models import Job, Score


@dataclass
class RouteDecision:
    action: str  # auto_apply | referral_first | direct_outreach | skip
    reason: str
    outreach_draft: str = ""
    flags: list[str] | None = None


def route_job(job: Job, score: Score, known_connections: set[str] | None = None) -> RouteDecision:
    if score.fit < 50:
        return RouteDecision(action="skip", reason=f"Low fit ({score.fit})")

    flags: list[str] = []
    if job.posted_at and (job.posted_at.year < 2026):
        flags.append("possible_stale_listing")

    conns = {c.lower() for c in (known_connections or set())}
    if job.company.lower() in conns:
        draft = (
            f"Hi [Name], I saw the {job.title} opening at {job.company} and would love a quick referral. "
            f"I have 7+ yrs as Senior SDET (Playwright, TypeScript, AWS EKS CI/CD gates). "
            f"Portfolio: https://ramesharavindapril.github.io/sdet-portfolio/"
        )
        return RouteDecision(action="referral_first", reason="Warm connection available at company", outreach_draft=draft, flags=flags)

    if any(h in job.url.lower() for h in ("greenhouse.io", "lever.co", "ashbyhq.com")) and score.fit >= 70:
        return RouteDecision(action="auto_apply", reason="Tier A ATS with strong fit", flags=flags)

    draft = (
        f"Hi [Hiring Manager], I applied for {job.title} at {job.company}. "
        f"Portfolio: https://ramesharavindapril.github.io/sdet-portfolio/ | CI Repo: https://github.com/ramesharavindapril/playwright-ci-quality-gates"
    )
    return RouteDecision(action="direct_outreach", reason="Apply + direct hiring manager outreach", outreach_draft=draft, flags=flags)


def flag_ghost_job(job: Job) -> list[str]:
    """Flag potential ghost/low-signal listings before spending apply caps."""
    flags: list[str] = []
    if job.posted_at and job.posted_at.year < 2026:
        flags.append("stale_listing")
    if len((job.description or "").strip()) < 40:
        flags.append("thin_description")
    if not job.salary_text:
        flags.append("salary_undisclosed")
    return flags
