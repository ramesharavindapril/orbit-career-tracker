"""Seed the 20 already-applied jobs, fetch live ATS boards, score, and send a Telegram digest."""
from __future__ import annotations

from jarvis.agent.digest_flow import send_morning_digest
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.dedupe import dedupe
from jarvis.facts import Profile
from jarvis.llm import get_llm
from jarvis.models import Job, SearchQuery
from jarvis.notify import ConsoleNotifier, TelegramNotifier
from jarvis.scoring import score_job, score_rules
from jarvis.sources import AshbySource, GreenhouseSource, LeverSource

APPLIED_SEED = [
    ("Vy Systems", "Senior Test Automation Engineer", "₹25L–₹40L", "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-senior-test-automation-engineer-vy-systems-hyderabad-chennai-bengaluru-8-to-13-years-301126035329?src=drecomm_aurus", "naukri"),
    ("CGI", "QE Leader", "₹19L–₹34L", "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qe-leader-cgi-hyderabad-chennai-bengaluru-10-to-14-years-271126010010?src=directSearch", "naukri"),
    ("Artizent", "Automation Lead / Automation Architect", "₹20L–₹35L", "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-excellent-opportunity-for-automation-lead-automation-archi-bangalore-www-artizent-com-hyderabad-pune-bengaluru-10-to-20-years-041126023064?src=jobsearchDesk", "naukri"),
    ("Guidesly", "QA Lead", "₹25L–₹40L", "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qa-lead-immediate-joiner-hybrid-bangalore-candidates-only-guidesly-bengaluru-15-to-24-years-031226020338?src=jobsearchDesk", "naukri"),
    ("EPAM Systems", "Sr Automation Engineer (Playwright + TypeScript/JS)", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-sr-automation-engineer-playwright-typescript-javascript-f2f-interview-epam-systems-bengaluru-6-to-11-years-050926000031?src=jobsearchDesk", "naukri"),
    ("EPAM Systems", "AI Automation Engineer (F2F Interview)", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-ai-automation-engineer-f2f-interview-epam-systems-bengaluru-6-to-11-years-021226017808?src=jobsearchDesk", "naukri"),
    ("WinWire", "Lead QA / Senior QA - Performance Testing & UI Automation", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-lead-qa-senior-qa-performance-testing-ui-automation-winwire-hyderabad-bengaluru-8-to-13-years-021226019958?src=jobsearchDesk", "naukri"),
    ("Bounteous", "QA Automation Lead", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qa-automation-lead-bounteous-gurugram-bengaluru-8-to-13-years-041126013195?src=jobsearchDesk", "naukri"),
    ("Bounteous", "Automation Test Lead", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-automation-test-lead-bounteous-gurugram-bengaluru-8-to-13-years-051126033173?src=jobsearchDesk", "naukri"),
    ("Akraya (Product Co.)", "Sr Test Automation Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-sr-test-automation-engineer-akraya-bengaluru-8-to-11-years-041226032220?src=jobsearchDesk", "naukri"),
    ("V Group Inc", "QA Automation Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qa-automation-engineer-v-group-inc-bengaluru-5-to-10-years-031226048662?src=jobsearchDesk", "naukri"),
    ("EPAM Systems", "Senior Java Automation Test Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-senior-java-automation-test-engineer-epam-systems-kochi-bengaluru-6-to-11-years-301126018760?src=jobsearchDesk", "naukri"),
    ("EPAM Systems", "Automation Engineer using Java-Selenium (F2F)", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-automation-engineer-using-java-selenium-f2f-interview-epam-systems-kochi-bengaluru-6-to-11-years-010926038225?src=jobsearchDesk", "naukri"),
    ("Optum", "QE Automation Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qe-automation-engineer-optum-hyderabad-chennai-bengaluru-5-to-9-years-041226015241?src=directSearch", "naukri"),
    ("Virtusa", "QA Automation Lead", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qa-automation-lead-virtusa-hyderabad-chennai-bengaluru-6-to-10-years-281126009004?src=jobsearchDesk", "naukri"),
    ("Virtusa", "QA Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-qa-engineer-virtusa-hyderabad-chennai-bengaluru-5-to-10-years-041226014780?src=jobsearchDesk", "naukri"),
    ("Optum", "Senior Quality Engineer", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-senior-quality-engineer-optum-hyderabad-bengaluru-10-to-15-years-251026004129?src=jobsearchDesk", "naukri"),
    ("Mouser", "Software Quality Team Lead", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-immediate-opening-for-software-quality-team-lead-bangalore-mouser-bengaluru-10-to-15-years-031226046215?src=jobsearchDesk", "naukri"),
    ("HCLTech", "Test Architect", None, "Hybrid - Bengaluru", "https://www.naukri.com/job-listings-test-architect-hcltech-bengaluru-10-to-20-years-241126024495?src=directSearch", "naukri"),
    ("DXC Luxoft", "Senior QA (Req. VR-124577)", None, "Onsite - Bengaluru", "https://career.luxoft.com/jobs/senior-qa-26864", "company_site"),
]


def main() -> None:
    s = Settings.load()
    store = Store(s.db_path)
    profile = Profile.load(s.profile_path)
    llm = get_llm(s, store)

    for comp, title, sal, loc, url, src in APPLIED_SEED:
        j = Job(title=title, company=comp, location=loc, url=url, source=src, salary_text=sal, description=f"{title} at {comp} ({loc})")
        store.upsert_job(j)
        store.save_score(score_rules(j, profile))
        if not store.has_application(j.id):
            tier = "B" if src == "naukri" else "A"
            store.create_application(j.id, tier, "v3", src, dry_run=False, status="applied")

    q = SearchQuery()
    sources = [
        GreenhouseSource(["browserstack", "postman", "stripe", "razorpay"]),
        LeverSource(["atlassian"]),
        AshbySource(["linear"]),
    ]
    fetched: list[Job] = []
    for src in sources:
        try:
            fetched.extend(src.fetch(q))
        except Exception as e:
            print(f"source {src.name} warn:", e)

    merged = dedupe(fetched)
    scored_new: list[tuple[Job, object]] = []
    for j in merged:
        store.upsert_job(j)
        sc = score_job(j, profile, store, llm=llm)
        if not store.has_application(j.id) and sc.fit >= 45:
            scored_new.append((j, sc))

    scored_new.sort(key=lambda x: x[1].fit, reverse=True)
    tg = TelegramNotifier()
    notifier = tg if tg.configured() else ConsoleNotifier()
    shown = send_morning_digest(scored_new, notifier, limit=5, store=store)
    print(f"Seeded 20 applied jobs | Fetched {len(merged)} live ATS matches | Sent {len(shown)} digest cards via {notifier.name}")


if __name__ == "__main__":
    main()
