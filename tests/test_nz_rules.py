"""Ticket 05: ASSA ABLOY New Zealand rule table (spec: Implementation Decisions, 13 rows).

Pure code, no AI, no DB. Source codes (R3, W4, X1 ...) are rows in docs/S1_ASSA_RETURNS_SOURCES.md.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.nz_rules import ClaimLine, Facts, Proposal, decide, warranty_months

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
LIMIT = 1000.0   # R4
FEE = 0.25       # R9 "up to 25%"


def years_ago(n, plus_days=0):
    return NOW.replace(year=NOW.year - n) - timedelta(days=plus_days)


def proposal(**kw):
    base = dict(candidate_invoice_ids=[5001], invoice_id=5001, lines=[ClaimLine(line_id=1, quantity=1)],
                claim_type="change_of_mind", failed_part=None, summary="s", evidence=["e"], confidence="high")
    base.update(kw)
    return Proposal(**base)


def facts(**kw):
    base = dict(invoice_found=True, lines_found=True, quantities_ok=True, already_credited=False,
                ordered_at=NOW - timedelta(days=5), delivered_at=NOW - timedelta(days=3),
                brand="Yale", family="smart_lock", made_to_order=False, clearance=False, gross=400.0)
    base.update(kw)
    return Facts(**base)


def run(p_kw=None, f_kw=None):
    return decide(proposal(**(p_kw or {})), facts(**(f_kw or {})), now=NOW, limit=LIMIT, restock_fee=FEE)


WARRANTY = dict(claim_type="warranty_fault", failed_part="mechanical")


@pytest.mark.parametrize("p_kw,f_kw,row,outcome,source", [
    # 1: AI not sure -> human
    (dict(claim_type="unclear"), {}, 1, "review", "AWS"),
    (dict(confidence="medium"), {}, 1, "review", "AWS"),
    (dict(candidate_invoice_ids=[5001, 5002]), {}, 1, "review", "AWS"),
    (dict(invoice_id=None), {}, 1, "review", "AWS"),
    # 2: facts don't check out -> human
    ({}, dict(invoice_found=False), 2, "review", "AWS"),
    ({}, dict(lines_found=False), 2, "review", "AWS"),
    ({}, dict(quantities_ok=False), 2, "review", "AWS"),
    (dict(claim_type="damaged_or_incorrect"), dict(delivered_at=None), 2, "review", "AWS"),
    # 3: already credited -> reject
    ({}, dict(already_credited=True), 3, "reject", "S1.8"),
    # 14: an earlier claim on these goods (not fully credited) -> human; checked right after row 3
    ({}, dict(earlier_claim=True), 14, "review", "config, no source"),
    ({}, dict(earlier_claim=True, already_credited=True), 3, "reject", "S1.8"),
    (dict(claim_type="missing"), dict(earlier_claim=True, delivered_at=None), 14, "review", "config, no source"),
    # 4: missing goods -> human
    (dict(claim_type="missing"), dict(delivered_at=None), 4, "review", "R3"),
    # 5: battery -> reject
    (dict(claim_type="warranty_fault", failed_part="battery"), {}, 5, "reject", "X1"),
    # 6: outside warranty -> reject (Yale mechanical 10 y)
    (WARRANTY, dict(ordered_at=years_ago(11)), 6, "reject", "W4"),
    # 7: within warranty -> human
    (WARRANTY, dict(ordered_at=years_ago(2)), 7, "review", "O1"),
    # 8: damaged / incorrect reported after 30 days -> reject
    (dict(claim_type="damaged_or_incorrect"), dict(delivered_at=NOW - timedelta(days=45)), 8, "reject", "R3"),
    # 9: change of mind on made-to-order -> reject
    ({}, dict(made_to_order=True), 9, "reject", "R1"),
    # 10: change of mind on clearance -> reject
    ({}, dict(clearance=True), 10, "reject", "R2"),
    # 11: change of mind > 14 days after the order -> reject
    ({}, dict(ordered_at=NOW - timedelta(days=20)), 11, "reject", "R9"),
    # 12: over $1,000 -> manager
    ({}, dict(gross=1500.0), 12, "review", "R4"),
    # 13: otherwise -> approve (SGR number + credit)
    ({}, {}, 13, "approve", "R5"),
    (dict(claim_type="damaged_or_incorrect"), {}, 13, "approve", "R3"),
])
def test_each_row(p_kw, f_kw, row, outcome, source):
    d = run(p_kw, f_kw)
    assert (d.row, d.outcome) == (row, outcome)
    assert source in d.source
    # Trust ticket 04: the "why" list ends at the deciding row; every check before it said "no".
    assert d.checks[-1].row == row and d.checks[-1].answer == "yes"
    assert all(c.answer == "no" for c in d.checks[:-1])
    assert d.checks[-1].source == d.source


# --- edges ---------------------------------------------------------------

def test_damage_window_day_30_in_day_31_out():  # R3
    dmg = dict(claim_type="damaged_or_incorrect")
    assert run(dmg, dict(delivered_at=NOW - timedelta(days=30))).row == 13
    assert run(dmg, dict(delivered_at=NOW - timedelta(days=31))).row == 8


def test_change_of_mind_counts_from_the_order_day_14_in_day_15_out():  # R9
    assert run(f_kw=dict(ordered_at=NOW - timedelta(days=14), delivered_at=NOW)).row == 13
    assert run(f_kw=dict(ordered_at=NOW - timedelta(days=15), delivered_at=NOW)).row == 11


def test_approval_limit_1000_00_in_1000_01_out():  # R4
    assert run(f_kw=dict(gross=1000.00)).row == 13
    assert run(f_kw=dict(gross=1000.01)).row == 12
    assert run(dict(claim_type="damaged_or_incorrect"), dict(gross=1200.0)).row == 12


@pytest.mark.parametrize("brand,family,part,years", [
    ("Yale", "smart_lock", "electronic", 3),          # W4
    ("Yale", "smart_lock", "key", 1),                 # W4: keys 12 months
    ("Lockwood", "deadlatch", "mechanical", 25),      # W6
    ("Trimec", "electric_strike", "electronic", 5),   # W5
    ("ABLOY", "padlock", "key", 2),                   # W9
    ("ASSA ABLOY", "door_closer", "mechanical", 10),  # W1
    ("ASSA ABLOY", "cylinder", "mechanical", 3),      # W3
])
def test_warranty_last_day_in_next_day_out(brand, family, part, years):
    p = dict(claim_type="warranty_fault", failed_part=part)
    on_last_day = run(p, dict(brand=brand, family=family, ordered_at=years_ago(years)))
    day_after = run(p, dict(brand=brand, family=family, ordered_at=years_ago(years, plus_days=1)))
    assert (on_last_day.row, day_after.row) == (7, 6)


def test_battery_rejected_while_electronic_fault_on_same_lock_is_covered():  # X1 vs W4
    bought = dict(ordered_at=years_ago(1))
    assert run(dict(claim_type="warranty_fault", failed_part="battery"), bought).row == 5
    assert run(dict(claim_type="warranty_fault", failed_part="electronic"), bought).row == 7


# --- warranty table ------------------------------------------------------

def test_warranty_table_months():
    assert warranty_months("Yale", "smart_lock", "mechanical") == 120
    assert warranty_months("Yale", "smart_lock", "electronic") == 36
    assert warranty_months("Lockwood", "deadlatch", "key") == 12
    assert warranty_months("Lockwood", "electric_mortice", "electronic") == 60   # W7
    assert warranty_months("ASSA ABLOY", "door_closer", "electronic") == 60      # W2
    assert warranty_months("ASSA ABLOY", "cylinder", "key") == 36                # W3
    assert warranty_months("ABLOY", "padlock", "electronic") == 24               # W9


def test_unknown_part_uses_the_shortest_period_for_the_product():
    assert warranty_months("Yale", "smart_lock", "unknown") == 12
    assert warranty_months("Lockwood", "deadlatch", None) == 12


def test_finish_claim_uses_the_product_period_and_goes_to_a_human():
    # finish exclusions need inspection, so they stay a human call inside row 7 (spec Out of Scope)
    assert warranty_months("Yale", "smart_lock", "finish") == 120
    assert run(dict(claim_type="warranty_fault", failed_part="finish"), dict(ordered_at=years_ago(2))).row == 7


# --- amounts (code only) ---------------------------------------------------

def test_change_of_mind_credit_is_price_minus_25_percent_restocking_fee():  # R9
    assert run(f_kw=dict(gross=400.0)).amount == 300.0


def test_supplier_fault_credit_has_no_fee():
    assert run(dict(claim_type="damaged_or_incorrect"), dict(gross=400.0)).amount == 400.0


def test_rejections_carry_no_credit():
    assert run(f_kw=dict(made_to_order=True)).amount is None


# --- ordering ----------------------------------------------------------------

def test_first_match_wins_low_confidence_beats_a_rejection():
    assert run(dict(confidence="low"), dict(ordered_at=NOW - timedelta(days=20))).row == 1


def test_clearance_fault_is_still_a_warranty_claim():  # R2: statutory rights unaffected
    d = run(dict(claim_type="warranty_fault", failed_part="mechanical"),
            dict(clearance=True, ordered_at=years_ago(1)))
    assert d.row == 7


# --- trust ticket 04: the "why" checklist (Algorithm Charter for Aotearoa NZ: transparency) ----------

def test_checks_follow_the_table_order_and_show_values_found_by_code():
    d = run({}, dict(ordered_at=NOW - timedelta(days=22)))   # change of mind, 22 days after the order
    assert [c.row for c in d.checks] == [1, 2, 3, 14, 4, 5, 6, 7, 8, 9, 10, 11]
    last = d.checks[-1]
    assert "2026-11-17" in last.value and "22 days ago" in last.value
    assert d.checks[0].source == "AWS"


def test_warranty_check_shows_the_period_and_its_end():
    d = run(WARRANTY, dict(ordered_at=years_ago(11)))
    last = d.checks[-1]
    assert last.row == 6 and "120 months" in last.value and "Yale" in last.value
