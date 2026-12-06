import io
import zipfile

from fastapi.testclient import TestClient

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.onboarding import check_resume_readiness, extract_text_from_upload, parse_resume_to_profile


def _make_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_docx_extraction_profile_parse_and_resume_readiness():
    docx_bytes = _make_docx([
        "Ramesh Aravind | ramesh@example.com | +91 9876543210 | https://linkedin.com/in/ramesharavind",
        "Experience",
        "Senior SDET @ Hinge Health (2022 - Present)",
        "Built Playwright, TypeScript, Python, and CI/CD quality gates on AWS EKS.",
        "Skills: Playwright, TypeScript, Python, CI/CD, k6, Docker",
        "Education: B.Tech Computer Science",
    ])
    text, meta = extract_text_from_upload("resume.docx", docx_bytes)
    assert meta["parseable"] is True
    assert meta["format"] == "docx"

    prof = parse_resume_to_profile(text)
    assert prof["contact"]["email"] == "ramesh@example.com"
    assert "playwright" in prof["skills"]
    assert len(prof["companies"]) >= 1

    readiness = check_resume_readiness(text, ["Senior SDET"], parseable=True)
    assert "ats" not in str(readiness).lower()
    assert readiness["contact_info"]["email"] is True
    assert "playwright" in readiness["keyword_coverage"]["Senior SDET"]["matched"]
    assert isinstance(readiness["fixes"], list)


def test_onboarding_flag_off_by_default_and_flow_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "onboard.sqlite")
    app_off = create_app(store=store, settings=Settings.load())
    c_off = TestClient(app_off)
    assert c_off.post("/api/onboarding/resume/upload", json={"text": "hello"}).status_code == 404

    s_on = Settings.load()
    s_on.enable_onboarding = True
    app_on = create_app(store=store, settings=s_on)
    c_on = TestClient(app_on)

    r_up = c_on.post("/api/onboarding/resume/upload", json={
        "filename": "resume.txt",
        "text": "Ramesh ramesh@example.com\nExperience\nSenior SDET at Acme 2021 - Present\nSkills: Playwright, Python\nEducation: B.Tech",
        "target_roles": ["Senior SDET"],
    })
    assert r_up.status_code == 200
    assert r_up.json()["extracted_profile"]["contact"]["email"] == "ramesh@example.com"

    r_conf = c_on.post("/api/onboarding/facts/confirm", json={"verified_facts": {"skills": ["playwright", "python"]}})
    assert r_conf.status_code == 200
    assert r_conf.json()["verified_facts"]["skills"] == ["playwright", "python"]

    r_pref = c_on.post("/api/onboarding/preferences", json={
        "target_roles": ["Senior SDET"],
        "locations": ["Bengaluru"],
        "notice_period_days": 30,
        "blocklist": ["SpamCorp"],
        "daily_cap": 10,
    })
    assert r_pref.status_code == 200
    assert r_pref.json()["dry_run"] is True
    assert "first_matches" in r_pref.json()
    assert "gmail" in r_pref.json()["optional_connections"]


def test_multi_user_secrets_telegram_link_export_and_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DISABLE_BACKGROUND", "1")
    store = Store(tmp_path / "multi.sqlite")

    # Encrypted secret roundtrip
    store.store_encrypted_secret("local", "gmail", {"access_token": "secret-tok-123"}, scopes="gmail.readonly")
    loaded = store.load_encrypted_secret("local", "gmail")
    assert loaded == {"access_token": "secret-tok-123"}

    # Telegram one-time link code
    code = store.create_telegram_link_code("local")
    assert code.startswith("ORB-")
    assert store.link_telegram_by_code(code, "99887766") == "local"
    assert store.link_telegram_by_code(code, "99887766") is None

    # Export and delete endpoints
    app = create_app(store=store, settings=Settings.load())
    client = TestClient(app)
    exp = client.get("/api/account/export")
    assert exp.status_code == 200
    assert "gmail" in exp.json()["connected_providers"]
    assert "secret-tok-123" not in exp.text

    del_r = client.delete("/api/account")
    assert del_r.status_code == 200
    assert store.load_encrypted_secret("local", "gmail") is None
