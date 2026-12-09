"""Ticket 11: customer reply (spec story 34). The cheap model writes the words; code fills every number.

The model may only use {placeholders} for anything with a digit (amount, SGR number, invoice, product code,
rule quote). Any digit it writes itself, or a missing required placeholder -> one retry -> code's own template.
"""
import json

from fastapi.testclient import TestClient

from app import ai, config, credit_service, db, replies, workflow
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}
CASE3 = {"customer_id": "C3", "message": "Please take back the 002 deadlatch on invoice 5002."}
CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing."}


def setup_function():
    db.reset_and_seed()
    ai.reset()
    credit_service.reset()


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def status(client, run_id):
    return client.get(f"/refund-requests/{run_id}").json()


def test_credited_reply_carries_the_sgr_number_and_amount_from_code():
    client = TestClient(app)
    s = status(client, submit(client, CASE1, "k-1"))
    assert "SGR-000001" in s["reply"] and "$265.00 NZD" in s["reply"]
    assert s["history"][-1]["step"] == "reply"


def test_rejected_reply_quotes_the_rule_word_for_word():
    client = TestClient(app)
    s = status(client, submit(client, CASE3, "k-3"))
    assert s["state"] == "REJECTED"
    assert "All goods must be returned within 14 days of the original order being placed." in s["reply"]


def test_every_end_state_gets_a_reply(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)
    client = TestClient(app)
    ends = {}
    ends["REFUNDED"] = submit(client, CASE1, "k-a")
    ends["REJECTED"] = submit(client, CASE3, "k-b")
    ends["REJECTED_INVALID"] = submit(client, {"customer_id": "C99", "message": "x"}, "k-c")
    repair = submit(client, CASE7, "k-d")
    client.post(f"/refund-requests/{repair}/decision", json={"action": "repair_replace", "note": "Checked the claim against the invoice."}, headers={"Staff-Id": "S1"})
    ends["CLOSED_REPAIR_REPLACE"] = repair
    expired = submit(client, {**CASE7, "message": CASE7["message"] + " again"}, "k-e")
    monkeypatch.setattr(config, "CLOCK_OFFSET_HOURS", 49)
    from app import worker
    worker.expire_reviews()
    ends["EXPIRED"] = expired
    monkeypatch.setattr(config, "CREDIT_DOWN_TIMES", -1)
    # C2, not C1 again: a second C1 claim on the same closers now goes to staff (row 14, trust ticket 02)
    ends["FAILED"] = submit(client, {"customer_id": "C2", "message": "The four CY110 cylinders we ordered last week, "
                                     "we don't need them anymore, the job got cancelled."}, "k-f")

    for state, run_id in ends.items():
        s = status(client, run_id)
        assert s["state"] == state
        assert s["reply"], f"no reply for {state}"


def test_a_number_written_by_the_model_is_refused_and_code_falls_back_to_its_template(monkeypatch):
    sent = []
    real = ai.complete

    def model(run_id, task, messages, **kw):     # the reply model keeps inventing an amount
        if task != "reply":
            return real(run_id, task, messages, **kw)
        sent.append(task)
        return type("R", (), {"choices": [type("C", (), {"message": type("M", (), {
            "content": "Good news {customer}, we credited $5000 for {product}. SGR {sgr_number}, {credit}."})})]})
    monkeypatch.setattr(replies.ai, "complete", model)
    client = TestClient(app)
    s = status(client, submit(client, CASE1, "k-x"))
    assert sent.count("reply") == 2                 # first try + one retry
    assert "5000" not in s["reply"]
    assert "$265.00 NZD" in s["reply"] and "SGR-000001" in s["reply"]   # the template, filled by code


def test_check_rules():
    ok = "Hi {customer}, your claim for {product} on invoice {invoice} is approved: {sgr_number}, {credit}."
    assert replies.check(ok, "REFUNDED") is None
    assert "digit" in replies.check(ok.replace("{credit}", "$265"), "REFUNDED")
    assert "{credit}" in replies.check(ok.replace("{credit}", "the amount"), "REFUNDED")
    assert "unknown" in replies.check(ok + " {discount}", "REFUNDED")
    # only what fits the end state: no rule text in a repair reply (failure F4)
    assert "not allowed" in replies.check("Hello {customer}. {rule_quote}", "CLOSED_REPAIR_REPLACE")
    assert replies.check("Hello {customer}, we will repair {product}.", "CLOSED_REPAIR_REPLACE") is None


def test_ai_down_still_gives_a_reply_from_the_template(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)
    monkeypatch.setattr(config, "AI_DOWN_TIMES", -1)
    client = TestClient(app)
    s = status(client, submit(client, CASE1, "k-18"))
    assert s["state"] == "FAILED"                   # the investigator couldn't run
    assert s["reply"]                               # but the customer still hears back
