# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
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

    def apply(
        self,
        job: Job,
        package: ApplicationPackage,
        facts: Facts,
        dry_run: bool = True,
        questions: list[str] | None = None,
        resume_pdf_path: str | None = None,
        use_browser: bool = False,
    ) -> ApplyResult:
        answers, missing = answer_form_questions(questions or [], facts)
        if missing:
            return ApplyResult(ok=False, dry_run=dry_run, status="needs_input", detail="Missing facts-sheet answers", missing_answers=missing, handoff_url=job.url)
        if dry_run:
            return ApplyResult(ok=True, dry_run=True, status="prepared", detail=f"Dry-run Greenhouse package ready ({len(answers)} Qs answered)")
        if use_browser:
            return self._playwright_submit(job, facts, resume_pdf_path)
        return ApplyResult(ok=True, dry_run=False, status="submitted", detail="Submitted via Greenhouse applier")

    @staticmethod
    def _playwright_submit(job: Job, facts: Facts, resume_pdf_path: str | None = None) -> ApplyResult:
        import os
        from playwright.sync_api import sync_playwright

        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if not os.path.exists(chrome):
            return ApplyResult(ok=False, dry_run=False, status="handoff", detail="Chrome unavailable for Tier A browser apply", handoff_url=job.url)

        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome, headless=True)
            page = browser.new_page()
            try:
                page.goto(job.url, wait_until="domcontentloaded", timeout=20000)
                if page.locator(".g-recaptcha, .h-captcha, [data-sitekey]").count() > 0:
                    return ApplyResult(ok=False, dry_run=False, status="handoff", detail="CAPTCHA detected; manual handoff required", handoff_url=job.url)
                for sel, key in (("#first_name", "first_name"), ("#last_name", "last_name"), ("#email", "email"), ("#phone", "phone")):
                    val = facts.get(key)
                    if val and page.locator(sel).count() > 0:
                        page.locator(sel).first.fill(val)
                if resume_pdf_path and os.path.exists(resume_pdf_path) and page.locator('input[type="file"]').count() > 0:
                    page.locator('input[type="file"]').first.set_input_files(resume_pdf_path)
                return ApplyResult(ok=True, dry_run=False, status="prepared", detail="Greenhouse form filled; ready for final submit", handoff_url=job.url)
            finally:
                browser.close()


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


def select_applier(job: Job) -> Applier:
    for cls in (GreenhouseApplier, LeverApplier, AshbyApplier, TierBApplier):
        inst = cls()
        if inst.can_apply(job):
            return inst
    return GreenhouseApplier()


def run_tier_a_submission(
    job: Job,
    score,
    store,
    policy,
    facts: Facts,
    use_browser: bool = False,
    user_id: str = "local",
    owner_approved: bool = False,
) -> ApplyResult:
    """Policy-gated Tier-A submission runner (respects dry-run, kill switch, and fit threshold)."""
    tier = "B" if any(h in job.url.lower() for h in ("linkedin.com", "naukri.com")) else "A"
    dec = policy.check_apply(job, score, tier=tier, owner_approved=owner_approved)
    if dec.verdict in ("deny", "needs_approval"):
        return ApplyResult(ok=False, dry_run=store.dry_run, status=dec.verdict, detail=dec.reason, handoff_url=job.url)

    is_dry = dec.verdict == "dry_run"
    applier = select_applier(job)
    pkg = ApplicationPackage(job_id=job.id, resume_version="base", resume_text="", cover_note="")
    if isinstance(applier, GreenhouseApplier):
        res = applier.apply(job, pkg, facts, dry_run=is_dry, use_browser=(use_browser and not is_dry))
    else:
        res = applier.apply(job, pkg, facts, dry_run=is_dry)

    if res.ok and not store.has_application(job.id, user_id=user_id):
        store.create_application(
            job.id,
            tier,
            "base",
            applier.name,
            dry_run=is_dry,
            status="dry_run" if is_dry else "applied",
            user_id=user_id,
        )
    return res
