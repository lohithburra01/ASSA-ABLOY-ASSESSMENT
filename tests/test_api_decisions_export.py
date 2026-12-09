"""Trust ticket 06: staff can download every staff decision as one Markdown file (GET /staff/decisions.md).
AI stubbed. Seam: the HTTP API.

Expected values come from the answer key, docs/S1_TEST_CASES.md: case 7 (C7, ES2000 strike on invoice 5013 ->
staff, row 7, warranty fault), case 8 (C8, panic bolt on invoice 5014 -> staff), case 2 (C2 -> decided by code).
"""
from fastapi.testclient import TestClient

from app import config, db
from app.main import app

CASE2 = {"customer_id": "C2",
         "message": "The four CY110 cylinders we ordered last week, we don't need them anymore, the job got cancelled."}
CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing."}
CASE8 = {"customer_id": "C8", "message": "The J-883TD panic bolt on invoice 5014 arrived with a bent touch bar."}
NOTE = "Tested the strike photo: coil burnt, inside the 36-month warranty."
SIGNED_IN = {"X-MS-CLIENT-PRINCIPAL-NAME": "alice@contoso.onmicrosoft.com"}   # set only by Container Apps auth


def setup_function():
    db.reset_and_seed()


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def export(client, headers=None):
    return client.get("/staff/decisions.md", headers=headers or {})


def test_the_export_needs_the_staff_sign_in(monkeypatch):
    monkeypatch.setattr(config, "AUTH_MODE", "azure")
    client = TestClient(app)
    assert export(client).status_code == 401
    assert export(client, {"Staff-Id": "S1"}).status_code == 401          # a typed staff id is not enough
    r = export(client, SIGNED_IN)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")


def test_a_decided_claim_appears_with_its_note_checks_route_and_who_decided():
    client = TestClient(app)
    run = submit(client, CASE7, "k-7")
    status = client.get(f"/refund-requests/{run}").json()
    assert status["state"] == "AWAITING_REVIEW"
    client.post(f"/refund-requests/{run}/decision", json={"action": "repair_replace", "note": NOTE},
                headers={"Staff-Id": "S1"})

    md = export(client).text
    assert run in md
    assert "C7" in md and CASE7["message"] in md
    assert NOTE in md and "repair_replace" in md and "S1" in md
    assert f"row {status['outcome']['row']}" in md.lower()                 # the row that sent it to staff
    for check in status["checks"]:                                         # the code's checks, as a list
        assert check["question"] in md
    assert status["ai_summary"] in md


def test_undecided_and_code_decided_claims_are_left_out_and_newest_decision_comes_first():
    client = TestClient(app)
    auto = submit(client, CASE2, "k-2")                                    # decided by code, no staff
    waiting = submit(client, CASE8, "k-8")                                 # still waiting for staff
    first = submit(client, CASE7, "k-7")
    client.post(f"/refund-requests/{first}/decision", json={"action": "reject", "note": "First decision, checked."},
                headers={"Staff-Id": "S1"})
    second = submit(client, CASE7, "k-7b")
    client.post(f"/refund-requests/{second}/decision", json={"action": "reject", "note": "Second decision, checked."},
                headers={"Staff-Id": "S2"})

    md = export(client).text
    assert auto not in md and waiting not in md
    assert md.index(second) < md.index(first)


def test_customer_text_cannot_break_the_file_layout():
    client = TestClient(app)
    tricky = {**CASE7, "message": CASE7["message"] + "\n## Fake heading\x07"}
    run = submit(client, tricky, "k-7x")
    client.post(f"/refund-requests/{run}/decision", json={"action": "reject", "note": "Checked it, no fault found."},
                headers={"Staff-Id": "S1"})
    md = export(client).text
    assert "\n## Fake heading" not in md and "\x07" not in md
