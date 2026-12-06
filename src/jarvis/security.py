# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import pathlib
import time
from collections import defaultdict

import yaml

from .config import ROOT
from .llm.client import redact_secrets

LEGAL_VERSIONS = {
    "terms_of_service": "1.0",
    "privacy_policy": "1.0",
    "acceptable_use": "1.0",
    "cookie_notice": "1.0",
}

SENSITIVE_LEAK_MARKERS = (
    "You are a tough Staff/Principal SDET interviewer",
    "Return strict JSON:",
    "score_rules",
    "input_price_per_1m",
    "hosted_monthly_cost_cap_usd",
)


def load_branding() -> dict:
    p = ROOT / "config" / "branding.yaml"
    if not p.exists():
        return {"name": "Orbit", "tagline": "Orbital Telemetry", "logo": "/assets/orbit-icon.svg", "domain": "orbitnet.in", "copyright": "© 2026 Orbit. All rights reserved."}
    return yaml.safe_load(p.read_text()) or {}


def canary_marker(doc_id: str) -> str:
    """Internal non-user-visible marker for recognizing unauthorized doc/sample copies."""
    digest = hashlib.sha256(f"orbit-canary:{doc_id}".encode()).hexdigest()[:12]
    return f"<!-- orb-ref:{digest} -->"


def contains_sensitive_leak(text: str) -> bool:
    s = str(text or "")
    if redact_secrets(s) != s:
        return True
    return any(m in s for m in SENSITIVE_LEAK_MARKERS)


class RateLimiterAndBulkDetector:
    """In-memory sliding-window rate limiter + bulk-access detector."""

    def __init__(self):
        self.calls: dict[str, list[float]] = defaultdict(list)
        self.distinct_targets: dict[str, list[tuple[float, str]]] = defaultdict(list)

    def check_rate(self, key: str, limit: int, window_sec: int = 60) -> bool:
        now_ts = time.monotonic()
        recent = [t for t in self.calls[key] if now_ts - t < window_sec]
        if len(recent) >= limit:
            self.calls[key] = recent
            return False
        recent.append(now_ts)
        self.calls[key] = recent
        return True

    def check_bulk_access(self, user_id: str, target_id: str, max_distinct: int = 40, window_sec: int = 60) -> bool:
        now_ts = time.monotonic()
        recent = [(t, tid) for t, tid in self.distinct_targets[user_id] if now_ts - t < window_sec]
        recent.append((now_ts, target_id))
        self.distinct_targets[user_id] = recent
        distinct = {tid for _, tid in recent}
        return len(distinct) <= max_distinct
