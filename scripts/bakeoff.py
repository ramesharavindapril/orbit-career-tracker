"""Source bake-off script: measures coverage, relevance, and duplicates across sources."""
from __future__ import annotations

import json
import pathlib

from jarvis.config import Settings
from jarvis.dedupe import dedupe
from jarvis.facts import Profile
from jarvis.models import SearchQuery
from jarvis.scoring import score_rules
from jarvis.sources import AshbySource, GreenhouseSource, LeverSource, LoopCVSource


def run_bakeoff(greenhouse_boards: list[str] | None = None, lever_boards: list[str] | None = None) -> dict:
    s = Settings.load()
    profile = Profile.load(s.profile_path)
    q = SearchQuery()
    sources = [
        GreenhouseSource(greenhouse_boards or ["browserstack", "postman"]),
        LeverSource(lever_boards or []),
        AshbySource([]),
        LoopCVSource(),
    ]
    report = {}
    all_jobs = []
    for src in sources:
        fetched = src.fetch(q)
        scored = [score_rules(j, profile) for j in fetched]
        relevant = [sc for sc in scored if sc.fit >= 60]
        report[src.name] = {
            "found": len(fetched),
            "relevant": len(relevant),
            "relevant_pct": round(100 * len(relevant) / len(fetched), 1) if fetched else 0.0,
        }
        all_jobs.extend(fetched)
    merged = dedupe(all_jobs)
    report["total_raw"] = len(all_jobs)
    report["total_deduped"] = len(merged)
    return report


if __name__ == "__main__":
    out = run_bakeoff()
    path = pathlib.Path("data/bakeoff_report.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
