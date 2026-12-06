# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json
import re

from .db import Store
from .facts import Profile
from .llm import LLMProvider
from .models import Job, Score


def _extract_max_lpa(salary_text: str | None) -> float | None:
    if not salary_text:
        return None
    nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", salary_text)]
    return max(nums) if nums else None


def score_rules(job: Job, profile: Profile) -> Score:
    """Deterministic keyword + constraint scorer (zero LLM cost)."""
    title_l = job.title.lower()
    hay = f"{job.title} {job.description} {job.location}".lower()

    if any(b.lower() in job.company.lower() for b in profile.blocklist_companies):
        return Score(job_id=job.id, fit=0, reason="Company is on blocklist", method="rules", profile_hash=profile.hash)

    if any(bad in title_l for bad in profile.avoid_title_terms):
        return Score(job_id=job.id, fit=10, reason="Title matches avoid list", method="rules", profile_hash=profile.hash)

    matched: list[str] = []
    missing: list[str] = []
    total_w = max(sum(profile.skills.values()), 1)
    earned = 0
    for skill, weight in profile.skills.items():
        if skill.lower() in hay:
            matched.append(skill)
            earned += weight
        else:
            missing.append(skill)

    denom = min(total_w, 24 if len((job.description or "").strip()) < 300 else 60)
    skill_pts = min(70, round(70 * (earned / max(denom, 1))))
    title_pts = 20 if any(t in title_l for t in profile.target_titles) else 8
    loc_pts = 10 if (not job.location or any(l in job.location.lower() for l in profile.locations)) else 0

    max_lpa = _extract_max_lpa(job.salary_text)
    if max_lpa is not None and profile.min_ctc_lpa and max_lpa < profile.min_ctc_lpa:
        return Score(
            job_id=job.id,
            fit=min(35, skill_pts),
            reason=f"Listed max CTC ({max_lpa:g} LPA) below {profile.min_ctc_lpa:g} LPA target",
            matched=matched,
            missing=missing[:5],
            method="rules",
            profile_hash=profile.hash,
        )

    fit = min(100, skill_pts + title_pts + loc_pts)
    reason = f"Matched {', '.join(matched[:4])}" if matched else "Low keyword overlap"
    return Score(
        job_id=job.id,
        fit=fit,
        reason=reason,
        matched=matched,
        missing=missing[:5],
        method="rules",
        profile_hash=profile.hash,
    )


def score_job(job: Job, profile: Profile, store: Store, llm: LLMProvider | None = None, llm_threshold: int = 40) -> Score:
    """Cached fit scoring: rules pre-filter first, optional cheap LLM pass for promising roles."""
    cached = store.get_score(job.id, profile.hash)
    if cached:
        return cached

    base = score_rules(job, profile)
    if llm is None or base.fit < llm_threshold:
        store.save_score(base)
        return base

    prompt = (
        f"Score fit (0-100) for a Senior SDET (7+ YoE, Playwright, TypeScript, Python, CI/CD, 32+ LPA, Bengaluru Hybrid/Remote).\n"
        f"Title: {job.title}\nCompany: {job.company}\nLocation: {job.location}\nSalary: {job.salary_text}\n"
        f"JD snippet: {job.description[:1200]}\n"
        f'Return strict JSON: {{"fit": int, "reason": "1-line reason", "matched": [...], "missing": [...]}}'
    )
    try:
        raw = llm.complete(prompt, tier="cheap", purpose="score")
        m = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(m.group(0) if m else raw)
        # Blend deterministic rules + LLM to keep scores grounded
        blended = round(0.45 * base.fit + 0.55 * int(data.get("fit", base.fit)))
        sc = Score(
            job_id=job.id,
            fit=max(0, min(100, blended)),
            reason=str(data.get("reason", base.reason))[:180],
            matched=list(dict.fromkeys(base.matched + data.get("matched", [])))[:8],
            missing=list(data.get("missing", base.missing))[:5],
            method="llm",
            profile_hash=profile.hash,
        )
    except Exception:
        sc = base

    store.save_score(sc)
    return sc
