"""Trust ticket 03: honest rejection replies (failure log F9, F10). AI stubbed unless a test replaces it.

Seam: the HTTP API. Expected values come from the answer key, docs/S1_TEST_CASES.md:
case 3 (C3, deadlatch on invoice 5002, past 14 days -> REJECTED by code, rule R9) and
case 7 (C7, ES2000 strike on invoice 5013 -> staff).
Contact line: ASSA ABLOY NZ returns policy R3 ("your Sales Representative or our Customer Service team").
"""
from fastapi.testclient import TestClient

from app import ai, config, credit_service, db, replies
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}
CASE3 = {"customer_id": "C3", "message": "Please take back the 002 deadlatch on invoice 5002."}
CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing."}
CONTACT = "If you have questions, please contact your Sales Representative or our Customer Service team."
SIGN_OFF = "Kind regards,\nASSA ABLOY New Zealand"


def setup_function():
    db.reset_and_seed()
    ai.reset()
    credit_service.reset()


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def status(client, run_id):
    return client.get(f"/refund-requests/{run_id}").json()


def reply_tasks(monkeypatch):
    """Records every model call made for the reply step (the real gateway still answers)."""
    seen, real = [], ai.complete

    def spy(run_id, task, messages, **kw):
        if task == "reply":
            seen.append(run_id)
        return real(run_id, task, messages, **kw)
    monkeypatch.setattr(replies.ai, "complete", spy)
    return seen


def fake_reply_model(monkeypatch, text):
    real = ai.complete

    def model(run_id, task, messages, **kw):
        if task != "reply":
            return real(run_id, task, messages, **kw)
        return type("R", (), {"choices": [type("C", (), {"message": type("M", (), {"content": text})})]})
    monkeypatch.setattr(replies.ai, "complete", model)


def test_code_rejection_is_written_by_code_with_rule_contact_and_sign_off(monkeypatch):
    calls = reply_tasks(monkeypatch)
    client = TestClient(app)
    run = submit(client, CASE3, "k-3")
    s = status(client, run)
    assert s["state"] == "REJECTED"
    assert run not in calls                                  # no AI call for a rejection
    assert "thank you for your claim" in s["reply"]
    assert "All goods must be returned within 14 days of the original order being placed." in s["reply"]
    assert CONTACT in s["reply"]
    assert s["reply"].endswith(SIGN_OFF) and s["reply"].count("regards") == 1
    assert any(h["step"] == "reply" and "by code" in h["reason"] for h in s["history"])


def test_staff_rejection_says_our_team_reviewed_it_and_gives_no_invented_reason(monkeypatch):
    calls = reply_tasks(monkeypatch)
    client = TestClient(app)
    run = submit(client, CASE7, "k-7")
    assert status(client, run)["state"] == "AWAITING_REVIEW"
    client.post(f"/refund-requests/{run}/decision", json={"action": "reject", "note": "Checked the claim against the invoice."}, headers={"Staff-Id": "S1"})
    s = status(client, run)
    assert s["state"] == "REJECTED"
    assert run not in calls
    assert "Our team reviewed your claim and was not able to accept it." in s["reply"]
    assert "criteria" not in s["reply"]                     # F9: the invented reason
    assert CONTACT in s["reply"] and s["reply"].endswith(SIGN_OFF)


def test_staff_rejection_of_a_claim_with_no_invoice_does_not_mention_a_missing_invoice():
    client = TestClient(app)       # answer key case 11: C11 names C8's invoice, so no invoice is found
    run = submit(client, {"customer_id": "C11", "message": "Credit invoice 5014 please, the panic bolt was damaged."},
                 "k-11")
    assert status(client, run)["state"] == "AWAITING_REVIEW"
    client.post(f"/refund-requests/{run}/decision", json={"action": "reject", "note": "Invoice 5014 is not theirs."},
                headers={"Staff-Id": "S1"})
    s = status(client, run)
    assert s["state"] == "REJECTED"
    assert "invoice" not in s["reply"].lower() and "not identified" not in s["reply"]
    assert CONTACT in s["reply"] and s["reply"].endswith(SIGN_OFF)


def test_control_characters_in_an_ai_reply_never_reach_the_customer(monkeypatch):
    fake_reply_model(monkeypatch, "Hello {customer}, your claim for {product} is approved.\u0001 Your SGR "
                                  "number is {sgr_number} and a credit of {credit} has been raised.\x07")
    client = TestClient(app)
    s = status(client, submit(client, CASE1, "k-1"))
    assert s["state"] == "REFUNDED"
    assert "\u0001" not in s["reply"] and "\x07" not in s["reply"]
    assert "approved. Your SGR number is SGR-000001" in s["reply"]
    assert s["reply"].endswith(SIGN_OFF)


def test_a_sign_off_written_by_the_ai_is_not_doubled(monkeypatch):
    fake_reply_model(monkeypatch, "Hello {customer}, your claim for {product} is approved. SGR {sgr_number}, "
                                  "credit {credit}.\n\nBest regards,\nASSA ABLOY New Zealand")
    client = TestClient(app)
    s = status(client, submit(client, CASE1, "k-1"))
    assert s["reply"].endswith(SIGN_OFF) and s["reply"].count("regards") == 1


def test_every_end_state_reply_ends_with_the_sign_off_exactly_once(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)
    client = TestClient(app)
    runs = [submit(client, CASE1, "k-a"), submit(client, CASE3, "k-b"),
            submit(client, {"customer_id": "C99", "message": "x"}, "k-c")]
    repair = submit(client, CASE7, "k-d")
    client.post(f"/refund-requests/{repair}/decision", json={"action": "repair_replace", "note": "Checked the claim against the invoice."}, headers={"Staff-Id": "S1"})
    runs.append(repair)
    monkeypatch.setattr(config, "CREDIT_DOWN_TIMES", -1)
    runs.append(submit(client, {"customer_id": "C2", "message": "The four CY110 cylinders we ordered last week, "
                                "we don't need them anymore, the job got cancelled."}, "k-f"))
    states = set()
    for run in runs:
        s = status(client, run)
        states.add(s["state"])
        assert s["reply"].endswith(SIGN_OFF), s["state"]
        assert s["reply"].count(SIGN_OFF) == 1 and s["reply"].count("regards") == 1, s["state"]
    assert states == {"REFUNDED", "REJECTED", "REJECTED_INVALID", "CLOSED_REPAIR_REPLACE", "FAILED"}
