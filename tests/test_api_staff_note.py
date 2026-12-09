"""Trust ticket 05: a staff decision needs a short note (ServiceNow incident management: an incident can't be
resolved without "Resolution notes"). AI stubbed. Seam: the HTTP API.

Expected values come from the answer key, docs/S1_TEST_CASES.md: case 7 (C7, ES2000 strike on invoice 5013 ->
staff, warranty fault).
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app

CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing."}
NOTE = "Tested the strike photo: coil burnt, inside the 36-month warranty."


def setup_function():
    db.reset_and_seed()


def waiting_claim(client):
    run = client.post("/refund-requests", json=CASE7, headers={"Idempotency-Key": "k-7"}).json()["run_id"]
    assert client.get(f"/refund-requests/{run}").json()["state"] == "AWAITING_REVIEW"
    return run


def decide(client, run, body):
    return client.post(f"/refund-requests/{run}/decision", json=body, headers={"Staff-Id": "S1"})


def test_a_decision_without_a_usable_note_is_refused_and_the_claim_keeps_waiting():
    client = TestClient(app)
    run = waiting_claim(client)
    for body in ({"action": "reject"}, {"action": "reject", "note": ""}, {"action": "reject", "note": "   ok   "},
                 {"action": "reject", "note": "x" * 501}):
        assert decide(client, run, body).status_code == 422, body
    assert client.get(f"/refund-requests/{run}").json()["state"] == "AWAITING_REVIEW"


def test_the_note_and_who_decided_are_kept_and_shown_to_staff():
    client = TestClient(app)
    run = waiting_claim(client)
    assert decide(client, run, {"action": "repair_replace", "note": f"  {NOTE}  "}).status_code == 202
    s = client.get(f"/refund-requests/{run}").json()
    assert s["state"] == "CLOSED_REPAIR_REPLACE"
    assert s["review"] == {"action": "repair_replace", "by": "S1", "note": NOTE}      # trimmed
    step = [h for h in s["history"] if h["step"] == "review"]
    assert len(step) == 1 and NOTE in step[0]["reason"] and "S1" in step[0]["reason"]


def test_the_customer_never_sees_the_note():
    client = TestClient(app)
    run = waiting_claim(client)
    decide(client, run, {"action": "reject", "note": NOTE})
    mine = client.get(f"/refund-requests/{run}/customer").json()
    listed = client.get("/customers/C7/claims").json()
    assert mine["status"] == "Declined"
    assert "coil" not in str(mine) and "coil" not in str(listed)
    assert "Our team reviewed your claim and was not able to accept it." in mine["reply"]   # reply still right
