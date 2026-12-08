"""The S3 agent: fixed steps (spec "Steps"; PDF S3 example flow).

understand -> inspect -> plan -> code -> check -> review
The AI picks tools only inside inspect and code, at most config.S3_MAX_TOOL_CALLS rounds per step.
Every AI call goes through the S1 gateway (app.ai.complete) and is recorded in s3_ai_calls.
Ticket 02 = the straight path; ticket 04 adds revise-once, ESCALATED and FAILED routing.
"""
import json
import time
import traceback
import uuid
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app import ai, config
from app.s3agent import store, stub, tools, workspace

SYSTEM = ("You are a careful coding agent working in a small Python repo (an F1 optimal-lap video renderer). "
          "Follow the repo's NOW.md and rules/HOUSE_RULES.md. Use only the tools given. Never invent data.")


class Understand(BaseModel):
    criteria: list[str]
    in_scope: bool
    reason: str


class Inspect(BaseModel):
    findings: list[str]
    data_limits: list[str]


class Plan(BaseModel):
    steps: list[str]
    files: list[str]
    test_per_criterion: dict[str, str]


class Review(BaseModel):
    summary: str
    risks: list[str]


class S3State(TypedDict, total=False):
    run_id: str
    request: str
    ws: str
    criteria: list
    findings: list
    data_limits: list
    plan: dict
    checks: dict


def _stub(obj):
    return json.dumps(obj) if config.AI_MODE == "stub" else None


def _ask(s, model, prompt, stub_answer):
    """One structured AI answer."""
    r = ai.complete(s["run_id"], "s3", [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                    mock_response=_stub(stub_answer), record=store.record_ai_call, response_format=model)
    return model.model_validate_json(r.choices[0].message.content)


def _tool_loop(s, step, prompt, stub_turns):
    """Let the AI call tools until it stops or the per-step limit is reached. Returns its last text."""
    ws = Path(s["ws"])
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    for i in range(config.S3_MAX_TOOL_CALLS):
        turn = stub_turns[i] if i < len(stub_turns) else None
        fake_calls = [{"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                       "function": {"name": n, "arguments": json.dumps(a)}} for n, a in turn] if turn else None
        r = ai.complete(s["run_id"], "s3", messages, mock_response=None if turn or config.AI_MODE != "stub" else "done",
                        mock_tool_calls=fake_calls, record=store.record_ai_call, tools=tools.SPECS)
        msg = r.choices[0].message
        if not msg.tool_calls:
            return msg.content or ""
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
        for tc in msg.tool_calls:
            start = time.perf_counter()
            result, blocked = tools.call(ws, tc.function.name, tc.function.arguments)
            store.event(s["run_id"], step, "tool", tc.function.name, json.loads(tc.function.arguments or "{}"),
                        result, blocked, _ms(start))
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return f"stopped: tool-call limit {config.S3_MAX_TOOL_CALLS} reached"


def _ms(start):
    return int((time.perf_counter() - start) * 1000)


def _step(name, fn):
    def wrapped(s):
        start = time.perf_counter()
        out = fn(s) or {}
        store.event(s["run_id"], name, "step", name, result=out.pop("_note", "done"), duration_ms=_ms(start))
        return out
    return wrapped


def understand(s):
    u = _ask(s, Understand, f"Request:\n{s['request']}\n\nTurn it into acceptance criteria and say whether it is "
                            "in scope for this repo.", stub.UNDERSTAND)
    store.update_run(s["run_id"], criteria=u.criteria)
    return {"criteria": u.criteria, "_note": f"{len(u.criteria)} criteria, in scope: {u.in_scope}"}


def inspect(s):
    _tool_loop(s, "inspect", f"Request:\n{s['request']}\nCriteria: {s['criteria']}\n\nRead the rules, code and data "
                             "you need. Note anything the data cannot support.", stub.INSPECT_TURNS)
    i = _ask(s, Inspect, "List your findings and the data limits.", stub.INSPECT)
    store.update_run(s["run_id"], findings={"findings": i.findings, "data_limits": i.data_limits})
    return {"findings": i.findings, "data_limits": i.data_limits,
            "_note": f"{len(i.findings)} findings, {len(i.data_limits)} data limits"}


def plan(s):
    p = _ask(s, Plan, f"Request:\n{s['request']}\nCriteria: {s['criteria']}\nFindings: {s['findings']}\n"
                      f"Data limits: {s['data_limits']}\n\nWrite a short plan.", stub.PLAN)
    store.update_run(s["run_id"], plan=p.model_dump())
    return {"plan": p.model_dump(), "_note": f"{len(p.steps)} steps, files {p.files}"}


def code(s):
    note = _tool_loop(s, "code", f"Request:\n{s['request']}\nPlan: {json.dumps(s['plan'])}\n\nMake the change with "
                                 "edit_file / create_file. Stop when done.", stub.CODE_TURNS)
    return {"_note": note[:200] or "done"}


def check(s):
    """Code, not the AI, runs the three checks (spec "check"): pytest, ruff against the baseline, 1-second preview."""
    ws, checks = Path(s["ws"]), {}
    for name in ("run_tests", "run_lint", "render_preview"):
        start = time.perf_counter()
        result, blocked = tools.call(ws, name, "{}")
        out = json.loads(result) if not blocked else {"passed": False, "output": result}
        store.event(s["run_id"], "check", "tool", name, {}, out.get("output", "")[-500:], blocked, _ms(start))
        checks[name.removeprefix("run_").removeprefix("render_")] = out
    store.update_run(s["run_id"], checks=checks)
    return {"checks": checks, "_note": ", ".join(f"{k} {'passed' if v['passed'] else 'FAILED'}"
                                                 for k, v in checks.items())}


def review(s):
    d = workspace.diff(Path(s["ws"]))
    rv = _ask(s, Review, f"Request:\n{s['request']}\nDiff:\n{d[:8000]}\nChecks: {json.dumps(s['checks'])[:3000]}\n"
                         f"Data limits: {s['data_limits']}\n\nSummarise the change and list the risks.", stub.REVIEW)
    store.update_run(s["run_id"], diff=d, summary=rv.summary, risks=rv.risks, status="REVIEW_REQUESTED")
    return {"_note": "REVIEW_REQUESTED"}


def build_graph():
    g = StateGraph(S3State)
    names = ["understand", "inspect", "plan", "code", "check", "review"]
    fns = [understand, inspect, plan, code, check, review]
    for n, f in zip(names, fns):
        g.add_node(n, _step(n, f))
    g.add_edge(START, names[0])
    for a, b in zip(names, names[1:]):
        g.add_edge(a, b)
    g.add_edge(names[-1], END)
    return g.compile()


graph = build_graph()


def run(run_id, request):
    try:
        ws = workspace.create(run_id)
        graph.invoke({"run_id": run_id, "request": request, "ws": str(ws)})
    except Exception as e:      # infrastructure error: the run ends FAILED with the reason, never silently
        store.event(run_id, "run", "step", "failed", result=traceback.format_exc()[-1500:])
        store.update_run(run_id, status="FAILED", reason=f"{type(e).__name__}: {e}"[:500])
