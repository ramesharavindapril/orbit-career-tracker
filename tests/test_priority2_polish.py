from jarvis.db import Store
from jarvis.interviews import evaluate_mock_answer, generate_mock_question, strip_llm_preamble


class _PreambleLLM:
    name = "fake-preamble"

    def complete(self, prompt: str, tier: str = "cheap", purpose: str = "") -> str:
        return "Here is your interview question:\n---\nHow do you prevent flaky Playwright selectors?\n---"


def test_strip_llm_preamble_and_clean_mock_log(tmp_path):
    assert strip_llm_preamble("Here is your interview question:\n---\nWhat is CI?\n---") == "What is CI?"
    q = generate_mock_question("Senior SDET", "Playwright & UI Architecture", "Postman", llm=_PreambleLLM())
    assert q["question"] == "How do you prevent flaky Playwright selectors?"

    store = Store(tmp_path / "mock.sqlite")
    ev = evaluate_mock_answer(
        "Senior SDET",
        "Playwright & UI Architecture",
        q["question"],
        "I use data-testid locators, Playwright auto-wait, and CI flake retries under 0.5%.",
        store=store,
    )
    decs = store.decisions(limit=5)
    assert len(decs) == 1
    assert decs[0]["actor"] == "mock_interview"
    assert decs[0]["reason"] == f"Playwright & UI Architecture · score {ev['score']}"
    assert "Here is your interview question" not in decs[0]["reason"]
