"""Ticket 20: demo dashboard (customer portal | staff view). One seam: the HTTP API (spec Testing Decisions).

In-browser behaviour (boxes lighting up, buttons) is not automated; it is checked live on Azure in Chrome.
"""
from fastapi.testclient import TestClient

from app import db
from app.main import app


def setup_function():
    db.reset_and_seed()


def test_page_is_served_with_a_same_origin_only_csp_and_has_both_halves():
    r = TestClient(app).get("/dashboard")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp            # no inline script or style (OWASP CSP cheat sheet)
    for part in ['id="customer-picker"', 'id="claim-text"', 'id="my-claims"', 'id="staff-queue"', 'id="all-claims"',
                 'id="graph"', 'id="results"']:
        assert part in r.text
    assert "<script>" not in r.text and "<style>" not in r.text   # only same-origin files
    for f in ["/dashboard/app.js", "/dashboard/app.css"]:
        assert TestClient(app).get(f).status_code == 200


def test_page_files_are_revalidated_so_a_deploy_never_leaves_old_javascript_running():
    # B17: without Cache-Control the browser guessed the old app.js was still fresh after a deploy
    # (MDN "HTTP caching": heuristic caching; "no-cache" = check with the server before reuse).
    for f in ["/dashboard", "/dashboard/app.js", "/dashboard/app.css"]:
        r = TestClient(app).get(f)
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers.get("etag")                # revalidation is a cheap 304 when nothing changed


def _report(name):
    import json
    from pathlib import Path
    return json.loads((Path(__file__).resolve().parent.parent / "docs" / "eval" / f"{name}.json").read_text("utf-8"))


def test_data_lists_customers_and_the_committed_results():
    d = TestClient(app).get("/dashboard/data").json()

    assert {c["id"]: c["name"] for c in d["customers"]} == db.CUSTOMERS
    assert "demo_messages" not in d          # presenter notes stay off the product screen

    r = d["results"]
    assert r["eval"]["metrics"] == _report("after_F6_real")["metrics"]
    assert r["eval"]["metrics"]["success_rate"] == "19/19"
    assert r["heldout"]["metrics"]["success_rate"] == "12/12"
    assert r["judge"]["scores"] == _report("with_judge_real_after_fixes")["judge"]
    # docs/eval/COST_COMPARISON.md: 0.22981 -> 0.020239 USD, 36 AI runs each, 91% saving, bar HOLDS
    c = r["cost"]
    assert (c["baseline"]["total_usd"], c["optimized"]["total_usd"]) == (0.22981, 0.020239)
    assert (c["baseline"]["ai_runs"], c["optimized"]["ai_runs"]) == (36, 36)
    assert (c["baseline"]["avg_usd_per_run"], c["optimized"]["avg_usd_per_run"]) == (0.00638, 0.00056)
    assert c["saving_percent"] == 91
    assert c["bar_holds"] is True


