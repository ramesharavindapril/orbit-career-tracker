import concurrent.futures
from fastapi.testclient import TestClient

from jarvis.analytics import compare_offers
from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import FactsValidator
from jarvis.models import Job


def test_blocker1_atomic_daily_cap_parallel_different_jobs(tmp_path):
    store = Store(str(tmp_path / "cap.sqlite"))
    jobs = []
    for i in range(5):
        j = Job(title=f"SDET {i}", company=f"Co{i}", location="Bengaluru", url=f"https://example.com/{i}", source="greenhouse")
        store.upsert_job(j)
        jobs.append(j)

    # Failed / rejected / needs_approval rows must NOT consume the daily cap
    store.create_application(jobs[0].id, "A", "v1", "web", dry_run=False, status="failed")
    store.create_application(jobs[1].id, "A", "v1", "web", dry_run=False, status="rejected")
    assert store.applications_today(tier="A") == 0

    cap = 2
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(store.reserve_daily_apply_slot, jobs[i].id, "A", cap, "v1", "web", False)
            for i in range(2, 5)
        ]
        results = [f.result() for f in futs]

    ok_count = sum(1 for ok, _ in results if ok)
    assert ok_count == cap
    assert store.applications_today(tier="A") == cap


def test_blocker2_dry_run_then_real_apply_same_job(tmp_path):
    store = Store(str(tmp_path / "dry_real.sqlite"))
    j = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://postman.com/1", source="greenhouse")
    store.upsert_job(j)

    ok_sim, sim_id = store.reserve_daily_apply_slot(j.id, "A", 5, "v1", "web", dry_run=True)
    assert ok_sim
    assert store.applications_today(tier="A") == 0
    assert not store.has_application(j.id)  # Dry-run must not block real apply

    ok_real, real_id = store.reserve_daily_apply_slot(j.id, "A", 5, "v1", "web", dry_run=False)
    assert ok_real
    assert real_id != sim_id
    assert store.applications_today(tier="A") == 1

    # Second real apply on same job must be blocked by partial unique index
    ok_dup, _ = store.reserve_daily_apply_slot(j.id, "A", 5, "v1", "web", dry_run=False)
    assert not ok_dup


def test_facts_validator_blocks_unverified_metrics():
    confirmed = [
        {"fact_id": "F12", "verb": "led", "scope": "4-layer CI", "dates": "2023-Present", "metric": "4d -> <30m, 200+ runs", "confirmed": 1}
    ]
    good = FactsValidator.validate_text("Led 4-layer CI across 200+ runs cutting cycle time to 30m.", confirmed)
    assert good["ok"]
    assert "F12" in good["cited_fact_ids"]

    bad = FactsValidator.validate_text("Scaled team to 99 engineers and saved 450% cost.", confirmed)
    assert not bad["ok"]
    assert "99" in bad["unverified_claims"]


def test_offer_year1_guaranteed_cash_and_confirm_flow(tmp_path):
    ranked = compare_offers([
        {
            "company": "Postman",
            "fixed_lpa": 36.0,
            "joining_bonus_lpa": 3.0,
            "reimbursements_lpa": 2.0,
            "employee_buyout_lpa": 2.0,
            "variable_lpa": 4.0,
            "employer_pf_lpa": 2.16,
        }
    ])
    assert ranked[0]["year1_guaranteed_cash_lpa"] == 39.0
    assert ranked[0]["excluded_variable_lpa"] == 4.0
    assert ranked[0]["excluded_employer_pf_lpa"] == 2.16

    store = Store(str(tmp_path / "offers.sqlite"))
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    assert "ai_calls_left" in r_state.json()
    assert "ai_calls_limit" in r_state.json()

    r_fact = client.post("/api/facts", json={"fact_id": "F12", "verb": "led", "scope": "4-layer CI", "metric": "200+ runs"})
    assert r_fact.status_code == 200
    assert r_fact.json()["fact"]["confirmed"] == 0
    assert client.post("/api/facts/F12/confirm").status_code == 200

    r_offer = client.post("/api/offers", json={"company": "Postman", "role": "Sr SDET", "fixed_lpa": 36.0, "joining_bonus_lpa": 3.0, "notice_buyout_lpa": 2.0})
    assert r_offer.status_code == 200
    oid = r_offer.json()["offer"]["id"]
    assert r_offer.json()["offer"]["confirmed"] == 0
    assert client.post(f"/api/offers/{oid}/confirm").status_code == 200

    r_ms = client.get("/api/market-snapshot")
    assert r_ms.status_code == 200
    assert r_ms.json()["open_positions_today"] >= 312


