# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import re

from .analytics import find_stale_applications, skill_gap_radar
from .db import Store


def answer_pipeline_query(question: str, store: Store) -> str:
    """Answer natural-language queries over the job pipeline deterministically."""
    q = (question or "").lower().strip()
    if "replied" in q or "stale" in q or "no reply" in q or "days" in q:
        m = re.search(r"(\d+)\s*days?", q)
        days = int(m.group(1)) if m else 7
        stale = find_stale_applications(store, days=days)
        if not stale:
            return f"No un-replied applications older than {days} days."
        names = ", ".join(f"{r['company']} ({r['title']})" for r in stale[:6])
        return f"{len(stale)} application(s) with no reply in {days}+ days: {names}"

    if "missing" in q or "skill" in q or "gap" in q:
        gaps = skill_gap_radar(store, limit=5)
        if not gaps:
            return "No skill gaps recorded yet."
        return "Top missing skills in JDs: " + ", ".join(f"{k} ({v})" for k, v in gaps)

    if "interview" in q:
        ivs = store.q("SELECT company, title, starts_at FROM interviews ORDER BY starts_at")
        if not ivs:
            return "No interviews scheduled yet."
        return "Interviews: " + "; ".join(f"{r['company']} {r['title']} @ {r['starts_at']}" for r in ivs[:5])

    apps = store.applications(real_only=True)
    sim_count = len(store.applications()) - len(apps)
    by_status: dict[str, int] = {}
    for a in apps:
        by_status[a["status"]] = by_status.get(a["status"], 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(by_status.items())) or "none"
    sim_note = f" + {sim_count} dry-run simulated" if sim_count else ""
    return f"Pipeline: {len(apps)} applied ({summary}){sim_note}."
