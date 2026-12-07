import os
import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from jarvis.api.app import create_app
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.models import Job, Score

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not os.path.exists(CHROME), reason="Chrome binary not available")
def test_onboarding_wizard_ui_flow(tmp_path):
    os.environ["JARVIS_DISABLE_BACKGROUND"] = "1"
    store = Store(str(tmp_path / "onboard_ui.sqlite"))
    j = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://postman.com/1", source="greenhouse")
    store.upsert_job(j)
    store.save_score(Score(job_id=j.id, fit=88, reason="strong", matched=["playwright"], missing=[], method="rules", profile_hash="p1"))

    s = Settings.load()
    s.enable_onboarding = True
    app = create_app(store=store, settings=s)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    time.sleep(0.5)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errs = []
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

            # Dashboard & sidebar are hidden until onboarding is completed
            assert not page.locator("aside").is_visible()
            assert "Welcome to Orbit" in page.locator("#view").inner_text()
            page.click("#obStartBtn")

            page.fill("#obResumeText", "Ramesh ramesh@example.com\nExperience\nSenior SDET at Acme 2022 - Present\nSkills: Playwright, Python\nEducation: B.Tech")
            page.click("#obUploadBtn")
            page.wait_for_selector("#obConfirmBtn")

            view_txt = page.locator("#view").inner_text()
            assert "Resume Readiness Check" in view_txt
            assert "ats" not in view_txt.lower()
            page.click("#obConfirmBtn")

            page.wait_for_selector("#obPrefsBtn")
            assert page.is_checked("#obDry")
            page.click("#obPrefsBtn")

            page.wait_for_selector("#obToConnBtn")
            assert "Postman" in page.locator("#view").inner_text()
            page.click("#obToConnBtn")

            assert "gmail.readonly" in page.locator("#view").inner_text()
            assert not errs
            browser.close()
    finally:
        srv.should_exit = True
