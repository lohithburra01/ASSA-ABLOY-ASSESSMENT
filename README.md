# ASSA ABLOY AI Enablement Engineer: technical assessment

| | Scenario | What it is | State |
|---|---|---|---|
| **Primary** | **S1 Workflow orchestration** | ASSA ABLOY New Zealand returns (SGR) + warranty claims. The AI reads a customer's message and proposes facts; code checks them against the invoice and applies ASSA ABLOY NZ's own published rules; a human decides anything unclear. | Built, evaluated, live on Azure |
| **Secondary** | **S3 Code & test agent** | A small coding agent that does one real task on a micro-repo, validated by deterministic tests. | In progress (see `NOW.md`, S3 section) |

**Live (S1):** https://assa-s1-app.mangobush-b1e1403b.northeurope.azurecontainerapps.io/dashboard (Microsoft sign-in) · API docs at `/docs`.

## Where everything is
| PDF deliverable | File |
|---|---|
| Architecture + trust boundaries + data flow (V3) | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Evaluation report: baseline vs final, metrics, failed cases (V5, E5, E7) | [`docs/eval/EVAL_REPORT.md`](docs/eval/EVAL_REPORT.md) |
| Cost report (V6, L3–L7) | [`docs/COST_REPORT.md`](docs/COST_REPORT.md) |
| Security note (V7) | [`docs/SECURITY.md`](docs/SECURITY.md) |
| Scaling, production changes, known limitations (D5, V8) | [`docs/PRODUCTION.md`](docs/PRODUCTION.md) |
| Every mistake found while building (AI F1–F8, build B1–B12) | [`docs/S1_FAILURE_LOG.md`](docs/S1_FAILURE_LOG.md) |
| Answer key: 19 cases with expected results | [`docs/S1_TEST_CASES.md`](docs/S1_TEST_CASES.md) |
| Where the business rules come from (ASSA ABLOY NZ pages) | [`docs/S1_ASSA_RETURNS_SOURCES.md`](docs/S1_ASSA_RETURNS_SOURCES.md) |
| Every PDF requirement with an ID | [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) |

## Code map (S1)
| Path | Does |
|---|---|
| `app/main.py` | FastAPI: submit a claim, staff decision, status, dashboard endpoints |
| `app/workflow.py` | LangGraph graph: validate → investigate → decide → review → credit → reply, saved in Postgres after every step |
| `app/investigator.py` | The AI step: 2 tools (`find_invoices`, `get_invoice`), strict JSON output, tool-call + token budgets |
| `app/nz_rules.py` | The rule table (13 rows + brand warranty table), each row with its source |
| `app/db.py` | Postgres: claims, steps, AI calls, credits; re-checks every AI fact against the invoice |
| `app/ai.py` | The one door to every model: LiteLLM, retries, tokens, latency, cost per call |
| `app/credit_service.py` | Stand-in credit system with retries + backoff, idempotent per run |
| `app/replies.py` | Customer reply: AI writes words, code fills every number |
| `app/logs.py` | JSON logs, every line carries the run id (→ App Insights on Azure) |
| `app/worker.py` | Background thread: resumes unfinished claims, expires reviews after 48 h |
| `evals/` | Eval runner, held-out set, judge model + rubric, cost comparison |
| `infra/` | `deploy.sh` (whole Azure environment from nothing; rerun = redeploy), `teardown.sh` |
| `tests/` | 132 deterministic tests (stand-in AI, real Postgres) |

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
Send a claim on `/docs`: `POST /refund-requests` with header `Idempotency-Key` (required) and a body with the customer id and message. Follow it with `GET /refund-requests/{run_id}` (state, every step, tool calls, AI cost). Locally, staff are named with the `Staff-Id` header.

## Tests
```bash
python -m pytest -q      # 132 tests; needs the Docker Postgres; always uses the stand-in AI (tests/conftest.py)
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
Each run writes `docs/eval/<name>.md` + `.json`. Exit code 0 only if every case passes all its runs (pass^k). Results and how each number is measured: [`docs/eval/EVAL_REPORT.md`](docs/eval/EVAL_REPORT.md).

## Deploy to Azure
```bash
bash infra/deploy.sh     # registry, Postgres B1ms, Key Vault, App Insights, Entra sign-in, Container App; North Europe
bash infra/teardown.sh   # deletes it all, keeps the resource group + budget alert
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
All customers, invoices and prices are synthetic (prices sized from a public ASSA ABLOY price book and labelled). The rules are quoted from ASSA ABLOY NZ's public returns page, terms of sale and brand warranties. No confidential or production data (PDF G7).
