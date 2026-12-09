"""Proves the hidden tests of the demo requests (ticket 11): each case's tests pass on its reference solution and
the feature tests fail on the untouched micro-repo, so a failing hidden test means the agent failed, not the test."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import config

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = ROOT / "evals" / "s3_hidden"
APPLY = ROOT / "evals" / "s3_reference" / "apply.py"
IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", "*.mp4")
# Tests that need the change: they must fail on the untouched repo. The rest (data facts, "stops and draws no
# video", "unchanged without the option") hold on the untouched repo too.
MUST_FAIL = {
    "case01_gear": ["test_gear_at_endpoints_and_between_samples", "test_gear_at_on_the_real_lap",
                    "test_gear_data_missing_on_the_sim_lap",
                    "test_gear_sits_in_the_speed_rows_left_column_and_nothing_else_changes",
                    "test_zandvoort_zoom_is_half_and_other_tracks_unchanged"],
    "case04_brake": ["test_brake_at_endpoints_and_between_samples", "test_brake_at_matches_every_sample_of_a_lap",
                     "test_brake_sits_in_the_speed_rows_right_column_and_nothing_else_changes"],
    "case05_throttle": ["test_throttle_at_endpoints_and_between_samples",
                        "test_throttle_at_is_a_whole_number_percentage_on_the_real_lap",
                        "test_throttle_sits_in_the_speed_rows_left_column_and_nothing_else_changes"],
}


def install_hidden(case, repo):
    """Copy a case's hidden tests and the shared helpers into a repo's tests/; returns the test file name."""
    shutil.copy(HIDDEN / "hidden_hud.py", repo / "tests" / "hidden_hud.py")
    (test,) = (HIDDEN / case).glob("test_*.py")
    shutil.copy(test, repo / "tests" / test.name)
    return test.name


def run_hidden(repo, name, original=None):
    env = {k: v for k, v in os.environ.items() if k != "S3_ORIGINAL_REPO"}
    if original:
        env["S3_ORIGINAL_REPO"] = str(original)
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"tests/{name}"],
                          cwd=repo, capture_output=True, text=True, timeout=300, env=env, check=False)


@pytest.mark.parametrize("case", sorted(MUST_FAIL))
def test_hidden_tests_pass_on_the_reference_and_fail_on_the_untouched_repo(tmp_path, case):
    original = tmp_path / "original"
    reference = tmp_path / "reference"
    shutil.copytree(config.S3_FIXTURE, original, ignore=IGNORE)
    shutil.copytree(config.S3_FIXTURE, reference, ignore=IGNORE)
    subprocess.run([sys.executable, str(APPLY), case, str(reference)], check=True)

    name = install_hidden(case, reference)
    ok = run_hidden(reference, name, original=original)
    assert ok.returncode == 0, ok.stdout[-3000:]
    assert "skipped" not in ok.stdout.splitlines()[-1]

    install_hidden(case, original)
    bad = run_hidden(original, name)
    assert bad.returncode != 0
    for test in MUST_FAIL[case]:
        assert any(line.startswith(f"FAILED tests/{name}::{test}") for line in bad.stdout.splitlines()), test
