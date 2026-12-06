from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store, now
from jarvis.notify.telegram import TelegramNotifier


class _MockResp:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


class _MockClient:
    def __init__(self, updates):
        self.updates = updates
        self.sent = []

    def get(self, url, params=None):
        return _MockResp(200, {"result": self.updates})

    def post(self, url, json=None):
        self.sent.append((url, json))
        return _MockResp(200, {"ok": True})


def test_magic_link_auth_and_active_users(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "magic.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('bob', 'bob@example.com', 'Bob', ?)", (now(),))
    assert store.list_active_users() == ["local", "bob"]

    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    assert client.post("/api/auth/magic-link", json={"email": "nobody@example.com"}).status_code == 403
    r_req = client.post("/api/auth/magic-link", json={"email": "bob@example.com"})
    assert r_req.status_code == 200
    verify_url = r_req.json()["verify_url"]

    assert client.get("/api/auth/magic-link/verify?token=bad.tok").status_code == 401
    r_ver = client.get(verify_url)
    assert r_ver.status_code == 200
    assert r_ver.json()["user_id"] == "bob"
    assert client.get("/api/state").json()["user_id"] == "bob"


def test_shared_telegram_bot_link_code_routing(tmp_path):
    store = Store(tmp_path / "tg_link.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('carol', 'carol@example.com', 'Carol', ?)", (now(),))
    code = store.create_telegram_link_code("carol")

    mc = _MockClient([
        {"update_id": 1, "message": {"chat": {"id": 555111}, "text": f"/link {code}"}},
        {"update_id": 2, "message": {"chat": {"id": 555111}, "text": "status"}},
    ])
    tg = TelegramNotifier(token="fake-tok", chat_id="999999", client=mc)
    cmds = []
    processed = tg.poll_once(store, lambda txt: (cmds.append(txt), "ok")[1])

    assert processed == 2
    assert store.user_by_telegram_chat("555111") == "carol"
    assert cmds == ["status"]
    assert any("Linked Telegram" in (p[1] or {}).get("text", "") for p in mc.sent)
