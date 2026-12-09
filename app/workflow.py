"""The workflow graph (LangGraph): validate -> investigate -> decide -> review -> credit.

Saved progress (ticket 03): after every step LangGraph saves a checkpoint in Postgres under
thread_id = run id, so a restarted app carries on from the last finished step
(LangGraph docs: persistence / checkpointers; PDF S1.4, S1.Q3).

The AI is a stub and the credit service is fake until ticket 09 (real AI) and 07 (retries).
Rules: ASSA ABLOY New Zealand (app/nz_rules.py, ticket 05); data: ticket 06.
"""
from typing import Optional, TypedDict

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from datetime import timedelta

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row

from app import ai, config, credit_service, db, replies, investigator as real_ai
from app.nz_rules import ClaimLine, Decision, Facts, Proposal, decide


class RunState(TypedDict, total=False):
    run_id: str
    customer_id: str
    message: str
    proposal: Optional[dict]
    decision: Optional[dict]
    amount: float
    invalid: bool
    failed: bool
    review_action: Optional[str]


# Stub AI: the fixed proposal for each customer, copied from the answer key's
# "AI should find" column (docs/S1_TEST_CASES.md, cases 1-12).
# (candidate invoices, chosen invoice, [(line, quantity)], claim type, failed part)
STUB_ANSWERS = {
    "C1": ([5001], 5001, [(1, 1)], "damaged_or_incorrect", None),
    "C2": ([5007], 5007, [(3, 4)], "change_of_mind", None),
    "C3": ([5002], 5002, [(4, 1)], "change_of_mind", None),
    "C4": ([5004], 5004, [(5, 6)], "change_of_mind", None),
    "C5": ([5005], 5005, [(6, 1)], "warranty_fault", "electronic"),
    "C6": ([5003], 5003, [(7, 1)], "damaged_or_incorrect", None),
    "C7": ([5013], 5013, [(8, 1)], "warranty_fault", "electronic"),
    "C8": ([5014], 5014, [(9, 1)], "damaged_or_incorrect", None),
    "C9": ([5008], 5008, [(10, 2)], "missing", None),
    "C10": ([5009, 5010], None, [], "damaged_or_incorrect", None),
    "C11": ([], None, [], "damaged_or_incorrect", None),
    "C12": ([5015], 5015, [(14, 1)], "damaged_or_incorrect", None),
}


def stub_investigator(run_id: str, customer_id: str, message: str) -> Proposal:
    """Goes through the AI gateway like the real one (logged, costed, retried); LiteLLM returns the
    answer-key proposal as a mock response instead of calling OpenRouter."""
    candidates, invoice_id, lines, claim_type, part = STUB_ANSWERS[customer_id]
    answer = Proposal(candidate_invoice_ids=candidates, invoice_id=invoice_id,
                      lines=[ClaimLine(line_id=l, quantity=q) for l, q in lines], claim_type=claim_type,
                      failed_part=part, summary=f"stub proposal for {customer_id}", evidence=[message[:100]],
                      confidence="high")
    r = ai.complete(run_id, "investigate", [{"role": "user", "content": message}],
                    mock_response=answer.model_dump_json())
    return Proposal.model_validate_json(r.choices[0].message.content)


def investigator(run_id: str, customer_id: str, message: str) -> Proposal:
    """AI_MODE=real -> the real AI (ticket 09); otherwise the stand-in (tests, demos without a key)."""
    if config.AI_MODE == "real":
        return real_ai.investigate(run_id, customer_id, message)
    return stub_investigator(run_id, customer_id, message)


def validate(s: RunState):
    if not db.customer_exists(s["customer_id"]):  # S1.1: invalid request -> stop before the AI
        db.record_step(s["run_id"], "validate", "unknown customer", state="REJECTED_INVALID")
        return {"invalid": True}
    db.record_step(s["run_id"], "validate", "request accepted", state="INVESTIGATING")
    return {}


