# S3 failure log: mistakes found while building, and how they were fixed

Same format as `docs/S1_FAILURE_LOG.md`: **what happened → why it matters → how it was found → the fix → the proof.**
- **Part A, AI mistakes:** what the real model did wrong (F entries, from ticket 06 on).
- **Part B, build gaps:** holes in our own code (B entries).

# Part A: AI mistakes
(none yet: the real model starts in ticket 06)

# Part B: build gaps

## B1. The agent's test run broke in its no-secrets environment (found 2026-12-08, ticket 02) — FIXED
- **Seen:** `run_tests` in the run's workspace failed with `ModuleNotFoundError: No module named 'pydantic'`
  before any test ran. pytest auto-loads every installed plugin; the LangSmith plugin (installed with
  LangGraph) needs pydantic from the user site-packages, which Python can't find when the environment holds
  only PATH (spec: commands run with an empty environment apart from PATH, so no secrets are visible).
- **Why it matters:** every run would end with "tests failed" for a reason unrelated to the agent's change;
  the revise step would then "fix" code that was fine.
- **Found:** the first tracer-bullet test (`test_happy_path...`: checks passed = False), then running the
  workspace tests directly.
- **Fix:** the agent's commands set `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` (pytest docs: "disable plugin
  auto-loading"), so only pytest itself runs. The environment still holds no secrets.
- **Proof:** `tests/test_s3_tracer.py` 6/6; live CLI run: check "19 passed".

## B2. A second run with the same workspace id crashed on Windows (found 2026-12-09, ticket 03) — FIXED
- **Seen:** `PermissionError: [WinError 5] Access is denied` on `.git/objects/...` when a workspace folder
  already existed. Git marks its object files read-only; `shutil.rmtree` on Windows refuses to delete them.
- **Why it matters:** any rerun or retry with an existing folder would end FAILED before the agent started.
- **Found:** the new tool tests reuse one workspace id across test runs.
- **Fix:** `workspace.remove()` clears the read-only flag and retries (Python docs `shutil.rmtree` onerror example).
- **Proof:** `tests/test_s3_tools.py` passes on repeated runs.

## B3. Lint check read a cut-off ruff report (found 2026-12-09, ticket 03) — FIXED
- **Seen:** `run_lint` reported "findings: None". Command output is cut to the last 6000 characters for the
  model; ruff's JSON report for 14 findings is longer, so the cut JSON could not be parsed.
- **Why it matters:** the lint check would always fail, and the revise step would chase a fake failure.
- **Found:** `test_run_lint_compares_with_the_baseline`.
- **Fix:** the lint command reads ruff's full report; only the text shown to the model is shortened.
- **Proof:** lint test passes; live run shows "14 findings, baseline 14, new 0".
