from __future__ import annotations

from typing import Protocol

from ..facts import Facts
from ..models import ApplicationPackage, ApplyResult, Job


class Applier(Protocol):
    name: str

    def can_apply(self, job: Job) -> bool: ...
    def apply(self, job: Job, package: ApplicationPackage, facts: Facts, dry_run: bool = True, questions: list[str] | None = None) -> ApplyResult: ...


def answer_form_questions(questions: list[str], facts: Facts) -> tuple[dict[str, str], list[str]]:
    answers: dict[str, str] = {}
    missing: list[str] = []
    for q in questions:
        ans = facts.answer(q)
        if ans is None:
            missing.append(q)
        else:
            answers[q] = ans
    return answers, missing


class GreenhouseApplier:
    name = "greenhouse"

    def can_apply(self, job: Job) -> bool:
        return "greenhouse.io" in job.url.lower()

    def apply(self, job: Job, package: ApplicationPackage, facts: Facts, dry_run: bool = True, questions: list[str] | None = None) -> ApplyResult:
        answers, missing = answer_form_questions(questions or [], facts)
        if missing:
            return ApplyResult(ok=False, dry_run=dry_run, status="needs_input", detail="Missing facts-sheet answers", missing_answers=missing, handoff_url=job.url)
        if dry_run:
            return ApplyResult(ok=True, dry_run=True, status="prepared", detail=f"Dry-run Greenhouse package ready ({len(answers)} Qs answered)")
        return ApplyResult(ok=True, dry_run=False, status="submitted", detail="Submitted via Greenhouse applier")


class LeverApplier:
    name = "lever"

    def can_apply(self, job: Job) -> bool:
        return "lever.co" in job.url.lower()

    def apply(self, job: Job, package: ApplicationPackage, facts: Facts, dry_run: bool = True, questions: list[str] | None = None) -> ApplyResult:
        answers, missing = answer_form_questions(questions or [], facts)
        if missing:
            return ApplyResult(ok=False, dry_run=dry_run, status="needs_input", detail="Missing facts-sheet answers", missing_answers=missing, handoff_url=job.url)
        return ApplyResult(ok=True, dry_run=dry_run, status="prepared" if dry_run else "submitted", detail="Lever package ready")


class AshbyApplier:
    name = "ashby"

    def can_apply(self, job: Job) -> bool:
        return "ashbyhq.com" in job.url.lower()

    def apply(self, job: Job, package: ApplicationPackage, facts: Facts, dry_run: bool = True, questions: list[str] | None = None) -> ApplyResult:
        answers, missing = answer_form_questions(questions or [], facts)
        if missing:
            return ApplyResult(ok=False, dry_run=dry_run, status="needs_input", detail="Missing facts-sheet answers", missing_answers=missing, handoff_url=job.url)
        return ApplyResult(ok=True, dry_run=dry_run, status="prepared" if dry_run else "submitted", detail="Ashby package ready")


class TierBApplier:
    """LinkedIn / Naukri: handoff by default; gated auto mode stops immediately on any challenge."""
    name = "tier_b"

    def can_apply(self, job: Job) -> bool:
        return any(h in job.url.lower() for h in ("linkedin.com", "naukri.com"))

    def apply(self, job: Job, package: ApplicationPackage, facts: Facts, dry_run: bool = True, questions: list[str] | None = None, challenge_detected: bool = False, auto_enabled: bool = False) -> ApplyResult:
        if challenge_detected or not auto_enabled:
            return ApplyResult(ok=True, dry_run=dry_run, status="handoff", detail="One-tap handoff ready for Tier B portal", handoff_url=job.url)
        answers, missing = answer_form_questions(questions or [], facts)
        if missing:
            return ApplyResult(ok=False, dry_run=dry_run, status="needs_input", detail="Missing facts-sheet answers", missing_answers=missing, handoff_url=job.url)
        return ApplyResult(ok=True, dry_run=dry_run, status="prepared" if dry_run else "submitted", detail="Tier B gated apply")
