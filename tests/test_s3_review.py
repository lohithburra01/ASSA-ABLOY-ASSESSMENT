"""S3 ticket 05: review and wrap-up (spec S3 "API", "Steps" review / wrap-up, "CLI").

Accept -> NOW.md updated + one commit on branch s3/<run-id>; reject -> nothing committed.
Needs Postgres (run with DATABASE_URL=.../refunds_s3test).
"""
import subprocess
import uuid

from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.s3agent import store, stub, workspace

REQUEST = "Add lift and gear-change comparison to the optimal-lap video (Zandvoort)"


def setup_function():
    store.reset()


def _run(client, request=REQUEST):
    r = client.post("/code-changes", json={"request": request}, headers={"Idempotency-Key": str(uuid.uuid4())})
    return r.json()["run_id"]


def _git(ws, *args):
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, check=False).stdout


def _review(client, run_id, decision, reviewer="ana"):
    headers = {"Reviewer": reviewer} if reviewer else {}
    return client.post(f"/code-changes/{run_id}/review", json={"decision": decision}, headers=headers)


def test_accept_updates_now_md_and_commits_once_on_the_run_branch():
    client = TestClient(app)
    run_id = _run(client)
    ws = workspace.path(run_id)
    now_before = (ws / "NOW.md").read_text(encoding="utf-8")

    r = _review(client, run_id, "accept")
    assert r.status_code == 200 and r.json()["status"] == "ACCEPTED"

    s = client.get(f"/code-changes/{run_id}").json()
    assert s["status"] == "ACCEPTED" and s["reviewer"] == "ana" and s["branch"] == f"s3/{run_id}"
    assert _git(ws, "rev-parse", "--abbrev-ref", "HEAD").strip() == f"s3/{run_id}"
    log = _git(ws, "log", "--format=%s%n%b", "main..HEAD")
    assert len(_git(ws, "log", "--oneline", "main..HEAD").strip().splitlines()) == 1
    assert "Reviewed-by: ana" in log
    changed = _git(ws, "show", "--name-only", "--format=", "HEAD").split()
    assert "NOW.md" in changed and "raceline_video.py" in changed
    now_after = (ws / "NOW.md").read_text(encoding="utf-8")
    assert now_after.startswith(now_before.rstrip()) and stub.WRAP_UP["now_entry"] in now_after
    assert _git(ws, "status", "--porcelain") == ""                 # everything the run changed is committed
    assert [e["name"] for e in s["events"] if e["kind"] == "step"][-2:] == ["review_decision", "wrap_up"]


def test_reject_commits_nothing():
    client = TestClient(app)
    run_id = _run(client)
    ws = workspace.path(run_id)
    r = _review(client, run_id, "reject")
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    s = client.get(f"/code-changes/{run_id}").json()
    assert s["status"] == "REJECTED" and s["reviewer"] == "ana" and s["branch"] is None
    assert len(_git(ws, "log", "--oneline", "--all").strip().splitlines()) == 1    # only the initial copy


def test_review_is_refused_unless_review_requested(monkeypatch):
    client = TestClient(app)
    run_id = _run(client)
    assert _review(client, run_id, "accept").status_code == 200
    again = _review(client, run_id, "reject")                       # already decided
    assert again.status_code == 409
    assert client.get(f"/code-changes/{run_id}").json()["status"] == "ACCEPTED"

    monkeypatch.setattr(stub, "UNDERSTAND", {"criteria": [], "in_scope": False, "category": "needs network",
                                             "reason": "fetch from OpenF1"})
    escalated = _run(client, "fetch the latest lap from OpenF1")
    assert _review(client, escalated, "accept").status_code == 409
    assert _review(client, "00000000-0000-0000-0000-000000000000", "accept").status_code == 404
    assert _review(client, escalated, "maybe").status_code == 422


