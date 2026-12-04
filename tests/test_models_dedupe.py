from jarvis.dedupe import dedupe
from jarvis.models import Job, canonical_url


def test_canonical_url_strips_tracking_and_linkedin_slug():
    assert canonical_url("https://www.linkedin.com/jobs/view/senior-sdet-at-acme-40123456/?trk=abc") == "linkedin.com/jobs/view/40123456"
    assert canonical_url("https://boards.greenhouse.io/acme/jobs/123?gh_src=xyz#app") == "boards.greenhouse.io/acme/jobs/123"


def test_dedupe_merges_same_role_across_sources():
    j1 = Job(
        title="Senior SDET",
        company="Hinge Health",
        location="Bengaluru",
        url="https://boards.greenhouse.io/hinge/jobs/1",
        source="greenhouse",
        description="Short",
    )
    j2 = Job(
        title="Senior SDET",
        company="Hinge Health",
        location="Bangalore, India",
        url="https://www.linkedin.com/jobs/view/999",
        source="linkedin_alert",
        description="Much longer JD with Playwright and TypeScript requirements",
        salary_text="35-45 LPA",
    )
    merged = dedupe([j1, j2])
    assert len(merged) == 1
    assert set(merged[0].sources) == {"greenhouse", "linkedin_alert"}
    assert "Playwright" in merged[0].description
    assert merged[0].salary_text == "35-45 LPA"
