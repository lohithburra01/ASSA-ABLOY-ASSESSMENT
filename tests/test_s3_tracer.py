"""S3 ticket 02: one run from CLI request to review, stub AI, through the HTTP API (spec S3 "API", "Steps").

Needs the local Postgres: `docker compose up -d`. Each run executes the micro-repo's starter tests (~4 s).
"""
import hashlib
import io
import json
import logging
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app import logs
from app.main import app
from app.s3agent import store, workspace

REQUEST = "Add lift and gear-change comparison to the optimal-lap video (Zandvoort)"
FIXTURE = Path(__file__).resolve().parents[1] / "s3_fixture"


def _fixture_hash():
    h = hashlib.sha256()
    for p in sorted(FIXTURE.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts:
            h.update(str(p.relative_to(FIXTURE)).encode() + p.read_bytes())
    return h.hexdigest()


def setup_function():
    store.reset()


def _post(client, key="s3-k1", request=REQUEST):
    return client.post("/code-changes", json={"request": request}, headers={"Idempotency-Key": key})


def test_happy_path_ends_review_requested_with_criteria_diff_and_tests():
    client = TestClient(app)
    before = _fixture_hash()

    r = _post(client)
    assert r.status_code == 202
    run_id = r.json()["run_id"]

    s = client.get(f"/code-changes/{run_id}").json()
    assert s["status"] == "REVIEW_REQUESTED"
    assert s["criteria"] and all(isinstance(c, str) for c in s["criteria"])
    assert "--lift-compare" in s["diff"]
    assert s["checks"]["tests"]["passed"] is True
    assert "passed" in s["checks"]["tests"]["output"]
    assert s["summary"] and isinstance(s["risks"], list)

    steps = [e["name"] for e in s["events"] if e["kind"] == "step"]
    assert steps == ["understand", "inspect", "plan", "code", "check", "review"]
    tools = [e["name"] for e in s["events"] if e["kind"] == "tool"]
    assert {"read_file", "edit_file", "run_tests"} <= set(tools)
    for e in s["events"]:
        assert {"step", "kind", "name", "args", "result", "blocked", "duration_ms"} <= set(e)
    assert s["cost"]["ai_calls"] >= 4      # one per AI step, recorded through the S1 gateway

    # the run worked in its own git copy; the micro-repo itself is unchanged
    assert _fixture_hash() == before
    ws = workspace.path(run_id)
    assert ws != FIXTURE and (ws / ".git").is_dir()
    log = subprocess.run(["git", "log", "--oneline"], cwd=ws, capture_output=True, text=True).stdout
    assert len(log.strip().splitlines()) == 1          # only the initial copy; nothing committed before review


def test_same_idempotency_key_returns_the_same_run_and_starts_nothing():
    client = TestClient(app)
    first = _post(client).json()["run_id"]
    again = _post(client)
    assert again.status_code == 202 and again.json()["run_id"] == first
    assert store.count_runs() == 1


def test_idempotency_key_is_required_and_request_not_empty():
    client = TestClient(app)
    assert client.post("/code-changes", json={"request": REQUEST}).status_code == 422
    assert _post(client, request="").status_code == 422


def test_unknown_run_is_404():
    assert TestClient(app).get("/code-changes/00000000-0000-0000-0000-000000000000").status_code == 404


def test_every_step_and_tool_call_is_a_json_log_line_with_the_run_id():
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logs.JsonFormatter())
    logs.log.addHandler(h)
    try:
        run_id = _post(TestClient(app), key="s3-log").json()["run_id"]
    finally:
        logs.log.removeHandler(h)
    lines = [json.loads(x) for x in buf.getvalue().splitlines()]
    mine = [x for x in lines if x["event"] in ("s3_step", "s3_tool")]
    assert mine and all(x["run_id"] == run_id for x in mine)
    assert len(mine) == len(store.events(run_id))


def test_cli_prints_each_step_and_the_review_block(capsys, tmp_path, monkeypatch):
    from s3 import __main__ as cli
    monkeypatch.chdir(tmp_path)          # the CLI saves the preview frame in the current folder
    code = cli.main([REQUEST], client=TestClient(app), poll_seconds=0, ask=lambda _: "n", open_file=lambda p: None)
    out = capsys.readouterr().out
    assert code == 0             # reviewed (rejected) = a normal end
    for step in ("understand", "inspect", "plan", "code", "check", "review"):
        assert f"[{step}]" in out
    assert "REVIEW_REQUESTED" in out and "Criteria" in out and "--lift-compare" in out