def test_reviewer_is_required_locally_and_comes_from_sign_in_on_azure(monkeypatch):
    client = TestClient(app)
    run_id = _run(client)
    assert _review(client, run_id, "accept", reviewer=None).status_code == 422
    monkeypatch.setattr(config, "AUTH_MODE", "azure")
    assert _review(client, run_id, "accept").status_code == 401       # a typed Reviewer header is not enough
    r = client.post(f"/code-changes/{run_id}/review", json={"decision": "reject"},
                    headers={"X-MS-CLIENT-PRINCIPAL-NAME": "ana@contoso.com", "Reviewer": "someone-else"})
    assert r.status_code == 200
    assert store.get_run(run_id)["reviewer"] == "ana@contoso.com"


def test_frame_is_served_for_the_run():
    client = TestClient(app)
    run_id = _run(client)
    r = client.get(f"/code-changes/{run_id}/frame.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/code-changes/00000000-0000-0000-0000-000000000000/frame.png").status_code == 404


def test_lost_workspace_on_accept_ends_failed_with_the_reason():
    client = TestClient(app)
    run_id = _run(client)
    workspace.remove(workspace.path(run_id))
    r = _review(client, run_id, "accept")
    assert r.status_code == 200 and r.json()["status"] == "FAILED"
    assert store.get_run(run_id)["reason"] == "workspace lost before wrap-up"


def test_cli_saves_and_opens_the_frame_asks_and_accepts(capsys, tmp_path, monkeypatch):
    from s3 import __main__ as cli
    monkeypatch.chdir(tmp_path)
    opened = []
    code = cli.main([REQUEST], client=TestClient(app), poll_seconds=0, ask=lambda _: "y", open_file=opened.append)
    out = capsys.readouterr().out
    assert code == 0
    assert len(opened) == 1 and opened[0].endswith(".png") and (tmp_path / opened[0]).read_bytes()[:4] == b"\x89PNG"
    assert "ACCEPTED" in out and "branch s3/" in out


def test_cli_without_a_request_opens_a_prompt_runs_each_request_and_quits_on_an_empty_line(capsys, tmp_path,
                                                                                        monkeypatch):
    from s3 import __main__ as cli
    monkeypatch.chdir(tmp_path)
    answers = iter([REQUEST, "y", REQUEST, "n", ""])   # two requests (accept, reject), then quit
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return next(answers)
    code = cli.main([], client=TestClient(app), poll_seconds=0, ask=ask, open_file=lambda p: None)
    out = capsys.readouterr().out
    assert code == 0
    assert prompts == ["> ", "accept? y/n ", "> ", "accept? y/n ", "> "]
    assert "Type a change request" in out
    assert "ACCEPTED" in out and "REJECTED" in out and out.count("[understand]") == 2


def test_cli_show_reprints_a_past_run(capsys):
    from s3 import __main__ as cli
    client = TestClient(app)
    run_id = _run(client)
    _review(client, run_id, "reject")
    code = cli.main(["show", run_id], client=client, poll_seconds=0, ask=lambda _: 1 / 0, open_file=lambda p: None)
    out = capsys.readouterr().out
    assert code == 0
    for step in ("understand", "inspect", "plan", "code", "check", "review", "review_decision"):
        assert f"[{step}]" in out
    assert "edit_file(" in out and "REJECTED" in out and "Reviewer: ana" in out


def test_cli_sends_an_azure_cli_token_only_when_a_scope_is_set():
    from types import SimpleNamespace

    from s3.__main__ import bearer_headers
    seen = []

    def fake_run(args, **_):
        seen.append(args)
        return SimpleNamespace(returncode=0, stdout="tok123\n", stderr="")
    assert bearer_headers(None, run=fake_run) == {} and seen == []
    assert bearer_headers("api://x/user_impersonation", run=fake_run) == {"Authorization": "Bearer tok123"}
    assert seen[0][1:5] == ["account", "get-access-token", "--scope", "api://x/user_impersonation"]


def test_s3_app_serves_only_s3_routes():
    from app.s3_main import app as s3_app
    assert set(s3_app.openapi()["paths"]) == {"/code-changes", "/code-changes/{run_id}", "/code-changes/{run_id}/frame.png",
                     "/code-changes/{run_id}/review", "/me"}
