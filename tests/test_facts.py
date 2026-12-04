from jarvis.facts import Facts


def test_facts_never_invent_or_return_placeholders(tmp_path):
    p = tmp_path / "facts.yaml"
    p.write_text(
        'full_name: "Ramesh Aravind"\n'
        'notice_period: "30 days"\n'
        'current_ctc: "[FILL IN]"\n'
        'expected_ctc: "35+ LPA"\n'
        'email: "ramesh@example.com"\n'
        'phone: "+91 8056257062"\n'
    )
    f = Facts.load(str(p))
    assert f.answer("What is your notice period?") == "30 days"
    assert f.answer("What is your expected CTC?") == "35+ LPA"
    assert f.answer("What is your current CTC?") is None  # placeholder => must pause & ask
    assert f.answer("Do you have a valid US B1 visa?") is None  # unknown => never guess
    trimmed = f.trimmed_profile()
    assert "phone" not in trimmed
    assert "current_ctc" not in trimmed
