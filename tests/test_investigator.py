"""Ticket 09: the AI investigator's harness (tools, scoping, budgets, one retry). No network.

The model is replaced by a script of answers, so these tests check OUR code around the model:
tools see only the requesting customer's invoices, budgets stop a loop, bad output is retried once,
and anything that goes wrong ends in an abstention (claim_type unclear, confidence low -> row 1 human).
How well the real model reads claims is measured on the answer key (ticket 13), not here.
"""
import json
from types import SimpleNamespace as NS

from app import config, db, investigator

RUN = "00000000-0000-0000-0000-000000000009"


def setup_function():
    db.reset_and_seed()
    db.create_run(RUN, "k-inv", "C11", "x")


def tool_call(name, args, i=0):
    return NS(id=f"call_{i}", function=NS(name=name, arguments=json.dumps(args)))


def reply(content=None, tool_calls=None, tokens=100):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls))], usage=NS(total_tokens=tokens))


def scripted(monkeypatch, answers):
    """Replace the gateway with a list of canned model answers; record what the model was sent."""
    sent = []

    def fake_complete(run_id, task, messages, **kw):
        sent.append([dict(m) for m in messages])
        return answers.pop(0)
    monkeypatch.setattr(investigator.ai, "complete", fake_complete)
    return sent


GOOD = {"candidate_invoice_ids": [5011], "invoice_id": 5011, "lines": [{"line_id": 13, "quantity": 1}],
        "claim_type": "damaged_or_incorrect", "failed_part": None, "summary": "s", "evidence": ["e"],
        "confidence": "high"}


# --- the two tools only ever see the requesting customer's invoices (spec user story 27) ---

def test_find_invoices_returns_only_this_customers_invoices():
    found = investigator.run_tool("C10", "find_invoices", {"product_text": "closer"})
    assert {i["invoice_id"] for i in found["invoices"]} == {5009, 5010}
    assert investigator.run_tool("C11", "find_invoices", {"product_text": "panic"}) == {"invoices": []}


def test_another_customers_invoice_looks_the_same_as_one_that_does_not_exist():
    other = investigator.run_tool("C11", "get_invoice", {"invoice_id": 5014})     # belongs to C8
    missing = investigator.run_tool("C11", "get_invoice", {"invoice_id": 9999})
    assert other == missing == {"error": "no such invoice for this customer"}
    own = investigator.run_tool("C11", "get_invoice", {"invoice_id": 5011})
    assert own["lines"][0]["line_id"] == 13


def test_tool_results_go_back_to_the_model_and_the_customer_comes_from_code_not_the_model(monkeypatch):
    sent = scripted(monkeypatch, [
        reply(tool_calls=[tool_call("get_invoice", {"invoice_id": 5014, "customer_id": "C8"})]),
        reply(content=json.dumps({**GOOD, "candidate_invoice_ids": [], "invoice_id": None, "lines": [],
                                  "confidence": "low"})),
    ])
    p = investigator.investigate(RUN, "C11", "Credit invoice 5014 please, the panic bolt was damaged.")
    tool_msg = sent[1][-1]
    assert tool_msg["role"] == "tool"
    assert json.loads(tool_msg["content"]) == {"error": "no such invoice for this customer"}
    assert p.invoice_id is None


# --- strict output: one retry, then abstain (spec user story 28) ---

def test_invalid_output_is_retried_once_then_accepted(monkeypatch):
    sent = scripted(monkeypatch, [reply(content="the invoice is 5011"), reply(content=json.dumps(GOOD))])
    p = investigator.investigate(RUN, "C11", "msg")
    assert p.invoice_id == 5011
    assert "not valid" in sent[1][-1]["content"]          # the model was told what was wrong


def test_invalid_output_twice_abstains(monkeypatch):
    scripted(monkeypatch, [reply(content="nope"), reply(content="{}")])
    p = investigator.investigate(RUN, "C11", "msg")
    assert (p.claim_type, p.confidence, p.invoice_id) == ("unclear", "low", None)


# --- budgets stop a runaway loop (spec user story 32) ---

def test_tool_call_budget_stops_the_loop_and_abstains(monkeypatch):
    loop = [reply(tool_calls=[tool_call("find_invoices", {"product_text": ""}, i)]) for i in range(20)]
    sent = scripted(monkeypatch, loop)
    p = investigator.investigate(RUN, "C11", "msg")
    assert (p.claim_type, p.confidence) == ("unclear", "low")
    assert sum(m["role"] == "tool" for m in sent[-1]) == config.TOOL_CALL_BUDGET   # 6 tool calls run, no 7th
    assert "budget" in p.summary


def test_token_budget_stops_the_loop_and_abstains(monkeypatch):
    big = [reply(tool_calls=[tool_call("find_invoices", {"product_text": ""}, i)],
                 tokens=config.INVESTIGATE_TOKEN_BUDGET) for i in range(5)]
    sent = scripted(monkeypatch, big)
    p = investigator.investigate(RUN, "C11", "msg")
    assert (p.claim_type, p.confidence) == ("unclear", "low")
    assert len(sent) == 1


def test_a_repeated_tool_call_gets_a_nudge_instead_of_the_same_data_again(monkeypatch):
    again = {"invoice_id": 5011}
    sent = scripted(monkeypatch, [reply(tool_calls=[tool_call("get_invoice", again, 0)]),
                                  reply(tool_calls=[tool_call("get_invoice", again, 1)]),
                                  reply(content=json.dumps(GOOD))])
    p = investigator.investigate(RUN, "C11", "msg")
    second_result = json.loads(sent[2][-1]["content"])
    assert "already" in second_result["note"] and "lines" not in second_result
    assert p.invoice_id == 5011


def test_a_repeat_written_with_different_spacing_is_still_caught(monkeypatch):
    """B6 (found by the judge, ticket 14): the real model sent {"invoice_id": 5009} then {"invoice_id":5009}."""
    first = NS(id="call_0", function=NS(name="get_invoice", arguments='{"invoice_id": 5011}'))
    again = NS(id="call_1", function=NS(name="get_invoice", arguments='{"invoice_id":5011}'))
    sent = scripted(monkeypatch, [reply(tool_calls=[first]), reply(tool_calls=[again]),
                                  reply(content=json.dumps(GOOD))])
    investigator.investigate(RUN, "C11", "msg")
    assert "already" in json.loads(sent[2][-1]["content"])["note"]


def test_each_tool_call_is_written_to_the_run_history(monkeypatch):
    scripted(monkeypatch, [reply(tool_calls=[tool_call("find_invoices", {"product_text": "deadlatch"})]),
                           reply(content=json.dumps(GOOD))])
    investigator.investigate(RUN, "C11", "msg")
    tools = [h for h in db.get_run(RUN)[1] if h["step"] == "tool"]
    assert len(tools) == 1
    assert tools[0]["reason"].startswith('find_invoices {"product_text": "deadlatch"} -> 1 invoice')
