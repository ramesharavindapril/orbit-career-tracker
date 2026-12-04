from jarvis.config import Settings
from jarvis.db import Store
from jarvis.digest import render_console_digest
from jarvis.facts import Profile
from jarvis.llm import FakeLLM
from jarvis.models import Job
from jarvis.scoring import score_job, score_rules


def test_scorer_rules_and_cache():
    profile = Profile.load(Settings.load().profile_path)
    store = Store()
    llm = FakeLLM(store)

    good = Job(
        title="Senior SDET",
        company="BrowserStack",
        location="Bengaluru (Hybrid)",
        url="https://boards.greenhouse.io/bs/1",
        source="greenhouse",
        description="Playwright TypeScript Python REST Assured k6 GitHub Actions Kubernetes AWS",
        salary_text="35-45 LPA",
    )
    low_pay = Job(
        title="Senior SDET",
        company="LowPayCo",
        location="Bengaluru",
        url="https://boards.greenhouse.io/lp/2",
        source="greenhouse",
        description="Playwright TypeScript",
        salary_text="18-24 LPA",
    )
    sc_good = score_job(good, profile, store, llm)
    assert sc_good.fit >= 65
    assert "playwright" in sc_good.matched
    # Second call uses cache, no extra LLM call
    calls_before = len(llm.calls)
    sc_cached = score_job(good, profile, store, llm)
    assert sc_cached.fit == sc_good.fit
    assert len(llm.calls) == calls_before

    sc_low = score_rules(low_pay, profile)
    assert sc_low.fit <= 35
    digest = render_console_digest([(good, sc_good)])
    assert "BrowserStack" in digest
