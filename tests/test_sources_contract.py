import httpx

from jarvis.models import Job, SearchQuery
from jarvis.sources import AshbySource, GreenhouseSource, LeverSource, parse_alert_email


def _assert_contract(src, query):
    jobs = src.fetch(query)
    assert isinstance(jobs, list)
    for j in jobs:
        assert isinstance(j, Job)
        assert j.title and j.company and j.url and j.source == src.name


def test_ats_sources_contract_with_mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "greenhouse" in u:
            return httpx.Response(200, json={"jobs": [{"title": "Senior SDET", "location": {"name": "Bengaluru"}, "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "content": "<p>Playwright TypeScript</p>"}]})
        if "lever" in u:
            return httpx.Response(200, json=[{"text": "Lead SDET", "hostedUrl": "https://jobs.lever.co/acme/2", "categories": {"location": "Remote - India"}, "descriptionPlain": "Playwright CI/CD"}])
        if "ashby" in u:
            return httpx.Response(200, json={"jobs": [{"title": "Test Automation Architect", "location": "Bengaluru", "jobUrl": "https://jobs.ashbyhq.com/acme/3", "descriptionPlain": "TypeScript Playwright", "isRemote": True}]})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    q = SearchQuery()
    for src in (GreenhouseSource(["acme"], client), LeverSource(["acme"], client), AshbySource(["acme"], client)):
        _assert_contract(src, q)


def test_gmail_alert_parser_extracts_linkedin_and_naukri():
    html = """
    <div><a href="https://www.linkedin.com/jobs/view/123456">Senior SDET</a> | Acme Corp | Bengaluru | 35-45 LPA</div>
    <div><a href="https://www.naukri.com/job-listings-lead-sdet-beta-bengaluru-7-to-10-years-999">Lead SDET</a> | Beta Tech | Bengaluru</div>
    """
    jobs = parse_alert_email("jobalerts-noreply@linkedin.com", "New SDET jobs", html)
    assert len(jobs) == 2
    assert jobs[0].salary_text == "35-45 LPA"
    assert jobs[0].source == "linkedin_alert"