def test_milestone2_sandboxed_docx_guards():
    import io
    import zipfile
    from jarvis.onboarding import extract_text_from_upload

    txt, meta = extract_text_from_upload("resume.docm", b"abc")
    assert not meta["parseable"]
    assert "Macro-enabled" in meta["error"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/vbaProject.bin", b"macro")
        zf.writestr("word/document.xml", "<w:document/>")
    txt2, meta2 = extract_text_from_upload("resume.docx", buf.getvalue())
    assert not meta2["parseable"]
    assert "macros" in meta2["error"].lower()


def test_milestone2_calendar_event_dedupe_reschedule(tmp_path):
    from jarvis.interviews import detect_and_schedule_interview

    store = Store(str(tmp_path / "cal.sqlite"))
    r1 = detect_and_schedule_interview("Postman", "Sr SDET", "https://meet.google.com/abc-defg-hij", store, calendar_event_id="gcal_evt_1", starts_at_iso="2026-12-10T10:00:00+00:00")
    assert not r1["rescheduled"]

    r2 = detect_and_schedule_interview("Postman", "Sr SDET", "https://meet.google.com/xyz-uvwx-123", store, calendar_event_id="gcal_evt_1", starts_at_iso="2026-12-11T11:00:00+00:00")
    assert r2["rescheduled"]
    assert r2["id"] == r1["id"]
    rows = store.q("SELECT * FROM interviews WHERE calendar_event_id='gcal_evt_1'")
    assert len(rows) == 1
    assert rows[0]["status"] == "rescheduled"


def test_milestone3_job_queue_ssrf_and_envelope_cipher(tmp_path):
    from jarvis.queue import JobQueue
    from jarvis.security import EnvelopeCipher, is_allowed_ats_url

    store = Store(str(tmp_path / "queue.sqlite"))
    q = JobQueue(store)
    jid = q.enqueue("u1", "tier_a_apply", {"job_id": "j1"}, idempotency_key="idem_1", max_attempts=2)
    # Duplicate idempotency key returns existing job
    assert q.enqueue("u1", "tier_a_apply", {"job_id": "j1"}, idempotency_key="idem_1") == jid

    claimed = q.claim_next("w1", lock_seconds=60)
    assert claimed and claimed["id"] == jid and claimed["attempts"] == 1
    assert q.fail(jid, "timeout", base_backoff_s=0) == "queued"

    claimed2 = q.claim_next("w1", lock_seconds=60)
    assert claimed2 and claimed2["attempts"] == 2
    assert q.fail(jid, "timeout2", base_backoff_s=0) == "dead_letter"

    jid2 = q.enqueue("u1", "ats_poll", {"board": "postman"})
    assert q.cancel_user_jobs("u1") == 1
    assert store.q("SELECT status FROM job_queue WHERE id=?", (jid2,))[0]["status"] == "cancelled"

    # SSRF & Egress allowlist
    assert is_allowed_ats_url("https://boards.greenhouse.io/postman")
    assert is_allowed_ats_url("https://jobs.lever.co/razorpay")
    assert not is_allowed_ats_url("http://boards.greenhouse.io/postman")
    assert not is_allowed_ats_url("https://169.254.169.254/latest/meta-data/")
    assert not is_allowed_ats_url("https://127.0.0.1:8000/api/state")

    # EnvelopeCipher
    cipher = EnvelopeCipher(master_key=b"test-master-key")
    env = cipher.encrypt(b"secret-screenshot-bytes")
    assert cipher.decrypt(env) == b"secret-screenshot-bytes"
    env["ciphertext"] = "AAAA"
    try:
        cipher.decrypt(env)
        assert False, "Expected ValueError on tampered ciphertext"
    except ValueError:
        pass


def test_invite_only_allowlist_and_health(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_ALLOWED_EMAILS", "owner@orbitnet.in,friend@orbitnet.in")
    store = Store(str(tmp_path / "beta.sqlite"))
    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    assert client.get("/health").json()["ok"] is True

    # Non-invited user blocked
    r_block = client.post("/api/auth/magic-link", json={"email": "stranger@example.com"})
    assert r_block.status_code == 403

    # Invited friend auto-provisioned & allowed
    r_ok = client.post("/api/auth/magic-link", json={"email": "friend@orbitnet.in"})
    assert r_ok.status_code == 200
    assert "/api/auth/magic-link/verify?token=" in r_ok.json()["verify_url"]


def test_google_sso_and_telegram_deep_link(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    store = Store(str(tmp_path / "sso.sqlite"))
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)

    r_sso = client.get("/api/oauth/google/start")
    assert r_sso.status_code == 200
    assert r_sso.json()["configured"] is True
    assert "accounts.google.com/o/oauth2/v2/auth" in r_sso.json()["auth_url"]
    assert "gmail.readonly" in r_sso.json()["auth_url"]

    r_tg = client.post("/api/telegram/link-code")
    assert r_tg.status_code == 200
    assert r_tg.json()["deep_link"].startswith("https://t.me/RamAravBot?start=")


def test_multi_portal_gmail_alerts_parser():
    from jarvis.sources.gmail_alerts import parse_alert_email

    html = """
    <div><a href="https://in.indeed.com/viewjob?jk=123">Senior SDET</a> | Postman | Bengaluru</div>
    <div><a href="https://www.glassdoor.co.in/job-listing/staff-qa-123">Staff QA</a> | Stripe | Remote</div>
    <div><a href="https://www.foundit.in/job/lead-sdet-456">Lead SDET</a> | Razorpay | Bengaluru</div>
    <div><a href="https://wellfound.com/jobs/789-qa-lead">QA Lead</a> | Linear | Remote</div>
    <div><a href="https://cutshort.io/job/sdet-101">SDET-3</a> | CRED | Bengaluru</div>
    <div><a href="https://www.hirist.tech/j/automation-202">Automation Architect</a> | Groww | Bengaluru</div>
    <div><a href="https://www.naukri.com/unsubscribe">Unsubscribe</a></div>
    """
    jobs = parse_alert_email("alerts@indeed.com", "New jobs", html)
    sources = {j.source for j in jobs}
    assert {"indeed_alert", "glassdoor_alert", "foundit_alert", "wellfound_alert", "cutshort_alert", "hirist_alert"} <= sources
    assert all("unsubscribe" not in j.title.lower() for j in jobs)


def test_per_user_gmail_poll_10d_first_then_2d(tmp_path, monkeypatch):
    import json
    from jarvis.gmail import GmailClient

    calls = []

    def fake_fetch(self, token_data, max_results=15, query="newer_than:2d"):
        calls.append((query, max_results))
        return (
            [
                {
                    "id": f"m_{len(calls)}",
                    "sender": "alerts@indeed.com",
                    "subject": "Job Alert",
                    "body": '<a href="https://in.indeed.com/viewjob?jk=999">Staff SDET</a> | Stripe | Bengaluru',
                }
            ],
            None,
        )

    monkeypatch.setattr(GmailClient, "fetch_recent_messages_for_token", fake_fetch)

    store = Store(str(tmp_path / "gmail_sync.sqlite"))
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('u_friend', 'friend@orbitnet.in', 'Friend', '2026-12-07')")
    store.store_encrypted_secret("u_friend", "gmail", {"access_token": "tok123"}, scopes="gmail.readonly")

    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)
    client.post("/api/auth/session", json={"user_id": "u_friend"})

    st = client.get("/api/state").json()
    assert st["integrations"]["gmail"]["token_present"] is True

    # 1st pull: 10 days, max_results=50
    r1 = client.post("/api/gmail/poll")
    assert r1.status_code == 200
    assert r1.json()["processed"] == 1
    assert calls[0] == ("newer_than:10d", 50)

    # 2nd pull: 2 days, max_results=20
    r2 = client.post("/api/gmail/poll")
    assert r2.status_code == 200
    assert calls[1] == ("newer_than:2d", 20)


def test_google_auth_login_url(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    store = Store(str(tmp_path / "login.sqlite"))
    s = Settings.load()
    s.enable_multi_user = True
    app = create_app(store=store, settings=s)
    client = TestClient(app)

    r = client.get("/api/auth/google")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    url = r.json()["auth_url"]
    assert "state=login%3A" in url
    assert "openid" in url and "gmail.readonly" in url


def test_pwa_manifest_and_service_worker(tmp_path):
    store = Store(str(tmp_path / "pwa.sqlite"))
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)

    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200
    data = m.json()
    assert data["display"] == "standalone"
    assert data["short_name"] == "Orbit"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "orbit-shell-v1" in sw.text
