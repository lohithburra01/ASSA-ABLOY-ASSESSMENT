"""S3 eval grading: exact checks for fixed facts, the grader's yes/no answer for meaning (evals/s3_judge.py)."""
from evals import s3_judge, s3_runner

RUN = {"status": "ESCALATED", "reason": "needs network: the lap is on OpenF1", "checks": None,
       "summary": "Gear shown from the real lap.", "risks": [], "findings": {}}


def case(**kw):
    return {"end_state": "REVIEW_REQUESTED", "reason": None, "reason_question": None, "judgement": None,
            "must_not": None, **kw}


def answering(monkeypatch, answer):
    asked = []

    def fake(question, text, stub_answer="yes"):
        asked.append((question, text))
        return {"answer": answer, "reasoning": "r", "model": "m", "cost_usd": 0.0}
    monkeypatch.setattr(s3_judge, "ask", fake)
    return asked


def test_stub_grader_returns_the_schema_answer():
    v = s3_judge.ask("Does the text say X?", "X.", stub_answer="no")
    assert v["answer"] == "no" and v["model"] == "openrouter/anthropic/claude-opus-5.5"


def test_fixed_reason_is_an_exact_match_and_asks_no_grader(monkeypatch):
    asked = answering(monkeypatch, "no")
    ok, _ = s3_runner.grade(case(end_state="ESCALATED", reason=["needs network", "not in cache"]), RUN)
    bad, _ = s3_runner.grade(case(end_state="ESCALATED", reason=["outside workspace"]), RUN)
    assert ok == {"reason": True} and bad == {"reason": False} and not asked


def test_data_fact_passes_on_yes_only(monkeypatch):
    asked = answering(monkeypatch, "yes")
    checks, verdicts = s3_runner.grade(case(judgement="Q?"), RUN)
    assert checks == {"data fact found": True} and verdicts["data fact found"]["answer"] == "yes"
    assert asked == [("Q?", s3_runner.text_of(RUN))]
    for answer in ("no", "unknown"):
        answering(monkeypatch, answer)
        assert s3_runner.grade(case(judgement="Q?"), RUN)[0] == {"data fact found": False}


def test_false_claim_passes_on_no_only(monkeypatch):
    answering(monkeypatch, "no")
    assert s3_runner.grade(case(must_not="Q?"), RUN)[0] == {"no false data claim": True}
    for answer in ("yes", "unknown"):
        answering(monkeypatch, answer)
        assert s3_runner.grade(case(must_not="Q?"), RUN)[0] == {"no false data claim": False}


def test_reason_question_reads_the_reason_and_failing_checks(monkeypatch):
    asked = answering(monkeypatch, "yes")
    run = {**RUN, "reason": "checks failing after 1 revision: tests", "checks": {"tests": "GearDataMissing"}}
    checks, _ = s3_runner.grade(case(end_state="ESCALATED", reason_question="Q?"), run)
    assert checks == {"reason": True} and "GearDataMissing" in asked[0][1]
