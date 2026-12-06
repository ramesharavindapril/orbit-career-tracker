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
from jarvis.models import Job

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not os.path.exists(CHROME), reason="Chrome binary not available")
def test_orbit_map_rings_sim_and_list_view_parity(tmp_path):
    os.environ["JARVIS_DISABLE_BACKGROUND"] = "1"
    store = Store(str(tmp_path / "orbit_map.sqlite"))

    j1 = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://postman.com/1", source="greenhouse")
    j2 = Job(title="Staff QA", company="Razorpay", location="Bengaluru", url="https://razorpay.com/2", source="lever")
    j3 = Job(title="Lead SDET", company="Atlassian", location="Remote", url="https://atlassian.com/3", source="greenhouse")
    j4 = Job(title="DryRun QA", company="SimCorp", location="Remote", url="https://simcorp.com/4", source="lever")
    for j in (j1, j2, j3, j4):
        store.upsert_job(j)

    store.create_application(j1.id, "A", "base", "web", dry_run=False, status="applied")
    store.create_application(j2.id, "A", "base", "web", dry_run=False, status="screening")
    store.create_application(j3.id, "A", "base", "web", dry_run=False, status="interview")
    store.create_application(j4.id, "A", "base", "telegram", dry_run=True, status="dry_run")

    app = create_app(store=store, settings=Settings.load())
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

            # Verify List View Default on load (4 rows: 3 real + 1 SIM)
            rows = page.locator(".orbit-hero table tbody tr")
            assert rows.count() == 4
            assert "SIM" in page.locator(".orbit-hero table").inner_text()

            # Verify mission clock & KILL SWITCH label
            assert "IST " in page.locator("#missionClock").inner_text()
            assert "KILL SWITCH" in page.locator("#killBtn").inner_text()

            # Toggle Orbit Map view and verify dot counts per stage & SIM ring
            page.click("#orbitListToggle")
            assert page.locator('.orbit-dot[data-stage="applied"][data-dry-run="0"]').count() == 1
            assert page.locator('.orbit-dot[data-stage="screening"][data-dry-run="0"]').count() == 1
            assert page.locator('.orbit-dot[data-stage="interview"][data-dry-run="0"]').count() == 1
            assert page.locator('.orbit-dot[data-stage="offer"][data-dry-run="0"]').count() == 0
            assert page.locator('.orbit-dot[data-stage="dry_run"][data-dry-run="1"]').count() == 1

            # Verify all map dots have aria-labels
            dots = page.locator(".orbit-dot")
            for i in range(dots.count()):
                assert dots.nth(i).get_attribute("aria-label")
            assert not errs
            browser.close()
    finally:
        srv.should_exit = True
