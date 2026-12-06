# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from .models import Job, Score


def render_console_digest(items: list[tuple[Job, Score]]) -> str:
    if not items:
        return "No matching jobs in digest."
    lines = [f"Jarvis Morning Digest — {len(items)} ranked matches"]
    for idx, (job, sc) in enumerate(items, 1):
        sal = job.salary_text or "CTC not disclosed"
        miss = ", ".join(sc.missing[:3]) if sc.missing else "none"
        lines.append(
            f"{idx}. [{sc.fit}/100] {job.title} @ {job.company} ({job.location or 'India'} | {sal})\n"
            f"   Why: {sc.reason} | Missing: {miss}\n"
            f"   URL: {job.url}"
        )
    return "\n".join(lines)
