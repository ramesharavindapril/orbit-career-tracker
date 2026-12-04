from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Profile
from jarvis.models import Job, Score
from jarvis.policy import PolicyConfig, PolicyEngine


def _job(company="BrowserStack", url="https://boards.greenhouse.io/bs/1"):
    return Job(title="Senior SDET", company=company, location="Bengaluru", url=url, source="greenhouse")


def test_policy_enforces_dry_run_kill_switch_caps_dedupe_and_tier_b():
    store = Store()
    profile = Profile.load(Settings.load().profile_path)
    profile.blocklist_companies = ["BlockedCo"]
    eng = PolicyEngine(store, profile, PolicyConfig(min_fit_to_apply=60, tier_a_daily_cap=2, tier_b_auto=False))

    j = _job()
    sc = Score(job_id=j.id, fit=85, reason="Strong match")
    # 1. Dry-run ON by default
    assert eng.check_apply(j, sc, tier="A").verdict == "dry_run"

    # 2. Turn dry-run OFF => allow, then cap enforcement
    store.kv_set("dry_run", "0")
    assert eng.check_apply(j, sc, tier="A").verdict == "allow"
    store.upsert_job(j)
    store.create_application(j.id, "A", "base", "telegram", dry_run=False)
    # Duplicate blocked
    assert eng.check_apply(j, sc, tier="A").verdict == "deny"

    # Tier B defaults to handoff
    jb = _job("Acme", "https://www.linkedin.com/jobs/view/111")
    assert eng.check_apply(jb, Score(job_id=jb.id, fit=85, reason="ok"), tier="B").verdict == "handoff"

    # Blocklist blocked
    jblk = _job("BlockedCo", "https://boards.greenhouse.io/blk/1")
    assert eng.check_apply(jblk, Score(job_id=jblk.id, fit=95, reason="ok"), tier="A").verdict == "deny"

    # Kill switch halts everything
    store.kv_set("kill_switch", "1")
    j2 = _job("Postman", "https://boards.greenhouse.io/pm/2")
    assert eng.check_apply(j2, Score(job_id=j2.id, fit=95, reason="ok"), tier="A").verdict == "deny"


def test_policy_gates_sensitive_recruiter_replies():
    store = Store()
    store.kv_set("dry_run", "0")
    profile = Profile.load(Settings.load().profile_path)
    eng = PolicyEngine(store, profile, PolicyConfig(auto_send_routine_replies=True))

    d1 = eng.check_reply("t1", "Quick intro", "Yes, I am available Tuesday at 3pm.", "screening")
    assert d1.verdict == "allow"

    d2 = eng.check_reply("t2", "Compensation discussion", "My expected CTC is 38 LPA.", "screening")
    assert d2.verdict == "needs_approval"
    assert d2.approval_id is not None
