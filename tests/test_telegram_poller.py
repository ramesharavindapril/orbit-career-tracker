import httpx

from jarvis.agent.digest_flow import handle_inbound_command, load_last_digest, send_morning_digest
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Profile
from jarvis.models import Job, Score
from jarvis.notify import ConsoleNotifier, TelegramNotifier
from jarvis.policy import PolicyEngine


def test_persisted_digest_and_telegram_poller_security():
    store = Store()
    profile = Profile.load(Settings.load().profile_path)
    policy = PolicyEngine(store, profile)
    console = ConsoleNotifier()

    j = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://boards.greenhouse.io/pm/1", source="greenhouse")
    store.upsert_job(j)
    sc = Score(job_id=j.id, fit=90, reason="Strong", profile_hash=profile.hash)
    store.save_score(sc)

    send_morning_digest([(j, sc)], console, store=store)
    loaded_jobs, loaded_scores = load_last_digest(store, profile.hash)
    assert len(loaded_jobs) == 1 and loaded_jobs[0].id == j.id

    def handler(req: httpx.Request) -> httpx.Response:
        if "getUpdates" in str(req.url):
            return httpx.Response(200, json={
                "ok": True,
                "result": [
                    {"update_id": 10, "message": {"chat": {"id": 999999}, "text": "STOP"}},  # unauthorized user => ignored!
                    {"update_id": 11, "callback_query": {"id": "cb1", "data": "apply:1", "message": {"chat": {"id": 12345}}}},
                ],
            })
        return httpx.Response(200, json={"ok": True})

    tg = TelegramNotifier(token="123:abc", chat_id="12345", client=httpx.Client(transport=httpx.MockTransport(handler)))
    processed = tg.poll_once(store, lambda cmd: handle_inbound_command(cmd, loaded_jobs, loaded_scores, store, policy, console))
    assert processed == 1
    assert store.killed is False  # unauthorized STOP was ignored
    assert len(store.applications()) == 1  # authorized callback applied #1
