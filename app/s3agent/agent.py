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
from pydantic import BaseModel, ValidationError

from app import ai, config
from app.s3agent import store, stub, tools, workspace

SYSTEM = ("You are a careful coding agent working in a small Python repo (an F1 optimal-lap video renderer). "
          "Follow the repo's NOW.md and rules/HOUSE_RULES.md. Use only the tools given. Never invent data. "
          "Read narrowly: search_text first, then read_file with start and end around what you need. Make "
          "independent tool calls together in one turn. Files the request cites from another repo are "
          "references, not files here.")


MAX_REVISIONS = 1      # PDF S3 example flow: "revise once"

# Why a request is refused at understand (spec "Steps": vague, needs the network, outside the workspace).
Category = Literal["", "criteria unclear", "needs network", "outside workspace"]


# Every field is required and there are no free-form dicts: OpenAI structured outputs (strict mode) requires
# "required" to list every property (found live, failure log F1).
class Understand(BaseModel):
    criteria: list[str]
    in_scope: bool
    category: Category
    reason: str


class Inspect(BaseModel):
    findings: list[str]
    data_limits: list[str]


class CriterionTest(BaseModel):
    criterion: str
    test: str


class PreviewOption(BaseModel):
    option: str
    value: str         # "" for an on/off flag


class Plan(BaseModel):
    steps: list[str]
    files: list[str]
    test_per_criterion: list[CriterionTest]
    preview_track: str                    # the check step renders this track ...
    preview_options: list[PreviewOption]  # ... with these options, so the frame shows the change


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
    seen: list       # the inspect conversation (tool calls and results), continued by code


def _stub(obj):
    return json.dumps(obj) if config.AI_MODE == "stub" else None


def _ask(s, model, prompt, stub_answer, history=None):
    """One structured AI answer. history: an earlier tool loop's messages, so the answer can use its results."""
    messages = (history or [{"role": "system", "content": SYSTEM}]) + [{"role": "user", "content": prompt}]
    for attempt in range(2):     # failure log V2: one retry when the reply is not the schema's JSON
        r = ai.complete(s["run_id"], "s3", messages,
                        mock_response=_stub(stub_answer), record=store.record_ai_call, response_format=model,
                        timeout=config.S3_AI_TIMEOUT_SECONDS)
        content = r.choices[0].message.content or ""
        try:
            return model.model_validate_json(content)
        except ValidationError as e:
            if attempt:
                raise
            messages = messages + [{"role": "assistant", "content": content},
                                   {"role": "user", "content": f"That reply was not valid JSON for the schema: "
                                    f"{str(e)[:300]}\nReply with the JSON object only."}]


