from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store, now
from jarvis.security import contains_sensitive_leak


def test_unauthenticated_401_cross_tenant_and_security_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "hard.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('alice', 'alice@e.com', 'Alice', ?)", (now(),))
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('bob', 'bob@e.com', 'Bob', ?)", (now(),))

    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    # 1. Unauthenticated access to data routes -> 401
    r_unauth = client.get("/api/state")
    assert r_unauth.status_code == 401
    assert client.get("/api/ai/settings").status_code == 401
    assert client.get("/api/account/export").status_code == 401

    # 2. Alice signs in, saves a secret key; full key never returned via API
    assert client.post("/api/auth/session", json={"user_id": "alice"}).status_code == 200
    secret_key = "sk-ant-alicesecretkey1234567890"
    r_key = client.post("/api/ai/key", json={"provider": "anthropic", "api_key": secret_key})
    assert r_key.status_code == 200
    assert r_key.json()["key_last4"] == "7890"
    assert secret_key not in r_key.text

    r_ai = client.get("/api/ai/settings")
    assert r_ai.status_code == 200
    assert secret_key not in r_ai.text
    assert r_ai.headers["X-Content-Type-Options"] == "nosniff"
    assert r_ai.headers["Cache-Control"] == "no-store"
    assert "Content-Security-Policy" in r_ai.headers

    # 3. Bob signs in and cannot see Alice's key or usage
    assert client.post("/api/auth/session", json={"user_id": "bob"}).status_code == 200
    r_bob_ai = client.get("/api/ai/settings")
    assert r_bob_ai.json()["key_configured"] is False
    assert secret_key not in r_bob_ai.text
    assert not contains_sensitive_leak(r_bob_ai.text)


def test_rate_limit_429_and_unconfirmed_offer_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "rl.sqlite")
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)

    # Unconfirmed offer rejected in compare_offers
    oid = store.save_offer("local", "Acme", "SDET", 40.0, confirmed=False)
    assert client.post("/api/offers/compare", json={"offer_ids": [oid]}).status_code == 400
    assert store.confirm_offer(oid, "local") is True
    assert client.post("/api/offers/compare", json={"offer_ids": [oid]}).status_code == 200

    # Legal consent
    assert client.get("/api/legal/status").json()["accepted"] is False
    assert client.post("/api/legal/accept", json={}).json()["accepted"] is True

    # Rate limit triggers 429 on expensive route (/api/account/export limit=15/min)
    statuses = [client.get("/api/account/export").status_code for _ in range(17)]
    assert 429 in statuses
    rep = client.get("/api/admin/security-report").json()
    assert rep["rate_limits_429"] >= 1
