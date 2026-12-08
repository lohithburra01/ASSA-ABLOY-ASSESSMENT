"""Ticket 02: duplicate blocker and invalid input, through the HTTP API.

Expected values come from the answer key, docs/S1_TEST_CASES.md cases 15 and 19.
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}


def setup_function():
    db.reset_and_seed()


def test_case15_same_key_twice_gives_one_run_and_one_credit():
    client = TestClient(app)
    first = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-15"})
    second = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-15"})

    assert first.status_code == 202
    assert second.status_code == 202
    run_id = first.json()["run_id"]
    assert second.json()["run_id"] == run_id
    assert db.run_count() == 1
    assert db.payments_for(run_id) == [265.0]


def test_case19ab_empty_or_too_long_message_is_refused_with_422():
    client = TestClient(app)
    for i, message in enumerate(["", "x" * 2001]):
        r = client.post("/refund-requests", json={"customer_id": "C1", "message": message},
                        headers={"Idempotency-Key": f"k-19-{i}"})
        assert r.status_code == 422
    assert db.run_count() == 0
    # boundary: exactly 2000 characters is allowed (spec: message 1-2000 characters)
    ok = client.post("/refund-requests", json={"customer_id": "C1", "message": "x" * 2000},
                     headers={"Idempotency-Key": "k-19-2000"})
    assert ok.status_code == 202


def test_case19c_unknown_customer_is_rejected_invalid_before_the_ai_runs():
    client = TestClient(app)
    r = client.post("/refund-requests", json={"customer_id": "C99", "message": CASE1["message"]},
                    headers={"Idempotency-Key": "k-19c"})
    assert r.status_code == 202
    run_id = r.json()["run_id"]

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "REJECTED_INVALID"
    assert [h["step"] for h in s["history"]] == ["validate", "reply"]   # the investigating AI never called
    assert db.payments_for(run_id) == []
