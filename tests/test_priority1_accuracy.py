from fastapi.testclient import TestClient

from jarvis.agent.digest_flow import handle_inbound_command
from jarvis.analytics import source_bakeoff_stats
from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Profile
from jarvis.models import Job, Score
from jarvis.nl_query import answer_pipeline_query
from jarvis.policy import PolicyConfig, PolicyEngine


class _DummyNotifier:
    name = "telegram"

    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg.text)


def test_dry_run_separated_from_real_applications(tmp_path):
    store = Store(tmp_path / "test.sqlite")
    j_real = Job(title="Senior SDET", company="Acme", location="Bengaluru", url="https://acme.com/1", source="greenhouse")
    j_dry = Job(title="Staff QA", company="Beta", location="Remote", url="https://beta.com/2", source="lever")
    store.upsert_job(j_real)
    store.upsert_job(j_dry)
    store.save_score(Score(job_id=j_real.id, fit=85, reason="strong", matched=["python"], missing=[], method="rules", profile_hash="p1"))
    store.save_score(Score(job_id=j_dry.id, fit=80, reason="good", matched=["python"], missing=[], method="rules", profile_hash="p1"))

    store.create_application(j_real.id, "A", "base", "web", dry_run=False, status="applied")
    store.kv_set("dry_run", "1")
    profile = Profile.load(Settings.load().profile_path)
    policy = PolicyEngine(store, profile, PolicyConfig(min_fit_to_apply=60))
    notifier = _DummyNotifier()

    reply = handle_inbound_command(
        "apply 1",
        [j_dry],
        {j_dry.id: store.get_score(j_dry.id, "p1")},
        store,
        policy,
        notifier,
    )
    assert "dry_run" in reply
    assert len(store.applications(real_only=True)) == 1
    assert len(store.applications(real_only=False)) == 2
    assert store.applications_today() == 1

    status_msg = handle_inbound_command(
        "status",
        [],
        {},
        store,
        policy,
        notifier,
    )
    assert "1 applied (1 dry-run)" in status_msg
    assert "1 applied" in answer_pipeline_query("pipeline", store)
    assert "1 dry-run simulated" in answer_pipeline_query("pipeline", store)

    stats = {s["source"]: s for s in source_bakeoff_stats(store)}
    assert stats["greenhouse"]["applications"] == 1
    assert stats["lever"]["applications"] == 0


def test_consecutive_decisions_dedupe(tmp_path):
    store = Store(tmp_path / "dedupe.sqlite")
    store.log_decision("policy", "apply", "job1", "deny", "Fit 32 below threshold 60")
    store.log_decision("policy", "apply", "job1", "deny", "Fit 32 below threshold 60")
    store.log_decision("policy", "apply", "job2", "dry_run", "Dry run enabled")
    store.log_decision("policy", "apply", "job1", "deny", "Fit 32 below threshold 60")

    deduped = store.decisions(limit=10, dedupe=True)
    assert len(deduped) == 3
    assert deduped[0]["count"] == 1
    assert deduped[1]["verdict"] == "dry_run"
    assert deduped[2]["count"] == 2


def test_api_state_and_brand_svgs(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "api.sqlite")
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    data = r_state.json()
    assert "min_fit_to_apply" in data
    assert "real_applications_count" in data
    assert "dry_run_count" in data

    r_icon = client.get("/assets/orbit-icon.svg")
    assert r_icon.status_code == 200
    assert "#6366F1" in r_icon.text

    r_fav = client.get("/favicon.ico")
    assert r_fav.status_code == 200
    assert "#6366F1" in r_fav.text
