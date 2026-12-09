"""Trust ticket 01: the same goods are never paid twice (PDF S1.8; failure log B13). AI stubbed.

Seam: the HTTP API. Expected values come from the answer key, docs/S1_TEST_CASES.md:
case 2 (C2, invoice 5007 line 3 x 4 of 4, credited $273.00 automatically) and
case 8 (C8, invoice 5014 line 9 x 1 of 1, $1,478 -> staff, row 12).
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app

CASE2 = {"customer_id": "C2",
         "message": "The four CY110 cylinders we ordered last week, we don't need them anymore, the job got cancelled."}
CASE8 = {"customer_id": "C8", "message": "The J-883TD panic bolt on invoice 5014 arrived with a bent touch bar."}


def setup_function():
    db.reset_and_seed()


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def status(client, run_id):
    return client.get(f"/refund-requests/{run_id}").json()


def all_payments(*run_ids):
    return [a for r in run_ids for a in db.payments_for(r)]


def test_same_fully_credited_claim_sent_twice_second_is_rejected_row_3_and_paid_once():
    client = TestClient(app)
    first = submit(client, CASE2, "k-dup-1")
    assert status(client, first)["state"] == "REFUNDED"

    second = submit(client, CASE2, "k-dup-2")      # a new claim (new key) for the same four cylinders
    s = status(client, second)
    assert s["state"] == "REJECTED"
    assert s["outcome"]["row"] == 3
    assert s["outcome"]["sgr_number"] is None
    assert "already credited" in s["reply"]
    assert all_payments(first, second) == [273.0]


def decide_as(client, run_id, action, staff="S1"):
    return client.post(f"/refund-requests/{run_id}/decision", json={"action": action, "note": "Checked the claim against the invoice."}, headers={"Staff-Id": staff})


def test_staff_credit_on_goods_credited_in_the_meantime_is_rejected_row_3_with_no_second_payment():
    client = TestClient(app)
    a = submit(client, CASE8, "k-c8-a")            # both wait for staff: nothing credited yet
    b = submit(client, CASE8, "k-c8-b")
    assert status(client, a)["state"] == status(client, b)["state"] == "AWAITING_REVIEW"

    assert decide_as(client, a, "credit").status_code == 202
    assert status(client, a)["state"] == "REFUNDED"
    assert decide_as(client, b, "credit").status_code == 202   # staff slip: credit the same panic bolt again

    s = status(client, b)
    assert s["state"] == "REJECTED"
    assert s["outcome"]["row"] == 3
    assert s["outcome"]["sgr_number"] is None
    assert any(h["step"] == "credit" and "already credited in full at credit time" in h["reason"]
               for h in s["history"])
    assert "already credited" in s["reply"]
    assert all_payments(a, b) == [1478.0]


def test_two_simultaneous_claims_for_the_same_goods_pay_exactly_once(monkeypatch):
    """Both claims pass the decide step before either is paid (held at a barrier), and the credit
    service takes 1 s to answer, so both credit steps overlap: only the re-check inside the credit
    step, locked per invoice, can stop the second payment."""
    import threading
    import time

    from app import credit_service

    barrier, checked, book = threading.Barrier(2, timeout=30), db.verified_facts, credit_service.fake_credit

    def facts_then_wait(*args, **kwargs):
        found = checked(*args, **kwargs)
        barrier.wait()
        return found

    def slow_credit(*args, **kwargs):
        time.sleep(1)
        return book(*args, **kwargs)

    monkeypatch.setattr(db, "verified_facts", facts_then_wait)
    monkeypatch.setattr(credit_service, "fake_credit", slow_credit)
    ids = {}

    def send(key):
        ids[key] = submit(TestClient(app), CASE2, key)

    threads = [threading.Thread(target=send, args=(k,)) for k in ("k-race-1", "k-race-2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)

    client = TestClient(app)
    states = sorted((status(client, r)["state"], status(client, r)["outcome"]["row"]) for r in ids.values())
    assert states == [("REFUNDED", 13), ("REJECTED", 3)]
    assert all_payments(*ids.values()) == [273.0]


CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}


def test_claim_for_the_2nd_of_2_units_after_the_1st_was_credited_goes_to_staff_row_14_with_the_earlier_sgr():
    client = TestClient(app)
    first = submit(client, CASE1, "k-c1-1")       # answer-key case 1: 1 of 2 closers, $265, automatic
    assert status(client, first)["state"] == "REFUNDED"

    second = submit(client, CASE1, "k-c1-2")      # the other closer: a duplicate, or a genuine 2nd fault?
    s = status(client, second)
    assert s["state"] == "AWAITING_REVIEW"
    assert s["outcome"]["row"] == 14
    assert all_payments(first, second) == [265.0]  # nothing paid automatically

    card = next(q for q in client.get("/staff/queue").json() if q["run_id"] == second)
    assert card["row"] == 14
    assert [(e["sgr_number"], e["credit_nzd"], e["state"]) for e in card["earlier_claims"]] == \
        [("SGR-000001", 265.0, "REFUNDED")]
    assert card["earlier_claims"][0]["date"][:10] == status(client, first)["history"][0]["time"][:10]


def test_rejected_claims_do_not_count_as_earlier_claims():
    client = TestClient(app)
    c3 = {"customer_id": "C3", "message": "Please take back the 002 deadlatch on invoice 5002, the client chose a different lock."}
    first = submit(client, c3, "k-c3-1")          # answer-key case 3: rejected (change of mind > 14 days)
    assert status(client, first)["state"] == "REJECTED"
    second = submit(client, c3, "k-c3-2")
    assert status(client, second)["outcome"]["row"] != 14
