from jarvis.agent.digest_flow import handle_inbound_command
from jarvis.config import Settings
from jarvis.db import Store
from jarvis.facts import Profile
from jarvis.interviews import evaluate_mock_answer, generate_mock_question, generate_mock_questions, generate_thank_you_draft
from jarvis.models import Job, Score
from jarvis.nl_query import answer_pipeline_query
from jarvis.notify import ConsoleNotifier
from jarvis.policy import PolicyEngine


def test_nl_query_and_mock_interview_helpers():
    store = Store()
    profile = Profile.load(Settings.load().profile_path)
    policy = PolicyEngine(store, profile)
    notifier = ConsoleNotifier()

    j = Job(title="Senior SDET", company="Postman", location="Bengaluru", url="https://boards.greenhouse.io/pm/1", source="greenhouse")
    store.upsert_job(j)
    store.save_score(Score(job_id=j.id, fit=85, reason="Strong", missing=["graphql"], profile_hash=profile.hash))
    store.create_application(j.id, "A", "v3", "naukri", dry_run=False, status="applied")

    ans = handle_inbound_command("how many applications?", [], {}, store, policy, notifier)
    assert "1 total applications" in ans
    assert "graphql" in answer_pipeline_query("top skill gaps?", store)

    qs = generate_mock_questions("Senior SDET", "Postman")
    assert len(qs) == 3
    ty = generate_thank_you_draft("Postman", "Priya", "Senior SDET")
    assert "Priya" in ty and "Postman" in ty

    mq = generate_mock_question("Senior SDET", "CI/CD & Flake Control", "Postman")
    assert "Postman" in mq["question"]
    ev = evaluate_mock_answer("Senior SDET", "CI/CD & Flake Control", mq["question"], "We run 200+ daily CI runs with Playwright and cut flake rate to <0.5%.", store=store)
    assert ev["score"] >= 50 and ev["strengths"]