def _tool_loop(s, step, prompt, stub_turns, history=None):
    """Let the AI call tools until it stops or the per-step limit is reached. Returns (last text, messages).
    history: an earlier step's messages, so the AI keeps what it already read instead of reading it again."""
    ws = Path(s["ws"])
    messages = list(history or [{"role": "system", "content": SYSTEM}]) + [{"role": "user", "content": prompt}]
    for i in range(config.S3_MAX_TOOL_CALLS):
        turn = stub_turns[i] if i < len(stub_turns) else None
        fake_calls = [{"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                       "function": {"name": n, "arguments": json.dumps(a)}} for n, a in turn] if turn else None
        r = ai.complete(s["run_id"], "s3", messages, mock_response=None if turn or config.AI_MODE != "stub" else "done",
                        mock_tool_calls=fake_calls, record=store.record_ai_call, tools=tools.SPECS,
                        timeout=config.S3_AI_TIMEOUT_SECONDS)
        msg = r.choices[0].message
        if not msg.tool_calls:
            messages.append({"role": "assistant", "content": msg.content or ""})
            return msg.content or "", messages
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
        for tc in msg.tool_calls:
            start = time.perf_counter()
            result, blocked = tools.call(ws, tc.function.name, tc.function.arguments)
            store.event(s["run_id"], step, "tool", tc.function.name, json.loads(tc.function.arguments or "{}"),
                        result, blocked, _ms(start))
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return f"stopped: tool-call limit {config.S3_MAX_TOOL_CALLS} reached", messages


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
    files = tools.list_files(Path(s["ws"]), ".")      # code, not the AI: what the repo holds, so scope is judged on it
    u = _ask(s, Understand, f"Request:\n{s['request']}\n\nRepo files (the next step reads them with tools):\n"
                            f"{files}\n\nTurn it into testable acceptance criteria, one per "
                            "behaviour the request names. It is out of scope (in_scope false, with a category) if it "
                            "needs the network or data that is not in the repo, touches files outside the repo, or "
                            "is too vague to test. Small open details (a threshold, a colour, where on screen) are decisions "
                            "for the plan, not reasons to escalate. Otherwise category is \"\" and reason is \"\".", stub.UNDERSTAND)
    store.update_run(s["run_id"], criteria=u.criteria)
    out = {"criteria": u.criteria, "in_scope": u.in_scope,
           "_note": f"{len(u.criteria)} criteria, in scope: {u.in_scope}"}
    if not u.in_scope:
        out["escalation"] = f"{u.category or 'out of scope'}: {u.reason}"
    return out


def inspect(s):
    _, seen = _tool_loop(s, "inspect", f"Request:\n{s['request']}\nCriteria: {s['criteria']}\n\nInspect before planning: "
                             "read NOW.md and rules/HOUSE_RULES.md; check every data file the request needs with "
                             "inspect_data or get_lap_data (columns, ranges, whether a channel carries information); "
                             "find the code you will change with search_text, then read only those parts. Several "
                             "tool calls per turn are fine. Note anything the data cannot support. Stop when you "
                             "know enough to plan.", stub.INSPECT_TURNS)
    i = _ask(s, Inspect, "From what the tools returned above, list your findings (facts with file and line or tool "
                   "result) and the data limits (what the data cannot support).", stub.INSPECT, history=seen)
    store.update_run(s["run_id"], findings={"findings": i.findings, "data_limits": i.data_limits})
    return {"findings": i.findings, "data_limits": i.data_limits, "seen": seen,
            "_note": f"{len(i.findings)} findings, {len(i.data_limits)} data limits"}


def plan(s):
    """Continues the inspect conversation, so the plan uses the paths and lines the tools returned."""
    prompt = (f"Findings: {s['findings']}\nData limits: {s['data_limits']}\n\nWrite a short plan: the steps, the "
              "files to create or change, one test per criterion (new tests go in tests/), and the 1-second preview "
              "the check step will render so the frame shows the change: a track key from data/tracks.json and only "
              "the extra renderer options your change needs, with real repo paths or values seen above, never "
              "placeholders. The check sets the track files, --zoom, --out and --max-seconds itself.")
    p = _ask(s, Plan, prompt, stub.PLAN, history=s.get("seen"))
    seen = (s.get("seen") or []) + [{"role": "user", "content": prompt},
                                    {"role": "assistant", "content": p.model_dump_json()}]
    store.update_run(s["run_id"], plan=p.model_dump())
    return {"plan": p.model_dump(), "seen": seen, "_note": f"{len(p.steps)} steps, files {p.files}"}


def code(s):
    note, _ = _tool_loop(s, "code", "Now make the change following your plan. You have read the repo above; read more "
                                 "only where you still need it. Create the new files and their tests first, then edit "
                                 "existing files with edit_file (`old` must match once). Never invent data the data "
                                 "limits rule out. Then run run_tests and run_lint and fix what you broke; ruff must not "
                                 "add findings. Stop when both pass.", stub.CODE_TURNS, history=s.get("seen"))
    return {"_note": note[:200] or "done"}


def check(s):
    """Code, not the AI, runs the three checks (spec "check"): pytest, ruff against the baseline, 1-second preview."""
    ws, checks = Path(s["ws"]), {}
    p = s.get("plan") or {}
    preview = {"track": p.get("preview_track") or "zandvoort",
               "options": {o["option"]: (o["value"] or True) for o in p.get("preview_options") or []}}
    for name, args in (("run_tests", {}), ("run_lint", {}), ("render_preview", preview)):
        start = time.perf_counter()
        result, blocked = tools.call(ws, name, json.dumps(args))
        out = json.loads(result) if not blocked else {"passed": False, "output": result}
        store.event(s["run_id"], "check", "tool", name, args, out.get("output", "")[-500:], blocked, _ms(start))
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
    note, _ = _tool_loop(s, "revise", f"Request:\n{s['request']}\nPlan: {json.dumps(s['plan'])}\nFindings: {s['findings']}\n"
                                   f"Changes so far:\n{workspace.diff(Path(s['ws']))[:6000]}\n\nThese checks "
                                   f"failed:\n{report}\n\nFix the cause with edit_file / create_file now; do not only explain. "
                                   "This is your only revision. Run run_tests and run_lint, then stop.", stub.REVISE_TURNS)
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


def run(run_id, request, prepare=None):
    """prepare(ws): evals only (evals/s3_runner.py), changes the fresh copy before the AI sees it (a planted case)."""
    try:
        ws = workspace.create(run_id)
        if prepare:
            prepare(ws)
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