def after_validate(s: RunState):
    return "reply" if s.get("invalid") else "investigate"


def investigate(s: RunState):
    try:
        p = investigator(s["run_id"], s["customer_id"], s["message"])
    except ai.AIUnavailable as e:   # AI outage: stop here, nothing is credited (case 18)
        db.record_step(s["run_id"], "investigate", f"AI service unavailable, {e}")
        db.finish_run(s["run_id"], "FAILED", None)
        return {"failed": True}
    db.save_summary(s["run_id"], p.summary)
    lines = ", ".join(f"line {l.line_id} x{l.quantity}" for l in p.lines) or "no lines"
    db.record_step(s["run_id"], "investigate", f"AI proposal: invoice {p.invoice_id}, {lines}, {p.claim_type}",
                   state="VERIFYING")
    return {"proposal": p.model_dump()}


def decide_step(s: RunState):
    p = Proposal(**s["proposal"])
    lines = [l.model_dump() for l in p.lines]
    found = db.verified_facts(s["customer_id"], p.invoice_id, lines, run_id=s["run_id"])
    if found["invoice_found"]:   # only a checked invoice may appear in the reply
        db.set_claim(s["run_id"], p.invoice_id, found["product"] or None, p.claim_type)
    if found["lines_found"] and found["quantities_ok"]:   # the goods this claim covers (B13)
        db.save_claim_lines(s["run_id"], p.invoice_id, lines)
    f = Facts(**found)
    d = decide(p, f, now=config.now(), limit=config.CREDIT_LIMIT, restock_fee=config.RESTOCK_FEE)
    db.save_checks(s["run_id"], [c.model_dump() for c in d.checks])
    db.record_step(s["run_id"], "decide", d.basis, row=d.row, source=d.source)
    if d.outcome == "reject":
        db.finish_run(s["run_id"], "REJECTED", d.row, source=d.source)
    elif d.outcome == "review":
        # Staff may credit only an amount the code verified from the invoice (ticket 20; B11): else none.
        verified = f.invoice_found and f.lines_found and f.quantities_ok and (d.amount or 0) > 0
        db.start_review(s["run_id"], d.row, config.now() + timedelta(hours=config.REVIEW_HOURS), d.source,
                        amount=d.amount if verified else None)
    return {"decision": d.model_dump(), "amount": d.amount}


def review(s: RunState):
    # interrupt() must come first: on resume LangGraph re-runs this step from the top
    # (LangGraph docs: human-in-the-loop / interrupts). The pause is saved in the checkpoint.
    answer = interrupt({"row": s["decision"]["row"]})
    action, staff = answer["action"], answer["staff"]
    note = answer.get("note") or ""
    db.record_step(s["run_id"], "review", f"staff {staff}: {action}. Note: {note}", row=s["decision"]["row"],
                   source=s["decision"]["source"])
    if action == "reject":
        db.finish_run(s["run_id"], "REJECTED", s["decision"]["row"])
    elif action == "repair_replace":
        db.finish_run(s["run_id"], "CLOSED_REPAIR_REPLACE", s["decision"]["row"])
    return {"review_action": action}


def credit(s: RunState):
    run_id = s["run_id"]
    with db.credit_guard(run_id) as already_credited:   # locked per invoice until the credit is booked (B13)
        if already_credited:
            db.record_step(run_id, "credit", "already credited in full at credit time", row=3, source="PDF S1.8")
            db.finish_run(run_id, "REJECTED", 3, source="PDF S1.8")
            return {}
        return _credit(s, Decision(**s["decision"]), run_id)


