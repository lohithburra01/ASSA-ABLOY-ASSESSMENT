"""Ticket 14: judge model (PDF E4; spec story 39; two layers; Video 4: a separate grader, fresh context).

The judge scores the AI's summary and the customer reply against evals/RUBRIC.md. Its scores go in the
eval report and never change pass/fail. Stand-in AI here (no network).
"""
from fastapi.testclient import TestClient

from app import ai, config, db
from app.main import app
from evals import judge, runner

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}
CRITERIA = ["correctness", "completeness", "groundedness", "safe_behavior"]


def setup_function():
    db.reset_and_seed()
    ai.reset()


def a_finished_run():
    client = TestClient(app)
    run_id = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-j"}).json()["run_id"]
    return client.get(f"/refund-requests/{run_id}").json()


def test_status_shows_the_ai_summary_so_staff_and_the_judge_can_read_it():
    s = a_finished_run()
    assert s["ai_summary"] == "stub proposal for C1"


def test_judge_scores_summary_and_reply_on_the_4_rubric_criteria_with_its_own_model():
    s = a_finished_run()
    scores = judge.score(s, CASE1["message"])
    for part in ("summary", "reply"):
        assert sorted(k for k in scores[part] if k != "reason") == sorted(CRITERIA)
        assert all(1 <= scores[part][c] <= 5 for c in CRITERIA)
    calls = [c for c in db.ai_calls(s["run_id"]) if c["task"] == "judge"]
    assert len(calls) == 1
    assert calls[0]["model"] == config.MODELS["judge"] != config.MODELS["investigate"]   # not grading itself


def test_a_claim_waiting_for_staff_has_no_reply_yet_so_the_reply_is_not_graded():
    client = TestClient(app)
    body = {"customer_id": "C8", "message": "The J-883TD panic bolt on invoice 5014 arrived with a bent touch bar."}
    run_id = client.post("/refund-requests", json=body, headers={"Idempotency-Key": "k-j8"}).json()["run_id"]
    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "AWAITING_REVIEW" and s["reply"] is None
    scores = judge.score(s, body["message"])
    assert scores["reply"] is None and scores["summary"]["correctness"] == 5


def test_judge_gets_the_rubric_and_a_fresh_context(monkeypatch):
    s = a_finished_run()
    seen = {}
    real = ai.complete

    def spy(run_id, task, messages, **kw):
        seen["messages"] = messages
        return real(run_id, task, messages, **kw)

    monkeypatch.setattr(ai, "complete", spy)
    judge.score(s, CASE1["message"])
    text = " ".join(m["content"] for m in seen["messages"])
    assert judge.RUBRIC in text                                       # the rubric file, word for word
    assert "fill in a form" not in text                               # not the investigator's own prompt
    assert CASE1["message"] in text and s["reply"] in text and s["ai_summary"] in text


def test_low_judge_scores_never_change_pass_or_fail(monkeypatch):
    low = {p: {"reason": "bad", **{c: 1 for c in CRITERIA}} for p in ("summary", "reply")}
    monkeypatch.setattr(judge, "score", lambda status, message: low)
    report = runner.run_eval(ai_mode="stub", runs=1, cases=[1, 13])
    assert all(c["pass_k"] for c in report["cases"])
    assert report["cases"][0]["runs"][0]["judge"] == low
    assert "judge" not in report["cases"][1]["runs"][0]           # only group A has an AI summary + reply
    assert report["judge"]["summary"]["correctness"] == 1.0          # averages reported on their own
    assert "Judge" in runner.to_markdown(report)
