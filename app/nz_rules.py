"""ASSA ABLOY New Zealand rule table (spec: Implementation Decisions). Code decides; the AI only proposes (PDF S1.Q1, C7).

First matching row wins; the row and its source codes are stored with the run (decision-table pattern).
Source codes (R3, W4, X1, O1 ...) are rows in docs/S1_ASSA_RETURNS_SOURCES.md.
"""
import calendar
from datetime import datetime, timedelta
from typing import Literal, Optional

from pydantic import BaseModel, Field

ClaimType = Literal["damaged_or_incorrect", "missing", "change_of_mind", "warranty_fault", "unclear"]
Part = Literal["mechanical", "electronic", "key", "battery", "finish", "unknown"]
Outcome = Literal["approve", "reject", "review"]

DAMAGE_DAYS = 30          # R3 "within 30 days of receiving your order"
CHANGE_OF_MIND_DAYS = 14  # R9 "within 14 days of the original order being placed"

# Warranty months by brand, with product-family overrides (NZ brand warranties).
# Parts: mechanical / electronic / key. Battery is excluded (X1); finish uses the mechanical period.
WARRANTY = {
    ("ASSA ABLOY", None): ({"mechanical": 120, "electronic": 60, "key": 36}, "W1-W3"),
    ("ASSA ABLOY", "cylinder"): ({"mechanical": 36, "electronic": 36, "key": 36}, "W3"),
    ("Yale", None): ({"mechanical": 120, "electronic": 36, "key": 12}, "W4"),
    ("Trimec", None): ({"mechanical": 60, "electronic": 60, "key": 12}, "W5"),
    ("Lockwood", None): ({"mechanical": 300, "electronic": 36, "key": 12}, "W6-W7"),
    ("Lockwood", "electric_mortice"): ({"mechanical": 300, "electronic": 60, "key": 12}, "W7"),
    ("ABLOY", None): ({"mechanical": 120, "electronic": 24, "key": 24}, "W9"),
}


def _warranty_row(brand, family):
    return WARRANTY.get((brand, family)) or WARRANTY[(brand, None)]


def warranty_months(brand: str, family: str, part: Optional[str]) -> int:
    periods, _ = _warranty_row(brand, family)
    if part == "finish":
        return periods["mechanical"]
    if part in periods:
        return periods[part]
    return min(periods.values())  # unknown part: the shortest period that applies (spec)


def _add_months(d: datetime, months: int) -> datetime:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


class ClaimLine(BaseModel):
    line_id: int
    quantity: int = Field(ge=1)


class Proposal(BaseModel):
    """What the AI returns from INVESTIGATE (structured output, PDF C6)."""
    candidate_invoice_ids: list[int]
    invoice_id: Optional[int]
    lines: list[ClaimLine]
    claim_type: ClaimType
    failed_part: Optional[Part] = None
    summary: str = Field(max_length=500)
    evidence: list[str]
    confidence: Literal["low", "medium", "high"]


class Facts(BaseModel):
    """What code found in the DB when re-checking the proposal. Never from the AI."""
    invoice_found: bool
    lines_found: bool
    quantities_ok: bool          # each quantity claimed <= quantity invoiced
    already_credited: bool       # credited before + claimed > invoiced, on some line (row 3, B13)
    earlier_claim: bool = False  # another live claim on these lines: waiting, crediting, credited, repair/replace (row 14)
    ordered_at: Optional[datetime]  # date of purchase (warranty) and of the order (R9); None if no invoice
    delivered_at: Optional[datetime]
    brand: str = ""              # empty when the invoice or line wasn't found (row 2 stops first)
    family: str = ""
    made_to_order: bool          # MTO / PTO / special order (R1, R12)
    clearance: bool              # R2
    gross: float                 # unit price x quantity claimed, computed by code


class Decision(BaseModel):
    row: int
    outcome: Outcome
    basis: str
    source: str
    amount: Optional[float]      # credit computed by code; None on a rejection


def decide(p: Proposal, f: Facts, *, now: datetime, limit: float, restock_fee: float) -> Decision:
    fee = restock_fee if p.claim_type == "change_of_mind" else 0.0
    credit = round(f.gross * (1 - fee), 2)

    def out(row, outcome, basis, source):
        return Decision(row=row, outcome=outcome, basis=basis, source=source,
                        amount=None if outcome == "reject" else credit)

    if (p.claim_type == "unclear" or p.confidence != "high"
            or len(p.candidate_invoice_ids) > 1 or p.invoice_id is None):
        return out(1, "review", "AI not sure: escalate to a human", "AWS")
    if (not (f.invoice_found and f.lines_found and f.quantities_ok)
            or (p.claim_type == "damaged_or_incorrect" and f.delivered_at is None)):
        return out(2, "review", "facts don't check out", "AWS")
    if f.already_credited:
        return out(3, "reject", "already credited in full", "PDF S1.8")
    if f.earlier_claim:   # row ids are not the checking order: 14 is checked right after 3
        return out(14, "review", "earlier claim on these goods: staff check", "config, no source")
    if p.claim_type == "missing":
        return out(4, "review", "missing goods: investigate", "AWS; R3")
    if p.claim_type == "warranty_fault":
        if p.failed_part == "battery":
            return out(5, "reject", "Batteries are not covered by the Warranty.", "X1")
        months = warranty_months(f.brand, f.family, p.failed_part)
        source = _warranty_row(f.brand, f.family)[1]
        if now > _add_months(f.ordered_at, months):
            return out(6, "reject", f"outside the {months}-month {f.brand} warranty", source)
        return out(7, "review", "in warranty: replace, repair or refund at ASSA ABLOY's option", f"{source}; O1; O3")
    if p.claim_type == "damaged_or_incorrect" and now - f.delivered_at > timedelta(days=DAMAGE_DAYS):
        return out(8, "reject", "reported more than 30 days after delivery", "R3")
    if p.claim_type == "change_of_mind":
        if f.made_to_order:
            return out(9, "reject", "made-to-order / special-order items are non-returnable", "R1; R12")
        if f.clearance:
            return out(10, "reject", "clearance items: no change-of-mind returns", "R2")
        if now - f.ordered_at > timedelta(days=CHANGE_OF_MIND_DAYS):
            return out(11, "reject", "more than 14 days since the order", "R9")
    if f.gross > limit:
        return out(12, "review", "claims over $1,000 need management approval", "R4")
    source = "R5; R9" if p.claim_type == "change_of_mind" else "R3; R5"
    return out(13, "approve", "approved: issue an SGR number and raise the credit", source)
