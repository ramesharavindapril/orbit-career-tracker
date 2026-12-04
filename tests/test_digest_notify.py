import hashlib
import hmac

from jarvis.agent.digest_flow import handle_inbound_command, send_morning_digest
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Profile
from jarvis.models import Job, Score
from jarvis.notify import ConsoleNotifier, parse_command, verify_meta_signature
from jarvis.policy import PolicyEngine


def test_command_parser_and_meta_signature():
    assert parse_command("STOP").kind == "stop"
    c = parse_command("apply 1, 3")
    assert c.kind == "apply" and c.indices == [1, 3]
    assert parse_command("skip 2").indices == [2]

    secret = "my_secret"
    body = b'{"entry":[]}'
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert verify_meta_signature(secret, body, sig) is True
    assert verify_meta_signature(secret, body, "sha256=bad") is False


def test_digest_and_apply_stop_loop():
    store = Store()
    profile = Profile.load(Settings.load().profile_path)
    eng = PolicyEngine(store, profile)
    notifier = ConsoleNotifier()

    j1 = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://boards.greenhouse.io/pm/1", source="greenhouse")
    j2 = Job(title="Lead SDET", company="LinkedInCo", location="Bengaluru", url="https://www.linkedin.com/jobs/view/123", source="linkedin_alert")
    for j in (j1, j2):
        store.upsert_job(j)
    scores = {j1.id: Score(job_id=j1.id, fit=88, reason="Strong"), j2.id: Score(job_id=j2.id, fit=82, reason="Good")}

    shown = send_morning_digest([(j1, scores[j1.id]), (j2, scores[j2.id])], notifier)
    assert len(shown) == 2
    assert len(notifier.sent) == 3  # summary + 2 cards

    out = handle_inbound_command("apply 1, 2", shown, scores, store, eng, notifier)
    assert "dry_run" in out and "handoff" in out
    assert len(store.applications()) == 1

    handle_inbound_command("STOP", shown, scores, store, eng, notifier)
    assert store.killed is True
