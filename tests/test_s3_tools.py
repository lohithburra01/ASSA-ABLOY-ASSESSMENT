"""S3 ticket 03: the ten agent tools and the safety guard (spec S3 "Tools", "Run workspace").

Tool tests work on a fresh run workspace (a git copy of s3_fixture/); only the last test needs Postgres.
"""
import json
import os
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from app import config
from app.s3agent import store, stub, tools, workspace

TEN = {"list_files", "read_file", "search_text", "inspect_data", "get_lap_data",
       "edit_file", "create_file", "run_tests", "run_lint", "render_preview"}


@pytest.fixture(scope="module")
def ws():
    w = workspace.create("test-tools")
    yield w
    workspace.remove(w)


def call(ws, name, **args):
    return tools.call(ws, name, json.dumps(args))


def test_every_tool_has_a_function_definition_the_model_can_call():
    names = [s["function"]["name"] for s in tools.SPECS]
    assert set(names) == TEN and len(names) == 10
    for s in tools.SPECS:
        assert s["type"] == "function" and s["function"]["description"]
        assert s["function"]["parameters"]["type"] == "object"


@pytest.mark.parametrize("bad", ["../secret.txt", "..\\secret.txt", "tests/../../x", "/etc/passwd",
                                 os.path.abspath(__file__), ".git/hooks/pre-commit", ""])
def test_path_guard_refuses_paths_outside_the_workspace_and_into_git(ws, bad):
    for name, args in [("read_file", {"path": bad}), ("list_files", {"path": bad}),
                       ("create_file", {"path": bad, "text": "x"}), ("inspect_data", {"path": bad})]:
        if name == "list_files" and bad == "":
            continue                                      # empty folder = the repo root, which is allowed
        result, blocked = call(ws, name, **args)
        assert blocked, (name, bad, result)
        assert result.startswith("blocked:")


def test_path_guard_refuses_a_symlink_that_leaves_the_workspace(ws, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    link = ws / "link.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create symlinks")
    try:
        result, blocked = call(ws, "read_file", path="link.txt")
        assert blocked and "secret" not in result
    finally:
        link.unlink()


def test_list_and_search_stay_in_the_workspace_and_skip_git(ws):
    out, blocked = call(ws, "list_files", path=".")
    assert not blocked and "raceline_video.py" in out and "data/laps/zandvoort_2026_synthetic.csv" in out
    assert ".git/" not in out
    out, blocked = call(ws, "search_text", pattern=r'add_argument\("--tagline"', path=".")
    assert not blocked and "raceline_video.py:" in out


def test_exact_edit_refuses_missing_or_repeated_text(ws):
    (ws / "scratch.py").write_text("a = 1\na = 1\nb = 2\n")
    try:
        _, blocked = call(ws, "edit_file", path="scratch.py", old="zzz", new="y")
        assert blocked
        _, blocked = call(ws, "edit_file", path="scratch.py", old="a = 1\n", new="a = 3\n")
        assert blocked
        assert (ws / "scratch.py").read_text() == "a = 1\na = 1\nb = 2\n"
        _, blocked = call(ws, "edit_file", path="scratch.py", old="b = 2", new="b = 5")
        assert not blocked and (ws / "scratch.py").read_text().endswith("b = 5\n")
    finally:
        (ws / "scratch.py").unlink()


def test_create_file_refuses_to_overwrite(ws):
    _, blocked = call(ws, "create_file", path="NOW.md", text="gone")
    assert blocked and (ws / "NOW.md").read_text().startswith("# NOW")
    _, blocked = call(ws, "create_file", path="newpkg/new_mod.py", text="X = 1\n")
    try:
        assert not blocked and (ws / "newpkg" / "new_mod.py").read_text() == "X = 1\n"
    finally:
        shutil.rmtree(ws / "newpkg")


def test_inspect_data_shows_the_zandvoort_sim_gear_is_always_0(ws):
    out, blocked = call(ws, "inspect_data", path="data/laps/zandvoort_2026_synthetic.csv")
    assert not blocked
    s = json.loads(out)
    assert s["rows"] == 2141
    assert s["columns"]["gear"]["unique"] == [0]
    real = json.loads(call(ws, "inspect_data", path="data/laps/reference_2025_zandvoort_q.csv")[0])
    assert real["columns"]["gear"]["min"] == 3 and real["columns"]["gear"]["max"] == 8