CASE1 = {"customer_id": "C1", "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}
CASE8 = {"customer_id": "C8", "message": "The J-883TD panic bolt on invoice 5014 arrived with a bent touch bar."}


def submit(client, body, key):
    return client.post("/refund-requests", json=body, headers={"Idempotency-Key": key}).json()["run_id"]


def test_customer_view_of_a_credited_claim_shows_only_status_sgr_amount_and_reply():
    client = TestClient(app)
    run_id = submit(client, CASE1, "k-c1")
    full = client.get(f"/refund-requests/{run_id}").json()
    v = client.get(f"/refund-requests/{run_id}/customer").json()

    assert set(v) == {"run_id", "status", "sgr_number", "credit_nzd", "reply"}   # nothing internal is sent
    assert v["status"] == "Approved: credit issued"
    assert (v["sgr_number"], v["credit_nzd"]) == ("SGR-000001", 265.0)          # answer key case 1
    assert v["reply"] == full["reply"] and v["reply"]
    assert full["ai_summary"] not in str(v)


def test_customer_view_of_a_waiting_claim_says_the_team_is_reviewing():
    client = TestClient(app)
    run_id = submit(client, CASE8, "k-c8")
    v = client.get(f"/refund-requests/{run_id}/customer").json()
    assert v["status"] == "Our team is reviewing your claim"
    assert (v["sgr_number"], v["credit_nzd"]) == (None, None)
    assert client.get("/refund-requests/00000000-0000-0000-0000-000000000000/customer").status_code == 404


CASE7 = {"customer_id": "C7", "message": "The ES2000 strike from invoice 5013 has stopped releasing, the door stays locked."}


def test_staff_queue_lists_only_waiting_claims_newest_first_and_drops_a_decided_one():
    client = TestClient(app)
    submit(client, CASE1, "k-q1")                  # credited automatically: not waiting
    first = submit(client, CASE7, "k-q7")          # row 7, waits
    second = submit(client, CASE8, "k-q8")         # row 12, waits

    q = client.get("/staff/queue", headers={"Staff-Id": "S1"}).json()
    assert [c["run_id"] for c in q] == [second, first]
    top = q[0]
    assert (top["customer_id"], top["customer_name"], top["message"]) == ("C8", "Auckland Fire Doors", CASE8["message"])
    assert (top["row"], top["source"]) == (12, "R4")          # answer key case 8 / nz_rules row 12
    assert top["ai_summary"]
    assert top["waiting_since"]

    client.post(f"/refund-requests/{second}/decision", json={"action": "reject", "note": "Checked the claim against the invoice."}, headers={"Staff-Id": "S1"})
    assert [c["run_id"] for c in client.get("/staff/queue", headers={"Staff-Id": "S1"}).json()] == [first]


SIGNED_IN = {"X-MS-CLIENT-PRINCIPAL-NAME": "alice@contoso.onmicrosoft.com"}   # set only by Container Apps auth


def test_azure_mode_staff_identity_comes_only_from_the_platform_sign_in(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "AUTH_MODE", "azure")
    client = TestClient(app)
    run_id = submit(client, CASE8, "k-az")
    decide = lambda headers, action="reject": client.post(f"/refund-requests/{run_id}/decision",
                                                         json={"action": action, "note": "Checked the claim against the invoice."}, headers=headers)

    assert decide({}).status_code == 401                                   # nobody signed in
    assert decide({"Staff-Id": "S1"}).status_code == 401                   # a typed staff id is not enough
    assert client.get("/staff/queue", headers={"Staff-Id": "S1"}).status_code == 401
    assert client.get(f"/refund-requests/{run_id}").status_code == 401     # full status is staff-only

    assert decide({**SIGNED_IN, "Staff-Id": "mallory"}).status_code == 202
    history = client.get(f"/refund-requests/{run_id}", headers=SIGNED_IN).json()["history"]
    assert any(h["reason"].startswith("staff alice@contoso.onmicrosoft.com: reject. Note: ") for h in history)
    assert decide(SIGNED_IN, "credit").status_code == 409                  # second decision refused
    assert client.get("/staff/queue", headers=SIGNED_IN).json() == []


def test_local_mode_keeps_the_typed_staff_id():
    client = TestClient(app)
    run_id = submit(client, CASE8, "k-local")
    r = client.post(f"/refund-requests/{run_id}/decision", json={"action": "reject", "note": "Checked the claim against the invoice."}, headers={"Staff-Id": "S1"})
    assert r.status_code == 202
    assert client.post(f"/refund-requests/{run_id}/decision", json={"action": "reject", "note": "Checked the claim against the invoice."}).status_code == 422


def test_my_claims_lists_only_that_customers_claims_in_customer_safe_form_newest_first():
    client = TestClient(app)
    old = submit(client, CASE1, "k-m1")
    other = submit(client, CASE8, "k-m8")
    new = submit(client, {"customer_id": "C1", "message": "Invoice 5001: the second DC200 is cracked too."}, "k-m1b")
    mine = client.get("/customers/C1/claims").json()
    assert [c["run_id"] for c in mine] == [new, old]                 # C8's claim is not in C1's list
    assert set(mine[1]) == {"run_id", "message", "sent", "status", "sgr_number", "credit_nzd", "reply"}
    assert mine[1]["status"] == "Approved: credit issued"


def test_staff_all_claims_lists_every_customer_newest_first_with_state(monkeypatch):
    client = TestClient(app)
    a = submit(client, CASE1, "k-a1")
    b = submit(client, CASE8, "k-a8")
    allc = client.get("/staff/claims").json()
    assert [(c["run_id"], c["customer_id"], c["state"]) for c in allc] == [(b, "C8", "AWAITING_REVIEW"), (a, "C1", "REFUNDED")]
    assert allc[1]["row"] == 13
    from app import config
    monkeypatch.setattr(config, "AUTH_MODE", "azure")
    assert client.get("/staff/claims").status_code == 401


def test_demo_fill_puts_the_12_answer_key_customers_claims_through_the_workflow():
    from app import demo_fill
    demo_fill.fill()
    client = TestClient(app)
    allc = client.get("/staff/claims").json()
    assert sorted(c["customer_id"] for c in allc) == sorted(f"C{n}" for n in range(1, 13))
    # answer key: cases 7-11 wait for staff, the rest finish on their own
    assert sorted(c["customer_id"] for c in client.get("/staff/queue").json()) == ["C10", "C11", "C7", "C8", "C9"]


def test_me_says_who_is_signed_in_on_azure_and_local_mode_locally(monkeypatch):
    from app import config
    client = TestClient(app)
    assert client.get("/me").json() == {"mode": "local", "name": None}
    monkeypatch.setattr(config, "AUTH_MODE", "azure")
    assert client.get("/me", headers=SIGNED_IN).json() == {"mode": "azure", "name": "alice@contoso.onmicrosoft.com"}


CASE10 = {"customer_id": "C10", "message": "One of the DC300 closers you sent us is leaking oil."}


def test_staff_can_only_credit_an_amount_the_code_verified():
    client = TestClient(app)
    verified = submit(client, CASE8, "k-v8")      # invoice 5014 checked: NZD 1,478 (answer key case 8)
    unsure = submit(client, CASE10, "k-v10")      # AI can't choose between invoices 5009 and 5010: row 1
    q = {c["run_id"]: c for c in client.get("/staff/queue").json()}
    assert q[verified]["credit_nzd"] == 1478.0
    assert q[unsure]["credit_nzd"] is None

    staff = {"Staff-Id": "S1"}
    r = client.post(f"/refund-requests/{unsure}/decision", json={"action": "credit", "note": "Checked the claim against the invoice."}, headers=staff)
    assert r.status_code == 409                   # no SGR for an unverified or $0 amount
    assert db.payments_for(unsure) == []
    assert client.post(f"/refund-requests/{unsure}/decision", json={"action": "reject", "note": "Checked the claim against the invoice."}, headers=staff).status_code == 202
