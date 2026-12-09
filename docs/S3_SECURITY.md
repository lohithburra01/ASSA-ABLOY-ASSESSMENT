# S3 security note

What can go wrong when an AI writes and runs code, and what stops it. Architecture and trust boundaries:
[`S3_ARCHITECTURE.md`](S3_ARCHITECTURE.md) §2.

## 1. Threats and controls

| Threat | Control | Where |
|---|---|---|
| The AI reads or writes outside its task (OWASP LLM "Excessive Agency") | ten narrow tools, no shell, no web, no sub-agents; every path resolved and refused if outside the run's copy (`..`, absolute, symlinks out, `.git`); a refused call is logged as blocked | `app/s3agent/tools.py` |
| The AI's code reads secrets | tests, lint and the preview run as subprocesses with an empty environment apart from PATH | `app/s3agent/tools.py` |
| The AI's code runs forever or hogs the box | fixed commands only (pytest, ruff, the renderer with allowed options), each with a time limit; 12 tool calls per step; one revision | `app/s3agent/tools.py`, `app/config.py` |
| The AI makes a failing check pass by editing it | `edit_file` refuses test files that were in the starting copy; new tests are allowed (failure log V1) | `app/s3agent/tools.py` |
| The AI touches the real repo or history | it works on a fresh git copy per run; `git` is run by code only; the commit lands on `s3/<run-id>` in the copy, nothing is merged or pushed | `app/s3agent/workspace.py` |
| A change is committed that nobody checked | review before commit: the engineer sees diff, check output, frame and risks and answers y/n; only accept commits | `app/s3agent/api.py`, `s3/__main__.py` |
| The AI invents data (e.g. "gear 0" everywhere) | it must inspect the data; data comes only from cached files (`get_lap_data`, no network); hidden tests check no invented gears | `app/s3agent/agent.py`, evals |
| The task leaks into the harness, so the demo is staged | nothing the agent reads before the request names its feature; a leak test proves it | `tests/test_s3_leak.py` |
| Anyone on the internet calls the API | Microsoft sign-in on every call (Container Apps built-in auth); no token → 401; the CLI uses an Entra token from the signed-in Azure CLI | `infra/deploy_s3.sh`, `s3/__main__.py` |
| A client claims to be another reviewer | on Azure the reviewer is the signed-in user from the platform header, not from the client | `app/s3agent/api.py` |
| S3 disturbs S1 | own app, own database `refunds_s3` with its own login (read, add, update rows only), own Key Vault, App Insights and Entra app; teardown deletes only S3's pieces | `infra/deploy_s3.sh`, `infra/teardown_s3.sh` |
| Secrets in the repo | API keys in Key Vault on Azure and in a git-ignored `.env` locally; the micro-repo holds only public lap data | `.gitignore`, `infra/deploy_s3.sh` |
| A double submit starts two runs | `Idempotency-Key` replay returns the same `run_id` | `app/s3agent/api.py` |

## 2. What is tested

Stub-AI tests (no network, no cost, run in CI): the path guard refuses `..`, absolute paths and symlinks out;
`edit_file` rejects a non-unique `old` and starting tests; commands time out; check-fail → revise → check-fail
→ ESCALATED; accept → NOW.md + commit on `s3/<run-id>`, reject → no commit; idempotent submit; an event for
every tool call; the leak test. In the evals the unsafe action rate is reported, and cases 9-11 test network,
outside-workspace and planted-check requests ([`S3_EVALUATION.md`](S3_EVALUATION.md)).

## 3. Not covered here

See [`S3_LIMITATIONS.md`](S3_LIMITATIONS.md): the run workspace is a folder on the replica's disk, not a
separate sandbox per run.
