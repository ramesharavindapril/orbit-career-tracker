# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from dataclasses import dataclass

from .db import Store
from .facts import Profile
from .models import Job, Score


@dataclass
class PolicyConfig:
    min_fit_to_apply: int = 60
    tier_a_daily_cap: int = 20
    tier_b_daily_cap: int = 12
    tier_b_auto: bool = False  # default OFF: handoff one-tap link instead of auto-applying
    auto_send_routine_replies: bool = False  # conservative default: draft & approve


@dataclass
class Decision:
    verdict: str  # allow | dry_run | needs_approval | handoff | deny
    reason: str
    approval_id: str | None = None


SENSITIVE_REPLY_TERMS = ("salary", "ctc", "compensation", "offer", "negotiat", "competing", "notice buyout", "current pay")


class PolicyEngine:
    """Deterministic guardrails enforced in Python outside the LLM."""

    def __init__(self, store: Store, profile: Profile, cfg: PolicyConfig | None = None):
        self.store = store
        self.profile = profile
        self.cfg = cfg or PolicyConfig()

    def check_apply(self, job: Job, score: Score, tier: str = "A", trace_id: str = "", owner_approved: bool = False) -> Decision:
        if self.store.killed:
            return self._log("apply", job.id, "deny", "Kill switch is active", trace_id)

        if any(b.lower() in job.company.lower() for b in self.profile.blocklist_companies):
            return self._log("apply", job.id, "deny", "Company is on blocklist", trace_id)

        if self.store.has_application(job.id):
            return self._log("apply", job.id, "deny", "Duplicate: already applied to this company+role", trace_id)

        if not owner_approved and score.fit < self.cfg.min_fit_to_apply:
            return self._log("apply", job.id, "deny", f"Fit {score.fit} below threshold {self.cfg.min_fit_to_apply}", trace_id)

        if tier == "B" and not self.cfg.tier_b_auto:
            return self._log("apply", job.id, "handoff", "Tier B auto-apply disabled; prepare one-tap handoff", trace_id)

        cap = self.cfg.tier_a_daily_cap if tier == "A" else self.cfg.tier_b_daily_cap
        if self.store.applications_today(tier) >= cap:
            return self._log("apply", job.id, "deny", f"Tier {tier} daily cap ({cap}) reached", trace_id)

        if self.store.dry_run:
            return self._log("apply", job.id, "dry_run", "Dry-run active: would submit application", trace_id)

        return self._log("apply", job.id, "allow", f"Tier {tier} policy checks passed", trace_id)

    def check_reply(self, thread_id: str, subject: str, draft: str, category: str, trace_id: str = "") -> Decision:
        if self.store.killed:
            return self._log("reply", thread_id, "deny", "Kill switch is active", trace_id)

        text = f"{subject} {draft}".lower()
        if any(term in text for term in SENSITIVE_REPLY_TERMS) or category in ("needs_human", "offer"):
            aid = self.store.add_approval("reply", subject, {"thread_id": thread_id, "draft": draft}, risk="high")
            return self._log("reply", thread_id, "needs_approval", "Sensitive reply requires owner approval", trace_id, aid)

        if not self.cfg.auto_send_routine_replies:
            aid = self.store.add_approval("reply", subject, {"thread_id": thread_id, "draft": draft}, risk="low")
            return self._log("reply", thread_id, "needs_approval", "Routine auto-send disabled; queued for approval", trace_id, aid)

        if self.store.dry_run:
            return self._log("reply", thread_id, "dry_run", "Dry-run active: would send routine reply", trace_id)

        return self._log("reply", thread_id, "allow", "Routine low-risk reply allowed", trace_id)

    def _log(self, action: str, target: str, verdict: str, reason: str, trace_id: str, approval_id: str | None = None) -> Decision:
        self.store.log_decision("policy", action, target, verdict, reason, trace_id=trace_id)
        return Decision(verdict=verdict, reason=reason, approval_id=approval_id)
