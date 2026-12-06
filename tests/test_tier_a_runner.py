from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.apply.appliers import AshbyApplier, GreenhouseApplier, LeverApplier, TierBApplier, run_tier_a_submission, select_applier
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Facts, Profile
from jarvis.models import Job, Score
from jarvis.policy import PolicyConfig, PolicyEngine


def test_select_applier_variants():
    assert isinstance(select_applier(Job(title="SDET", company="A", location="R", url="https://boards.greenhouse.io/a/1", source="gh")), GreenhouseApplier)
    assert isinstance(select_applier(Job(title="SDET", company="B", location="R", url="https://jobs.lever.co/b/1", source="lv")), LeverApplier)
    assert isinstance(select_applier(Job(title="SDET", company="C", location="R", url="https://jobs.ashbyhq.com/c/1", source="ab")), AshbyApplier)
    assert isinstance(select_applier(Job(title="SDET", company="D", location="R", url="https://linkedin.com/jobs/1", source="li")), TierBApplier)


def test_tier_a_runner_dry_run_and_live_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "runner.sqlite")
    s = Settings.load()
    profile = Profile.load(s.profile_path)
    facts = Facts.load(s.facts_path)
    policy = PolicyEngine(store, profile, PolicyConfig(min_fit_to_apply=60))

    j_low = Job(title="Intern", company="LowCo", location="Remote", url="https://boards.greenhouse.io/low/1", source="greenhouse")
    j_hi = Job(title="Senior SDET", company="HighCo", location="Bengaluru", url="https://boards.greenhouse.io/high/2", source="greenhouse")
    store.upsert_job(j_low)
    store.upsert_job(j_hi)
    store.save_score(Score(job_id=j_low.id, fit=35, reason="low", matched=[], missing=["playwright"], method="rules", profile_hash=profile.hash))
    store.save_score(Score(job_id=j_hi.id, fit=85, reason="strong", matched=["playwright"], missing=[], method="rules", profile_hash=profile.hash))

    # Below threshold -> denied
    res_low = run_tier_a_submission(j_low, store.get_score(j_low.id, profile.hash), store, policy, facts)
    assert res_low.ok is False
    assert res_low.status == "deny"

    # Dry-run ON -> simulated application
    store.kv_set("dry_run", "1")
    res_dry = run_tier_a_submission(j_hi, store.get_score(j_hi.id, profile.hash), store, policy, facts)
    assert res_dry.ok is True
    assert res_dry.dry_run is True
    assert len(store.applications(real_only=True)) == 0
    assert len(store.applications(real_only=False)) == 1

    # API endpoint in live mode
    store.kv_set("dry_run", "0")
    j_live = Job(title="Staff SDET", company="LiveCo", location="Bengaluru", url="https://jobs.lever.co/live/3", source="lever")
    store.upsert_job(j_live)
    store.save_score(Score(job_id=j_live.id, fit=90, reason="top", matched=["playwright"], missing=[], method="rules", profile_hash=profile.hash))

    app = create_app(store=store, settings=s)
    client = TestClient(app)
    r = client.post(f"/api/jobs/{j_live.id}/apply", json={})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["dry_run"] is False
    assert len(store.applications(real_only=True)) == 1
