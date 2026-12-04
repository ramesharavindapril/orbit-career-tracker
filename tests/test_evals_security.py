from jarvis.evals.golden import run_evals
from jarvis.kit import PolicyEngine, Store


def test_golden_eval_suite_and_agent_kit():
    res = run_evals()
    assert res["jd_passed"] == res["jd_total"]
    assert res["email_passed"] == res["email_total"]
    assert Store is not None and PolicyEngine is not None
