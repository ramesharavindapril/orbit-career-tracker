# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from rapidfuzz import fuzz

from .models import Job, canonical_url, norm

_ALIASES = {"bangalore": "bengaluru", "blr": "bengaluru", "bengaluru": "bengaluru"}


def _loc_tokens(loc: str) -> set[str]:
    return {_ALIASES.get(t, t) for t in norm(loc).split() if len(t) > 2}


def _same_place(a: str, b: str) -> bool:
    ta, tb = _loc_tokens(a), _loc_tokens(b)
    if not ta or not tb:
        return True
    return bool(ta & tb)


def _merge(into: Job, other: Job) -> None:
    for s in other.sources:
        if s not in into.sources:
            into.sources.append(s)
    for u in other.urls:
        if u not in into.urls:
            into.urls.append(u)
    if len(other.description) > len(into.description):
        into.description = other.description
    into.salary_text = into.salary_text or other.salary_text
    into.posted_at = into.posted_at or other.posted_at
    into.remote_mode = into.remote_mode or other.remote_mode


def dedupe(jobs: list[Job]) -> list[Job]:
    """Merge the same role across sources: canonical URL first, then fuzzy title+company+place."""
    out: list[Job] = []
    by_url: dict[str, Job] = {}
    for j in jobs:
        cu = canonical_url(j.url)
        if cu in by_url:
            _merge(by_url[cu], j)
            continue
        match = None
        for m in out:
            if (
                fuzz.token_set_ratio(norm(m.company), norm(j.company)) >= 90
                and fuzz.token_set_ratio(norm(m.title), norm(j.title)) >= 90
                and _same_place(m.location, j.location)
            ):
                match = m
                break
        if match:
            _merge(match, j)
            by_url[cu] = match
        else:
            out.append(j)
            by_url[cu] = j
    return out