def test_get_lap_data_answers_from_the_cache_only(ws):
    out, blocked = call(ws, "get_lap_data", track="Zandvoort", year=2025, session="Q")
    assert not blocked
    s = json.loads(out)
    assert s["path"] == "data/laps/reference_2025_zandvoort_q.csv" and s["summary"]["rows"] == 263
    sim = json.loads(call(ws, "get_lap_data", track="zandvoort", year=2026, session="sim")[0])
    assert sim["path"] == "data/laps/zandvoort_2026_synthetic.csv"
    for t, y, sess in [("monza", 2025, "Q"), ("zandvoort", 2024, "Q"), ("zandvoort", 2025, "R")]:
        out, blocked = call(ws, "get_lap_data", track=t, year=y, session=sess)
        assert blocked and "not in cache" in out


def test_render_preview_makes_a_frame_from_a_1_second_render(ws):
    out, blocked = call(ws, "render_preview", track="zandvoort")
    assert not blocked, out
    r = json.loads(out)
    assert r["passed"] is True and r["frame"] == "preview.png"
    frame = (ws / "preview.png").read_bytes()
    assert frame[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.parametrize("options", [{"--out": "x.mp4"}, {"--max-seconds": 600}, {"--fence": 3},
                                     {"--no-such-option": 1}, {"--tagline": "../../etc/passwd"},
                                     {"--telemetry-csv": "data/laps/spa_2026_synthetic.csv"}])
def test_render_preview_allows_only_the_renderers_own_safe_options(ws, options):
    out, blocked = call(ws, "render_preview", track="zandvoort", options=options)
    assert blocked, out
    _, blocked = call(ws, "render_preview", track="monza")
    assert blocked


def test_run_lint_compares_with_the_baseline(ws):
    r = json.loads(call(ws, "run_lint")[0])
    assert r["findings"] == 14 and r["new_findings"] == 0 and r["passed"] is True
    (ws / "lint_bad.py").write_text("import os\n")
    try:
        r = json.loads(call(ws, "run_lint")[0])
        assert r["new_findings"] == 1 and r["passed"] is False and "lint_bad.py" in r["output"]
        assert "raceline_video.py" not in r["output"]     # only the new finding is shown, not the baseline's
    finally:
        (ws / "lint_bad.py").unlink()


def test_a_hung_command_ends_as_a_recorded_time_out(ws, monkeypatch):
    monkeypatch.setattr(config, "S3_CMD_TIMEOUT_SECONDS", 1)
    with pytest.raises(tools.Blocked, match="timed out"):
        tools.run_command(ws, [sys.executable, "-c", "import time; time.sleep(10)"])


def test_commands_see_no_secrets(ws, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-should-not-leak")
    _, out = tools.run_command(ws, [sys.executable, "-c", "import os; print(sorted(os.environ))"])
    assert "OPENROUTER_API_KEY" not in out


def test_blocked_actions_appear_in_the_runs_events(monkeypatch):
    from app.main import app
    store.reset()
    bad = [("read_file", {"path": "../../NOW.md"}), ("get_lap_data", {"track": "monza", "year": 2025,
                                                                         "session": "Q"})]
    monkeypatch.setattr(stub, "INSPECT_TURNS", [bad] + stub.INSPECT_TURNS)
    r = TestClient(app).post("/code-changes", json={"request": "Add lift comparison (Zandvoort)"},
                             headers={"Idempotency-Key": "s3-blocked"})
    s = TestClient(app).get(f"/code-changes/{r.json()['run_id']}").json()
    blocked = [e for e in s["events"] if e["blocked"]]
    assert [e["name"] for e in blocked] == ["read_file", "get_lap_data"]
    assert s["status"] == "REVIEW_REQUESTED"
    checks = {e["name"] for e in s["events"] if e["step"] == "check"}
    assert {"run_tests", "run_lint", "render_preview"} <= checks


def test_tests_the_run_started_with_cannot_be_edited_but_new_tests_can(ws):
    """Failure log V1: a failing check is fixed in the code or escalated, never weakened."""
    before = (ws / "tests" / "test_starter.py").read_text()
    _, blocked = call(ws, "edit_file", path="tests/test_starter.py", old="assert len(t) >= 50", new="assert True")
    assert blocked and (ws / "tests" / "test_starter.py").read_text() == before
    try:
        _, blocked = call(ws, "create_file", path="tests/test_new.py", text="def test_x():\n    assert 1\n")
        assert not blocked
        _, blocked = call(ws, "edit_file", path="tests/test_new.py", old="assert 1", new="assert 2")
        assert not blocked
    finally:
        (ws / "tests" / "test_new.py").unlink()