def _credit(s: RunState, d: Decision, run_id: str):
    db.record_step(run_id, "credit", f"calling the credit service for NZD {s['amount']:.2f}",
                   row=d.row, state="REFUNDING", source=d.source)

    def on_retry(attempt, error, wait):
        db.record_step(run_id, "credit", f"attempt {attempt} failed: {error}; retrying in {wait:.1f}s",
                       row=d.row, source=d.source)

    try:
        amount = credit_service.credit_with_retries(run_id, s["amount"], on_retry)
    except credit_service.CreditServiceDown as e:
        db.record_step(run_id, "credit", f"gave up after {config.CREDIT_ATTEMPTS} attempts: {e}",
                       row=d.row, source=d.source)
        db.finish_run(run_id, "FAILED", d.row, source=d.source)
        return {}
    if config.CRASH_AFTER_CREDIT_CALL:
        raise SimulatedCrash("crash after the credit call")
    sgr = db.issue_sgr(run_id)   # R5: an SGR number once the credit is raised; none if it failed
    db.record_step(run_id, "credit", f"{sgr} issued; credited NZD {amount:.2f}", row=d.row, source=d.source)
    db.finish_run(run_id, "REFUNDED", d.row, amount, d.source)
    return {}


def after_decide(s: RunState):
    return {"approve": "credit", "review": "review"}.get(s["decision"]["outcome"], "reply")


def after_review(s: RunState):
    return "credit" if s["review_action"] == "credit" else "reply"


def reply(s: RunState):
    replies.write(s["run_id"])   # the end state is final before this runs (spec: workflow nodes)
    return {}


class SimulatedCrash(Exception):
    """Raised by the test-only crash switch; stands in for the process being killed."""


def step(name, fn):
    def wrapped(s: RunState):
        if config.CRASH_BEFORE_STEP == name:
            raise SimulatedCrash(f"crash before {name}")
        return fn(s)
    return wrapped


def build_graph(checkpointer):
    g = StateGraph(RunState)
    g.add_node("validate", step("validate", validate))
    g.add_node("investigate", step("investigate", investigate))
    g.add_node("decide", step("decide", decide_step))
    g.add_node("review", step("review", review))
    g.add_node("credit", step("credit", credit))
    g.add_node("reply", step("reply", reply))
    g.add_edge(START, "validate")
    g.add_conditional_edges("validate", after_validate, ["investigate", "reply"])
    g.add_conditional_edges("investigate", lambda s: "reply" if s.get("failed") else "decide", ["decide", "reply"])
    g.add_conditional_edges("decide", after_decide, ["credit", "review", "reply"])
    g.add_conditional_edges("review", after_review, ["credit", "reply"])
    g.add_edge("credit", "reply")
    g.add_edge("reply", END)
    return g.compile(checkpointer=checkpointer)


# settings required by PostgresSaver (LangGraph docs: autocommit, dict rows, no prepared statements)
_conn = psycopg.connect(config.DATABASE_URL, autocommit=True, prepare_threshold=0, row_factory=dict_row)
checkpointer = PostgresSaver(_conn)
if config.DB_SETUP:          # creates LangGraph's tables; off for the app's least-privilege user in Azure
    checkpointer.setup()
graph = build_graph(checkpointer)


def _cfg(run_id):
    return {"configurable": {"thread_id": run_id}}


def run(run_id: str, customer_id: str, message: str):
    # durability="sync": each checkpoint is written before the next step starts
    graph.invoke({"run_id": run_id, "customer_id": customer_id, "message": message},
                 _cfg(run_id), durability="sync")


def resume(run_id: str):
    """Carry on from the last saved step. No checkpoint yet -> start from the stored request."""
    snap = graph.get_state(_cfg(run_id))
    r, _ = db.get_run(run_id)
    if snap.interrupts:          # paused for staff: continue only once staff have decided
        if r["review_action"]:
            graph.invoke(Command(resume={"action": r["review_action"], "staff": r["reviewed_by"], "note": r["review_note"]}),
                         _cfg(run_id), durability="sync")
    elif snap.next:
        graph.invoke(None, _cfg(run_id), durability="sync")
    else:
        run(run_id, r["customer_id"], r["message"])
