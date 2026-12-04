from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store


def test_dashboard_and_api_endpoints(tmp_path):
    s = Settings.load()
    store = Store(str(tmp_path / "test.sqlite"))
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    r = client.get("/")
    assert r.status_code == 200
    assert "JARVIS" in r.text

    st = client.get("/api/state").json()
    assert st["dry_run"] is True
    assert st["killed"] is False

    aid = store.add_approval("reply", "Test Reply", {"draft": "hi"}, risk="low")
    resp = client.post(f"/api/approvals/{aid}/approve")
    assert resp.status_code == 200
    assert store.pending_approvals() == []

    k = client.post("/api/kill", json={"killed": True}).json()
    assert k["killed"] is True
