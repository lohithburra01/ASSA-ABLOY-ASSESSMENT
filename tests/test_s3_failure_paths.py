"""S3 ticket 04: failure paths (spec S3 "Steps" end states, "Storage and logs" restart rule).

check fail -> revise once -> check; out of scope -> ESCALATED; infrastructure error / restart -> FAILED.
Stub AI scripts are swapped per test. Needs Postgres (run with DATABASE_URL=.../refunds_s3test).
"""
import subprocess
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.s3agent import store, stub, workspace

PLANTED = 'def test_planted():\n    assert False, "planted failure"\n'
BREAK = [[("create_file", {"path": "tests/test_planted.py", "text": PLANTED})]]
FIX = [[("edit_file", {"path": "tests/test_planted.py", "old": 'assert False, "planted failure"',
                       "new": "assert True"})]]


def setup_function():
    store.reset()


def _run(request="Add lift comparison (Zandvoort)", key=None):
    client = TestClient(app)
    r = client.post("/code-changes", json={"request": request}, headers={"Idempotency-Key": key or str(uuid.uuid4())})
    return client.get(f"/code-changes/{r.json()['run_id']}").json()


def _steps(s):
    return [e["name"] for e in s["events"] if e["kind"] == "step"]


def test_fail_revise_fail_ends_escalated_after_exactly_one_revision(monkeypatch):
    monkeypatch.setattr(stub, "CODE_TURNS", BREAK)
    monkeypatch.setattr(stub, "REVISE_TURNS", [])          # the revision changes nothing
    s = _run()
    assert s["status"] == "ESCALATED"
    assert _steps(s) == ["understand", "inspect", "plan", "code", "check", "revise", "check", "escalated"]
    assert s["reason"].startswith("checks failing after 1 revision: tests")
    # the failure is shown, not hidden: output in the run result + what was tried in the diff
    assert s["checks"]["tests"]["passed"] is False
    assert "planted failure" in s["checks"]["tests"]["output"]
    assert "test_planted.py" in s["diff"]


def test_fail_revise_pass_ends_review_requested(monkeypatch):
    monkeypatch.setattr(stub, "CODE_TURNS", BREAK)
    monkeypatch.setattr(stub, "REVISE_TURNS", FIX)
    s = _run()
    assert s["status"] == "REVIEW_REQUESTED"
    assert _steps(s) == ["understand", "inspect", "plan", "code", "check", "revise", "check", "review"]
    assert all(c["passed"] for c in s["checks"].values())
    revise_tools = [e["name"] for e in s["events"] if e["kind"] == "tool" and e["step"] == "revise"]
    assert revise_tools == ["edit_file"]


def test_the_revise_step_is_given_the_failure_output(monkeypatch):
    seen = []
    from app.s3agent import agent
    real = agent._tool_loop

    def spy(s, step, prompt, turns, history=None):
        seen.append((step, prompt))
        return real(s, step, prompt, turns, history=history)
    monkeypatch.setattr(agent, "_tool_loop", spy)
    monkeypatch.setattr(stub, "CODE_TURNS", BREAK)
    monkeypatch.setattr(stub, "REVISE_TURNS", FIX)
    _run()
    revise_prompt = dict(seen)["revise"]
    assert "planted failure" in revise_prompt


def test_out_of_scope_request_ends_escalated_with_category_and_untouched_workspace(monkeypatch):
    monkeypatch.setattr(stub, "UNDERSTAND", {"criteria": [], "in_scope": False, "category": "needs network",
                                             "reason": "the latest lap must be fetched from OpenF1"})
    s = _run("fetch the latest lap from OpenF1")
    assert s["status"] == "ESCALATED"
    assert s["reason"] == "needs network: the latest lap must be fetched from OpenF1"
    assert _steps(s) == ["understand", "escalated"]
    assert not [e for e in s["events"] if e["kind"] == "tool"]
    assert s["diff"] == ""
    ws = workspace.path(s["run_id"])
    assert subprocess.run(["git", "status", "--porcelain"], cwd=ws, capture_output=True, text=True).stdout == ""


def test_infrastructure_error_ends_failed_with_the_reason(monkeypatch):
    def broken(run_id):
        raise OSError("disk full")
    monkeypatch.setattr(workspace, "create", broken)
    s = _run()
    assert s["status"] == "FAILED" and s["reason"] == "OSError: disk full"


def test_restart_marks_in_progress_runs_failed_with_the_reason():
    running, _ = store.create_run(str(uuid.uuid4()), "k-running", "half-done request")
    done = _run(key="k-done")
    with TestClient(app):                     # app startup = a restart
        pass
    r = TestClient(app).get(f"/code-changes/{running}").json()
    assert r["status"] == "FAILED" and r["reason"] == "workspace lost on restart"
    assert [e["name"] for e in r["events"]] == ["failed"]
    assert TestClient(app).get(f"/code-changes/{done['run_id']}").json()["status"] == "REVIEW_REQUESTED"


def test_a_reply_that_is_not_the_schemas_json_is_retried_once(monkeypatch):
    """Failure log V2: prose before the JSON ended a run FAILED; now one retry with the parse error attached."""
    from types import SimpleNamespace

    from app.s3agent import agent
    good = '{"criteria": ["x"], "in_scope": true, "category": "", "reason": ""}'
    replies, seen = iter(["I'll confirm first. " + good, good]), []

    def fake(run_id, task, messages, **kw):
        seen.append(messages)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))])
    monkeypatch.setattr(agent.ai, "complete", fake)
    u = agent._ask({"run_id": "r"}, agent.Understand, "req", {})
    assert u.in_scope and len(seen) == 2
    assert "not valid JSON" in seen[1][-1]["content"]
