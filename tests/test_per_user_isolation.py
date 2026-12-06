from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store, now
from jarvis.models import Job


def test_per_user_isolation_and_cost_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "iso.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('alice', 'alice@example.com', 'Alice', ?)", (now(),))
    store.save_user_config("alice", daily_cost_cap_usd=0.50)

    j_local = Job(title="Local SDET", company="LocalCo", location="Bengaluru", url="https://local.co/1", source="greenhouse")
    j_alice = Job(title="Alice QA", company="AliceCo", location="Remote", url="https://alice.co/2", source="lever")
    store.upsert_job(j_local, user_id="local")
    store.upsert_job(j_alice, user_id="alice")
    store.create_application(j_local.id, "A", "base", "web", dry_run=False, user_id="local")
    store.create_application(j_alice.id, "A", "base", "web", dry_run=False, user_id="alice")
    store.log_decision("policy", "apply", j_alice.id, "allow", "Alice decision", user_id="alice")
    store.record_llm_call("r1", "gemini", "score", 100, 50, 0.75, "h1", user_id="alice")

    assert len(store.list_jobs(user_id="local")) == 1
    assert len(store.list_jobs(user_id="alice")) == 1
    assert store.applications(user_id="local")[0]["company"] == "LocalCo"
    assert store.applications(user_id="alice")[0]["company"] == "AliceCo"
    assert store.within_daily_cost_cap("local") is True
    assert store.within_daily_cost_cap("alice") is False

    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    # Public signup disabled: unknown user rejected
    assert client.post("/api/auth/session", json={"user_id": "stranger"}).status_code == 403

    # Known user gets signed session cookie and isolated /api/state
    r_login = client.post("/api/auth/session", json={"user_id": "alice"})
    assert r_login.status_code == 200
    st = client.get("/api/state").json()
    assert st["user_id"] == "alice"
    assert [j["company"] for j in st["jobs"]] == ["AliceCo"]
    assert st["applications"][0]["company"] == "AliceCo"

    # Logout returns 401 on unauthenticated /api/state; signing in as local restores local view
    client.post("/api/auth/logout")
    assert client.get("/api/state").status_code == 401
    client.post("/api/auth/session", json={"user_id": "local"})
    st_local = client.get("/api/state").json()
    assert st_local["user_id"] == "local"
    assert [j["company"] for j in st_local["jobs"]] == ["LocalCo"]
