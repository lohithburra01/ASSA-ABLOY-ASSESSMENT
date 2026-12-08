"""Ticket 03: a run survives a crash and carries on from its last saved step (PDF S1.4, S1.Q3).

The crash is a config switch ('stage crew'): the app dies just before the named step.
'Restart' = the worker's startup pass over unfinished runs.
"""
from fastapi.testclient import TestClient

from app import config, db, worker
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}


def setup_function():
    db.reset_and_seed()


def test_crash_after_investigate_then_restart_finishes_without_rerunning_the_ai(monkeypatch):
    client = TestClient(app, raise_server_exceptions=False)

    monkeypatch.setattr(config, "CRASH_BEFORE_STEP", "decide")
    run_id = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-03"}).json()["run_id"]

    stuck = client.get(f"/refund-requests/{run_id}").json()
    assert stuck["state"] == "VERIFYING"
    assert [h["step"] for h in stuck["history"]] == ["validate", "investigate"]
    assert db.payments_for(run_id) == []

    monkeypatch.setattr(config, "CRASH_BEFORE_STEP", None)
    worker.resume_unfinished()          # what the app does when it starts again

    done = client.get(f"/refund-requests/{run_id}").json()
    assert done["state"] == "REFUNDED"
    assert done["outcome"]["row"] == 13 and done["outcome"]["credit_nzd"] == 265.0
    # investigate appears once: the AI step was not run again
    assert [h["step"] for h in done["history"]] == ["validate", "investigate", "decide", "credit", "credit", "reply"]
    assert db.payments_for(run_id) == [265.0]


def test_finished_runs_are_left_alone_on_restart():
    client = TestClient(app)
    run_id = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-03b"}).json()["run_id"]
    worker.resume_unfinished()
    assert db.payments_for(run_id) == [265.0]
