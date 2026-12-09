"""Ticket 04: staff review and 48h expiry (PDF S1.6, S1.7, S1.Q3). AI stubbed.

Expected values come from the answer key, docs/S1_TEST_CASES.md cases 7, 8, 13, 14.
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app

CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing, the door stays locked."}
CASE8 = {"customer_id": "C8", "message": "The J-883TD panic bolt on invoice 5014 arrived with a bent touch bar."}


def setup_function():
    db.reset_and_seed()


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def test_cases_7_and_8_wait_for_staff_and_credit_nothing():
    client = TestClient(app)
    for body, key, row in [(CASE7, "k-7", 7), (CASE8, "k-8", 12)]:
        run_id = submit(client, body, key)
        s = client.get(f"/refund-requests/{run_id}").json()
        assert s["state"] == "AWAITING_REVIEW"
        assert s["outcome"]["row"] == row
        assert s["outcome"]["sgr_number"] is None
        assert db.payments_for(run_id) == []


def decide_as(client, run_id, action, staff="S1"):
    return client.post(f"/refund-requests/{run_id}/decision", json={"action": action, "note": "Checked the claim against the invoice."},
                       headers={"Staff-Id": staff})


def test_case14_waiting_run_survives_restart_then_staff_credit_pays_1478(monkeypatch):
    from app import workflow
    client = TestClient(app)
    run_id = submit(client, CASE8, "k-14")

    # "restart": a brand-new graph built only from what is saved in Postgres
    fresh = workflow.PostgresSaver(workflow.psycopg.connect(
        workflow.config.DATABASE_URL, autocommit=True, prepare_threshold=0, row_factory=workflow.dict_row))
    monkeypatch.setattr(workflow, "graph", workflow.build_graph(fresh))

    r = decide_as(client, run_id, "credit")
    assert r.status_code == 202
    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "REFUNDED"
    assert s["outcome"]["credit_nzd"] == 1478.0
    assert s["outcome"]["sgr_number"] == "SGR-000001"
    assert s["outcome"]["source"] == "R4"
    steps = [h["step"] for h in s["history"]]
    assert steps == ["validate", "investigate", "decide", "review", "credit", "credit", "reply"]   # AI ran once
    assert db.payments_for(run_id) == [1478.0]


def test_staff_reject_and_repair_replace_end_the_run_without_payment():
    client = TestClient(app)
    for action, end in [("reject", "REJECTED"), ("repair_replace", "CLOSED_REPAIR_REPLACE")]:
        run_id = submit(client, CASE7, f"k-7-{action}")
        assert decide_as(client, run_id, action).status_code == 202
        assert client.get(f"/refund-requests/{run_id}").json()["state"] == end
        assert db.payments_for(run_id) == []


def test_decision_is_refused_unless_the_run_is_waiting():
    client = TestClient(app)
    done = submit(client, {"customer_id": "C1", "message": "Invoice 5001: one closer arrived cracked."}, "k-1")
    assert decide_as(client, done, "credit").status_code == 409          # already REFUNDED
    waiting = submit(client, CASE8, "k-8")
    assert decide_as(client, waiting, "credit", staff="").status_code == 422   # no staff id
    assert decide_as(client, waiting, "approve").status_code == 422      # not one of the 3 actions
    assert decide_as(client, waiting, "reject").status_code == 202
    assert decide_as(client, waiting, "credit").status_code == 409       # second decision refused
    assert db.payments_for(waiting) == []


def test_case13_nobody_decides_for_49h_then_expired(monkeypatch):
    from app import config, worker
    client = TestClient(app)
    run_id = submit(client, CASE7, "k-13")

    monkeypatch.setattr(config, "CLOCK_OFFSET_HOURS", 47)
    worker.expire_reviews()
    assert client.get(f"/refund-requests/{run_id}").json()["state"] == "AWAITING_REVIEW"  # not yet

    monkeypatch.setattr(config, "CLOCK_OFFSET_HOURS", 49)
    worker.expire_reviews()
    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "EXPIRED"
    assert [h["step"] for h in s["history"]][-2:] == ["expire", "reply"]
    assert decide_as(client, run_id, "credit").status_code == 409   # too late
    assert db.payments_for(run_id) == []
