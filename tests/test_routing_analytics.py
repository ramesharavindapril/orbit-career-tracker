from jarvis.analytics import compare_offers, skill_gap_radar, source_bakeoff_stats
from jarvis.db import Store
from jarvis.models import Job, Score
from jarvis.routing import route_job


def test_routing_and_analytics():
    store = Store()
    j1 = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://boards.greenhouse.io/pm/1", source="greenhouse")
    j2 = Job(title="Lead SDET", company="Razorpay", location="Bengaluru", url="https://www.linkedin.com/jobs/view/2", source="linkedin_alert")
    store.upsert_job(j1)
    store.upsert_job(j2)
    s1 = Score(job_id=j1.id, fit=85, reason="Strong", missing=["graphql"], profile_hash="p1")
    s2 = Score(job_id=j2.id, fit=75, reason="Good", missing=["graphql", "appium"], profile_hash="p1")
    store.save_score(s1)
    store.save_score(s2)

    assert route_job(j1, s1).action == "auto_apply"
    assert route_job(j2, s2, known_connections={"Razorpay"}).action == "referral_first"

    gaps = skill_gap_radar(store)
    assert gaps[0] == ("graphql", 2)
    stats = source_bakeoff_stats(store)
    assert len(stats) == 2

    ranked = compare_offers([
        {"company": "CoA", "fixed_lpa": 34, "variable_lpa": 4, "joining_bonus_lpa": 2},
        {"company": "CoB", "fixed_lpa": 38, "variable_lpa": 3, "joining_bonus_lpa": 3},
    ])
    assert ranked[0]["company"] == "CoB"
