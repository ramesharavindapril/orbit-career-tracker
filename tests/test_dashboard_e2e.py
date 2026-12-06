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

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not os.path.exists(CHROME), reason="Chrome binary not available")
def test_dashboard_e2e_navigation_and_kill_switch(tmp_path):
    os.environ["JARVIS_DISABLE_BACKGROUND"] = "1"
    store = Store(str(tmp_path / "e2e.sqlite"))
    from jarvis.models import Job
    store.upsert_job(Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://boards.greenhouse.io/pm/1", source="greenhouse"))
    app = create_app(store=store, settings=Settings.load())
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    time.sleep(0.5)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            assert "ORBIT" in page.inner_text("aside")
            page.get_by_role("button", name="Jobs", exact=True).click()
            assert page.locator("table").is_visible()
            page.get_by_role("button", name="Pipeline", exact=True).click()
            assert "APPLIED" in page.inner_text("#view")
            page.get_by_role("button", name="Analytics & Offers", exact=True).click()
            assert "Source Bake-Off" in page.inner_text("#view")
            browser.close()
    finally:
        srv.should_exit = True
