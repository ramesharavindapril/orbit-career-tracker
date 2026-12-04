from jarvis.apply import GreenhouseApplier, TierBApplier
from jarvis.config import Settings
from jarvis.facts import Facts
from jarvis.models import ApplicationPackage, Job
from jarvis.resume import BASE_RESUME, tailor_resume, verify_honesty


def test_resume_tailoring_is_honest_and_shows_diff():
    j = Job(
        title="Staff SDET",
        company="Stripe",
        location="Bengaluru",
        url="https://boards.greenhouse.io/stripe/1",
        source="greenhouse",
        description="Looking for Kubernetes, k6, Playwright, and Kafka expertise.",
    )
    res = tailor_resume(j)
    assert res.honest is True
    assert res.unverified_tokens == []
    assert "Kubernetes" in res.matched_keywords
    assert "--- base" in res.diff

    # Honesty checker catches fabricated claims
    ok, extra = verify_honesty(BASE_RESUME, BASE_RESUME + "\nBuilt Rustlang compiler at NASA.")
    assert ok is False
    assert "rustlang" in extra


def test_appliers_respect_facts_sheet_and_tier_b_handoff(tmp_path):
    p = tmp_path / "facts.yaml"
    p.write_text('full_name: "Ramesh Aravind"\nemail: "r@x.com"\nnotice_period: "30 days"\n')
    facts = Facts.load(str(p))
    pkg = ApplicationPackage(job_id="1", resume_version="base", resume_text="...")

    gh = GreenhouseApplier()
    j = Job(title="SDET", company="Acme", url="https://boards.greenhouse.io/acme/1", source="greenhouse")
    r_ok = gh.apply(j, pkg, facts, dry_run=True, questions=["What is your notice period?"])
    assert r_ok.ok and r_ok.status == "prepared"

    r_missing = gh.apply(j, pkg, facts, dry_run=True, questions=["What is your current CTC?"])
    assert not r_missing.ok and r_missing.status == "needs_input"

    tb = TierBApplier()
    jl = Job(title="SDET", company="Acme", url="https://www.linkedin.com/jobs/view/1", source="linkedin_alert")
    assert tb.apply(jl, pkg, facts).status == "handoff"
    assert tb.apply(jl, pkg, facts, challenge_detected=True, auto_enabled=True).status == "handoff"
