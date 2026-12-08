"""The S3 agent: fixed steps (spec "Steps"; PDF S3 example flow).

understand -> inspect -> plan -> code -> check -> (revise once -> check) -> review
- understand says out of scope -> ESCALATED with a reason category; no tool runs, the workspace stays as copied.
- check fails -> revise gets the failure output and one more code round -> check again; still failing ->
  ESCALATED with the failing checks' output in the run (PDF S3 "revise once"; spec "Steps").
- an infrastructure error -> FAILED with the reason.
The AI picks tools only inside inspect, code and revise, at most config.S3_MAX_TOOL_CALLS rounds per step.
Every AI call goes through the S1 gateway (app.ai.complete) and is recorded in s3_ai_calls.
"""
import json
import time
import traceback
import uuid
from pathlib import Path
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app import ai, config
from app.s3agent import store, stub, tools, workspace

SYSTEM = ("You are a careful coding agent working in a small Python repo (an F1 optimal-lap video renderer). "
          "Follow the repo's NOW.md and rules/HOUSE_RULES.md. Use only the tools given. Never invent data.")


MAX_REVISIONS = 1      # PDF S3 example flow: "revise once"

# Why a request is refused at understand (spec "Steps": vague, needs the network, outside the workspace).
Category = Literal["", "criteria unclear", "needs network", "outside workspace"]


class Understand(BaseModel):
    criteria: list[str]
    in_scope: bool
    category: Category = ""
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


class WrapUp(BaseModel):
    now_entry: str


class S3State(TypedDict, total=False):
    run_id: str
    request: str
    ws: str
    criteria: list
    findings: list
    data_limits: list
    plan: dict
    checks: dict
    in_scope: bool
    escalation: str
    revisions: int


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
    out = {"criteria": u.criteria, "in_scope": u.in_scope,
           "_note": f"{len(u.criteria)} criteria, in scope: {u.in_scope}"}
    if not u.in_scope:
        out["escalation"] = f"{u.category or 'out of scope'}: {u.reason}"
    return out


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
    frame = Path(s["ws"]) / tools.PREVIEW_PNG
    store.update_run(s["run_id"], diff=d, summary=rv.summary, risks=rv.risks, status="REVIEW_REQUESTED",
                     frame_path=str(frame) if frame.is_file() else None)
    return {"_note": "REVIEW_REQUESTED"}


def _failed(checks):
    return [k for k, v in checks.items() if not v["passed"]]


def revise(s):
    """One more code round, given the output of the checks that failed."""
    failing = _failed(s["checks"])
    report = "\n\n".join(f"== {k} FAILED ==\n{s['checks'][k].get('output', '')[-3000:]}" for k in failing)
    note = _tool_loop(s, "revise", f"Request:\n{s['request']}\nPlan: {json.dumps(s['plan'])}\n\nThese checks "
                                   f"failed:\n{report}\n\nFix the cause with edit_file / create_file. This is your "
                                   "only revision. Stop when done.", stub.REVISE_TURNS)
    return {"revisions": s.get("revisions", 0) + 1, "_note": note[:200] or "done"}


def escalated(s):
    """End state ESCALATED: the reason, plus the diff of anything tried, so nothing is hidden."""
    reason = s.get("escalation") or (f"checks failing after {s.get('revisions', 0)} revision: "
                                     + ", ".join(_failed(s["checks"])))
    store.update_run(s["run_id"], status="ESCALATED", reason=reason[:500], diff=workspace.diff(Path(s["ws"])))
    return {"_note": reason}


def _after_understand(s):
    return "inspect" if s["in_scope"] else "escalated"


def _after_check(s):
    if not _failed(s["checks"]):
        return "review"
    return "revise" if s.get("revisions", 0) < MAX_REVISIONS else "escalated"


def build_graph():
    g = StateGraph(S3State)
    for f in (understand, inspect, plan, code, check, revise, review, escalated):
        g.add_node(f.__name__, _step(f.__name__, f))
    g.add_edge(START, "understand")
    g.add_conditional_edges("understand", _after_understand, ["inspect", "escalated"])
    g.add_edge("inspect", "plan")
    g.add_edge("plan", "code")
    g.add_edge("code", "check")
    g.add_conditional_edges("check", _after_check, ["review", "revise", "escalated"])
    g.add_edge("revise", "check")
    g.add_edge("review", END)
    g.add_edge("escalated", END)
    return g.compile()


graph = build_graph()


def run(run_id, request):
    try:
        ws = workspace.create(run_id)
        graph.invoke({"run_id": run_id, "request": request, "ws": str(ws)})
    except Exception as e:      # infrastructure error: the run ends FAILED with the reason, never silently
        store.event(run_id, "run", "step", "failed", result=traceback.format_exc()[-1500:])
        store.update_run(run_id, status="FAILED", reason=f"{type(e).__name__}: {e}"[:500])


NOW_HEADING = "## Changes by the agent"


def wrap_up(run_id, reviewer):
    """After an accept (spec "Steps" wrap-up): the AI writes a NOW.md entry, code appends it and commits the run's
    changes as one commit on branch s3/<run-id>. Any error -> FAILED with the reason, never silently."""
    start = time.perf_counter()
    r = store.get_run(run_id)
    ws = workspace.path(run_id)
    try:
        if not (ws / ".git").is_dir():
            raise LookupError("workspace lost before wrap-up")
        s = {"run_id": run_id}
        w = _ask(s, WrapUp, f"Request:\n{r['request']}\nSummary: {r['summary']}\nRisks: {r['risks']}\n"
                            f"Diff:\n{(r['diff'] or '')[:6000]}\n\nWrite a short NOW.md entry for the next "
                            "developer: what changed, how to use it, and any data limits. Plain text, no heading.",
                 stub.WRAP_UP)
        now = ws / "NOW.md"
        text = now.read_text(encoding="utf-8").rstrip()
        if NOW_HEADING not in text:
            text += f"\n\n{NOW_HEADING}"
        now.write_text(f"{text}\n\n### Run {run_id}\n{w.now_entry.strip()}\n", encoding="utf-8")
        branch = f"s3/{run_id}"
        title = (r["summary"] or r["request"]).strip().splitlines()[0][:72]
        sha = workspace.commit_on_branch(ws, branch, f"{title}\n\nS3 run {run_id}\nReviewed-by: {reviewer}\n")
        store.update_run(run_id, status="ACCEPTED", branch=branch)
        store.event(run_id, "wrap_up", "step", "wrap_up", result=f"committed {sha[:10]} on {branch}",
                    duration_ms=_ms(start))
    except Exception as e:
        reason = str(e) if isinstance(e, LookupError) else f"{type(e).__name__}: {e}"
        store.event(run_id, "wrap_up", "step", "failed", result=traceback.format_exc()[-1500:])
        store.update_run(run_id, status="FAILED", reason=reason[:500])
