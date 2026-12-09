# ASSA ABLOY AI Enablement Engineer: technical assessment

| | Scenario | What it is | State |
|---|---|---|---|
| **Primary** | **S1 Workflow orchestration** | ASSA ABLOY New Zealand returns (SGR) + warranty claims. The AI reads a customer's message and proposes facts; code checks them against the invoice and applies ASSA ABLOY NZ's own published rules; a human decides anything unclear. | Built, evaluated, live on Azure |
| **Secondary** | **S3 Code & test agent** | A small coding agent that takes an engineer's weekly F1-video request, inspects the code and data, edits a micro-repo, runs tests, lint and a 1-second render, and asks for review before it commits. The target repo is my own pre-existing F1 pipeline; the agent harness was built for this assessment. | Built, evaluated, live on Azure |

**Live (S1):** https://assa-s1-app.mangobush-b1e1403b.northeurope.azurecontainerapps.io/dashboard (Microsoft sign-in) · API docs at `/docs`.

**Live (S3):** https://assa-s3-app.mangobush-b1e1403b.northeurope.azurecontainerapps.io (API only, Microsoft sign-in; a browser gets 401 by design; used from the CLI, see S3 below).

## Where everything is
| PDF deliverable | S1 | S3 |
|---|---|---|
| Architecture + trust boundaries + data flow (V3) | [`docs/S1_ARCHITECTURE.md`](docs/S1_ARCHITECTURE.md) | [`docs/S3_ARCHITECTURE.md`](docs/S3_ARCHITECTURE.md) |
| Evaluation report: baseline vs final, metrics, failed cases (V5, E5, E7) | [`docs/S1_EVALUATION.md`](docs/S1_EVALUATION.md) | [`docs/S3_EVALUATION.md`](docs/S3_EVALUATION.md) |
| Cost report (V6, L3–L7) | [`docs/S1_COST_REPORT.md`](docs/S1_COST_REPORT.md) | [`docs/S3_COST_REPORT.md`](docs/S3_COST_REPORT.md) |
| Security note (V7) | [`docs/S1_SECURITY.md`](docs/S1_SECURITY.md) | [`docs/S3_SECURITY.md`](docs/S3_SECURITY.md) |
| Scaling, production changes, known limitations (D5, V8) | [`docs/S1_LIMITATIONS.md`](docs/S1_LIMITATIONS.md) | [`docs/S3_LIMITATIONS.md`](docs/S3_LIMITATIONS.md) |
| Every mistake found while building | [`docs/S1_FAILURE_LOG.md`](docs/S1_FAILURE_LOG.md) (AI F1–F10, build B1–B17) | [`docs/S3_FAILURE_LOG.md`](docs/S3_FAILURE_LOG.md) |
| Eval cases with expected results | [`docs/S1_TEST_CASES.md`](docs/S1_TEST_CASES.md) (19 cases) | `evals/s3_hidden/` (11 cases with hidden tests) |
| Spec | [`docs/specs/S1_TO_SPEC.md`](docs/specs/S1_TO_SPEC.md) | [`docs/specs/S3_SPEC.md`](docs/specs/S3_SPEC.md) |
| Where the business rules come from (ASSA ABLOY NZ pages) | [`docs/S1_ASSA_RETURNS_SOURCES.md`](docs/S1_ASSA_RETURNS_SOURCES.md) | — |

## Code map (S1)
| Path | Does |
|---|---|
| `app/main.py` | FastAPI: submit a claim, staff decision, status, dashboard endpoints |
| `app/workflow.py` | LangGraph graph: validate → investigate → decide → review → credit → reply, saved in Postgres after every step |
| `app/investigator.py` | The AI step: 2 tools (`find_invoices`, `get_invoice`), strict JSON output, tool-call + token budgets |
| `app/nz_rules.py` | The rule table (14 rows + brand warranty table), each row with its source |
| `app/db.py` | Postgres: claims, steps, AI calls, credits; re-checks every AI fact against the invoice |
| `app/ai.py` | The one door to every model: LiteLLM, retries, tokens, latency, cost per call |
| `app/credit_service.py` | Stand-in credit system with retries + backoff, idempotent per run |
| `app/replies.py` | Customer reply: AI writes words, code fills every number |
| `app/logs.py` | JSON logs, every line carries the run id (→ App Insights on Azure) |
| `app/worker.py` | Background thread: resumes unfinished claims, expires reviews after 48 h |
| `evals/` | Eval runner, held-out set, judge model + rubric, cost comparison |
| `infra/` | `deploy.sh` (whole Azure environment from nothing; rerun = redeploy), `teardown.sh` |
| `tests/` | Deterministic tests (stand-in AI, real Postgres) |

## Code map (S3)
| Path | Does |
|---|---|
| `s3/__main__.py` | CLI: `python -m s3` opens a `>` prompt, one request per line; `python -m s3 show <run-id>` |
| `app/s3_main.py` | S3-only FastAPI app |
| `app/s3agent/api.py` | `POST /code-changes`, `GET /code-changes/{id}`, `/frame.png`, `/review` |
| `app/s3agent/agent.py` | Fixed steps: understand → inspect → plan → code → check → revise once → review → wrap-up |
| `app/s3agent/tools.py` | 10 tools + path guard (no shell, no network) |
| `app/s3agent/workspace.py` | Per-run git copy of the micro-repo; git is done by code only |
| `app/s3agent/store.py` | `s3_runs`, `s3_events`, `s3_ai_calls` |
| `s3_fixture/` | The micro-repo: renderer, cached laps for 4 tracks, house rules, HUD layout guide, starter tests |
| `s3/demo_request*.md` | The three demo requests (gear, brake, throttle) |
| `evals/s3_runner.py`, `evals/s3_judge.py`, `evals/s3_hidden/` | Eval runner, grader model, 11 cases with hidden tests |
| `Dockerfile.s3`, `infra/deploy_s3.sh`, `infra/teardown_s3.sh` | S3 image + Azure deploy/teardown (S3 pieces only) |

