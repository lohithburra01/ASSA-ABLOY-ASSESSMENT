"""Ticket 07: credit retries and FAILED (PDF S1.5, S1.Q2). AI stubbed.

The fake credit service has a "down" switch ('stage crew'): down N times, or always.
Expected values come from the answer key, docs/S1_TEST_CASES.md cases 16 and 17 (built on case 1).
"""
from fastapi.testclient import TestClient

from app import config, credit_service, db, worker
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}


def setup_function():
    db.reset_and_seed()
    credit_service.reset()


def submit(client, key):
    return client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": key}).json()["run_id"]


def no_waiting(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)   # keep the test fast; the real wait is ~1s, 2s


def test_case16_down_twice_then_up_credits_once_with_2_retries_visible(monkeypatch):
    no_waiting(monkeypatch)
    monkeypatch.setattr(config, "CREDIT_DOWN_TIMES", 2)
    client = TestClient(app)
    run_id = submit(client, "k-16")

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "REFUNDED"
    assert s["outcome"]["credit_nzd"] == 265.0
    assert s["outcome"]["sgr_number"] == "SGR-000001"
    failed = [h for h in s["history"] if h["step"] == "credit" and "failed" in h["reason"]]
    assert len(failed) == 2                        # the 2 retries, visible in the history
    assert db.payments_for(run_id) == [265.0]
    assert credit_service.calls == 3


def test_case17_always_down_ends_failed_after_3_attempts_with_no_credit(monkeypatch):
    no_waiting(monkeypatch)
    monkeypatch.setattr(config, "CREDIT_DOWN_TIMES", -1)    # -1 = always down
    client = TestClient(app)
    run_id = submit(client, "k-17")

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "FAILED"
    assert s["outcome"]["sgr_number"] is None      # no SGR number without a credit
    assert s["outcome"]["credit_nzd"] is None
    assert credit_service.calls == 3
    assert db.payments_for(run_id) == []
    assert any("gave up after 3 attempts" in h["reason"] for h in s["history"] if h["step"] == "credit")

    worker.resume_unfinished()                     # a FAILED run is finished: a restart leaves it alone
    assert credit_service.calls == 3


def test_crash_after_the_credit_call_then_resume_still_one_credit(monkeypatch):
    client = TestClient(app, raise_server_exceptions=False)
    monkeypatch.setattr(config, "CRASH_AFTER_CREDIT_CALL", True)
    run_id = submit(client, "k-07c")
    assert client.get(f"/refund-requests/{run_id}").json()["state"] == "REFUNDING"   # died mid-step
    assert db.payments_for(run_id) == [265.0]      # the credit service did book it

    monkeypatch.setattr(config, "CRASH_AFTER_CREDIT_CALL", False)
    worker.resume_unfinished()                     # the credit step runs again from the top

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "REFUNDED"
    assert credit_service.calls == 2               # called twice ...
    assert db.payments_for(run_id) == [265.0]      # ... but the run id as key means one credit
