# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from .db import Store


def source_bakeoff_stats(store: Store) -> list[dict]:
    rows = store.q("SELECT source, COUNT(*) AS found FROM jobs GROUP BY source")
    out = []
    for r in rows:
        src = r["source"]
        apps = store.q("SELECT COUNT(*) c FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.source=? AND a.dry_run=0 AND a.status!='dry_run'", (src,))[0]["c"]
        replies = store.q("SELECT COUNT(*) c FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.source=? AND a.dry_run=0 AND a.status IN ('screening','interview','offer')", (src,))[0]["c"]
        out.append({"source": src, "found": r["found"], "applications": apps, "replies": replies})
    return out


def skill_gap_radar(store: Store, limit: int = 10) -> list[tuple[str, int]]:
    import json
    cnt: Counter[str] = Counter()
    for r in store.q("SELECT missing FROM scores"):
        for sk in json.loads(r["missing"] or "[]"):
            cnt[sk] += 1
    return cnt.most_common(limit)


def find_stale_applications(store: Store, days: int = 7) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return [dict(r) for r in store.q(
        "SELECT a.*, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status='applied' AND a.dry_run=0 AND a.updated_at < ?",
        (cutoff,),
    )]


def compare_offers(offers: list[dict]) -> list[dict]:
    """Compare offers using TDD v1.2 Year-1 Guaranteed Cash formula (LPA).

    Year1_Guaranteed_Cash = Fixed + Joining_Bonus + Guaranteed_Reimbursements - Employee_Buyout_Cost
    (Assumes 12-month stay without clawback; Variable and Employer PF are excluded from guaranteed cash.)
    """
    ranked = []
    for o in offers:
        fixed = float(o.get("fixed_lpa", 0))
        var = float(o.get("variable_lpa", 0))
        jb = float(o.get("joining_bonus_lpa", 0))
        reimb = float(o.get("reimbursements_lpa", 0))
        emp_pf = float(o.get("employer_pf_lpa", 0))
        buyout = float(o.get("employee_buyout_lpa", o.get("notice_buyout_lpa", 0)))
        guaranteed = round(fixed + jb + reimb - buyout, 2)
        year1 = round(fixed + var + jb + reimb - buyout, 2)
        ranked.append(
            o
            | {
                "year1_guaranteed_cash_lpa": guaranteed,
                "year1_total_lpa": year1,
                "excluded_variable_lpa": var,
                "excluded_employer_pf_lpa": emp_pf,
                "fixed_pct": round(100 * fixed / max(year1, 0.01), 1),
            }
        )
    return sorted(ranked, key=lambda x: (x["year1_guaranteed_cash_lpa"], x["year1_total_lpa"]), reverse=True)


def learn_from_skip(company: str, title: str, reason: str, store: Store) -> dict:
    """Persist skip patterns (e.g. 'onsite', 'service') to refine future scoring."""
    import json
    raw = store.kv_get("skip_patterns") or "{}"
    patterns: dict[str, int] = json.loads(raw)
    for token in (company.lower(), *(reason.lower().split())):
        if len(token) > 2:
            patterns[token] = patterns.get(token, 0) + 1
    store.kv_set("skip_patterns", json.dumps(patterns))
    return patterns