## Prerequisites
- Python 3.10, Docker Desktop (for local Postgres 16).
- For real AI: an OpenRouter API key. Without it everything runs on the stand-in AI (no network, no cost).
- For Azure: Azure CLI (tested 2.94), `az login`, a subscription with a resource group `assa-assessment`.

## Run locally
```bash
pip install -r requirements.txt
cp .env.example .env              # put OPENROUTER_API_KEY in it; AI_MODE=stub or real
docker compose up -d              # Postgres on port 5433
python -m app.db                  # create tables + NZ sample data
uvicorn app.main:app --port 8000  # then open http://localhost:8000/dashboard or /docs
python -m app.demo_fill           # optional: send the 12 answer-key customers' claims (fills the staff queue)
```
**S3:**
```bash
AI_MODE=stub python -m uvicorn app.s3_main:app --port 8002
S3_BASE_URL=http://localhost:8002 python -m s3     # then type a request at the > prompt
```
On Azure: set `S3_BASE_URL` and `S3_SCOPE` (printed by `infra/deploy_s3.sh`), `az login`, then `python -m s3`.

**S1:** send a claim on `/docs`: `POST /refund-requests` with header `Idempotency-Key` (required) and a body with the customer id and message. Follow it with `GET /refund-requests/{run_id}` (state, every step, tool calls, AI cost). Locally, staff are named with the `Staff-Id` header.

## Tests
```bash
python -m pytest -q      # needs the Docker Postgres; always uses the stand-in AI (tests/conftest.py)
```
CI (`.github/workflows/tests.yml`) runs the same suite on every push against a Postgres 16 service container.

## Evaluation
```bash
python -m evals.runner                       # 19 cases x 3 runs, stand-in AI, free
python -m evals.runner --ai real             # real AI for cases 1-12, judge on (~$0.14)
python -m evals.runner --ai real --set heldout --no-judge   # 12 reworded cases never tuned on
python -m evals.runner --ai real --no-judge --models baseline  --name COST_baseline_real
python -m evals.runner --ai real --no-judge --models optimized --name COST_optimized_real
python -m evals.compare docs/eval/COST_baseline_real.json docs/eval/COST_optimized_real.json
```
**S3:**
```bash
python -m evals.s3_runner --name mine          # all 11 cases, AI_MODE=real
python -m evals.s3_runner --regrade docs/eval/S3_after_V1_V2_real.json --name regraded
python -m pytest tests/test_s3_hidden_cases.py -q   # proves the hidden tests
```
S3 result: 11/11 cases pass (first eval run 9/11): [`docs/eval/S3_final_11.md`](docs/eval/S3_final_11.md), explained in [`docs/S3_EVALUATION.md`](docs/S3_EVALUATION.md).

S1: each run writes `docs/eval/<name>.md` + `.json`. Exit code 0 only if every case passes all its runs (pass^k). Results and how each number is measured: [`docs/S1_EVALUATION.md`](docs/S1_EVALUATION.md).

## Deploy to Azure
```bash
bash infra/deploy.sh     # registry, Postgres B1ms, Key Vault, App Insights, Entra sign-in, Container App; North Europe
bash infra/teardown.sh   # deletes it all, keeps the resource group + budget alert
bash infra/deploy_s3.sh    # S3: its own container app, database, Key Vault, App Insights, Entra sign-in
bash infra/teardown_s3.sh  # S3 pieces only
```
Names and generated passwords are kept in `.env.azure` (gitignored); the script reuses them, so a rerun updates rather than duplicates. Cost: about $1/day.

Follow one claim in the cloud: App Insights → Logs → `traces | where customDimensions.run_id == "<run id>"`.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Tests or app can't reach the database | Start Docker Desktop, `docker compose up -d`. After a Docker restart, restart the app too (its DB connection dies). |
| Port 8000 already in use | `uvicorn app.main:app --port 8001` |
| `422` on submit | The `Idempotency-Key` header is missing or the message is empty. |
| Tests call the paid AI | They can't: `tests/conftest.py` forces `AI_MODE=stub` (B5). |
| Cost shows $0 with real AI | Model id missing from `config.MODEL_PRICES` (LiteLLM has no price for these OpenRouter ids, B4). |
| `az` on Windows: `C:/Program Files/Git/subscriptions/...` | `export MSYS_NO_PATHCONV=1` (B12). |
| `az acr build` crashes with `UnicodeEncodeError` | `export PYTHONIOENCODING=utf-8` (B9). |
| `az` mis-reads a quoted argument with spaces (e.g. a KQL query) | Use the CLI's own Python: `"C:/Program Files/Microsoft SDKs/Azure/CLI2/python.exe" -IBm azure.cli ...` (B12). |
| `RequestDisallowedByAzure` creating resources | Region closed to new subscriptions; the script uses North Europe (B8). |

## Data
All customers, invoices and prices are synthetic (prices sized from a public ASSA ABLOY price book and labelled). The rules are quoted from ASSA ABLOY NZ's public returns page, terms of sale and brand warranties. S3's target repo (`s3_fixture/`) is my own pre-existing F1 video pipeline with cached lap data. No confidential or production data (PDF G7).
