"""Ticket 01: case 1 end to end through the HTTP API (the main seam, spec Testing Decisions).

Needs the local Postgres: `docker compose up -d`.
Expected values come from the answer key, docs/S1_TEST_CASES.md case 1 (ASSA ABLOY NZ).
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app


def setup_function():
    db.reset_and_seed()


def test_case1_damaged_closer_gets_an_sgr_number_and_265_nzd_credit():
    client = TestClient(app)

    r = client.post("/refund-requests", json={
        "customer_id": "C1",
        "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR.",
    }, headers={"Idempotency-Key": "k-1"})
    assert r.status_code == 202
    run_id = r.json()["run_id"]

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "REFUNDED"
    # 1 closer x $265, no restocking fee on damage (R3); SGR number issued (R5)
    assert s["outcome"] == {"row": 13, "source": "R3; R5", "sgr_number": "SGR-000001", "credit_nzd": 265.0}
    steps = [h["step"] for h in s["history"]]
    assert steps == ["validate", "investigate", "decide", "credit", "credit", "reply"]   # credit: call, then SGR issued
    for h in s["history"]:
        assert set(h) == {"time", "step", "reason", "row", "source"}
    decide = [h for h in s["history"] if h["step"] == "decide"]
    assert [(h["row"], h["source"]) for h in decide] == [(13, "R3; R5")]

    # exactly one credit, for exactly 1 of the 2 closers (quantity from the claim, price from the DB)
    assert db.payments_for(run_id) == [265.0]
