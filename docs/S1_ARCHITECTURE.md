# S1 architecture: ASSA ABLOY NZ returns and warranty claims

**One line:** the AI reads the claim and writes the wording. Code applies every rule, amount, SGR number and approval. Staff take the judgment calls.

Contents: problem and split, component diagram with trust boundaries, workflow graph, data flow for one claim, tables (components, models, tools, state stores, observability), key design decisions.

---

## 1. Problem and split

**Answer:** today a person reads each claim by hand. This system lets the AI do the reading, and keeps every decision in code or with staff.

ASSA ABLOY New Zealand publishes its returns (SGR) process and its brand warranties. Claims arrive by email and phone in the customer's own words. Today a person must find the invoice and lines, classify the claim, check the right rule (30 days, 14 days, made-to-order, warranty length, battery exclusion, the $1,000 approval limit) and decide whether to issue an SGR number ([docs/specs/S1_TO_SPEC.md](specs/S1_TO_SPEC.md), "Problem Statement"). The rules come from ASSA ABLOY NZ's own pages, quoted in [docs/S1_ASSA_RETURNS_SOURCES.md](S1_ASSA_RETURNS_SOURCES.md). The split:

- **AI:** reads the message, looks up this customer's invoices with two read-only tools, and returns a proposal. Later it drafts the reply wording, without numbers ([app/investigator.py](../app/investigator.py), [app/replies.py](../app/replies.py)).
- **Code:** re-checks every fact against the database, applies the 14-row rule table, computes the credit, issues the SGR number and calls the credit service ([app/nz_rules.py](../app/nz_rules.py), [app/db.py](../app/db.py), [app/workflow.py](../app/workflow.py)).
- **Staff:** decide the cases the table sends them: AI unsure, facts don't check out, missing goods, in-warranty faults, over $1,000, earlier claim on the same goods (rows 1, 2, 4, 7, 12, 14 in [app/nz_rules.py](../app/nz_rules.py)).

---

## 2. Components and trust boundaries

**Answer:** one container app holds everything. Two things are untrusted: what comes from the internet (customer text) and what comes back from the model (AI output).

```mermaid
flowchart LR
  subgraph NET["Boundary 1: internet, untrusted input"]
    CUST["Customer browser: claim text"]
    STAFF["Staff browser"]
  end

  subgraph AZ["Azure resource group assa-assessment, North Europe"]
    AUTH["Microsoft Entra sign-in, Container Apps built-in auth"]

    subgraph APP["Container App assa-s1-app, exactly 1 replica"]
      API["FastAPI API, app/main.py"]
      DASH["Dashboard page, app/dashboard/"]
      WK["Background worker thread, app/worker.py"]

      subgraph CODE["Trusted: code decides"]
        WF["LangGraph workflow, app/workflow.py"]
        CHECK["Fact re-check, db.verified_facts"]
        RULES["Rule table, app/nz_rules.py"]
        CREDIT["Fake credit service with retries, app/credit_service.py"]
      end

      subgraph AIZONE["Boundary 2: AI output, untrusted until checked"]
        INV["AI investigator, app/investigator.py"]
        REPLY["Reply drafter, app/replies.py"]
        GW["AI gateway, LiteLLM, app/ai.py"]
      end
    end

    PG[("Postgres flexible server, B1ms, v16")]
    KV["Key Vault: 4 secrets"]
    MON["Application Insights on Log Analytics"]
    ACR["Container Registry: app image"]
  end

  subgraph EXT["Boundary 3: outside model provider"]
    OR["OpenRouter: gpt-4o-mini, gpt-4o"]
  end

  CUST --> AUTH
  STAFF --> AUTH
  AUTH -->|"signed-in requests plus X-MS-CLIENT-PRINCIPAL-NAME"| API
  AUTH --> DASH
  API --> WF
  WK -->|"resume unfinished runs, expire reviews"| WF
  WF --> INV
  WF --> REPLY
  INV --> GW
  REPLY --> GW
  GW -->|"HTTPS, key from Key Vault"| OR
  INV -->|"proposal"| CHECK
  CHECK --> RULES
  RULES --> CREDIT
  WF --> PG
  API --> PG
  CREDIT -->|"payments table, run id as key"| PG
  APP -->|"secrets via managed identity"| KV
  APP -->|"JSON events with run_id"| MON
  ACR -->|"image pull via managed identity"| APP
```

How each boundary is held:

| Boundary | What crosses it | How code holds it | Where |
|---|---|---|---|
| 1. Internet to app | Customer text, staff actions | Entra sign-in in front of the whole app. Staff identity comes only from the platform header, never a typed one. Message 1 to 2,000 characters. Idempotency-Key required. CSP lets only the app's own script run. | [infra/deploy.sh](../infra/deploy.sh) step 9, [app/main.py](../app/main.py) `staff_identity`, `RefundRequest`, `CSP` |
| 1b. Customer text into the model | Prompt injection risk | System prompt says the message is data. Tools take the customer id from the run, not from the model. | [app/investigator.py](../app/investigator.py) `SYSTEM`, `run_tool` |
| 2. AI output into code | The proposal and the reply draft | Strict JSON schema, one retry, then abstain to a human. Every fact re-checked in Postgres. Reply drafts may contain no digits: code fills placeholders. Rejection replies are code templates only. | [app/investigator.py](../app/investigator.py), [app/db.py](../app/db.py) `verified_facts`, [app/replies.py](../app/replies.py) |
| 3. App to model provider | Prompts, completions | Every call goes through one gateway: timeout, 3 attempts, cost and tokens logged. Key read from Key Vault. | [app/ai.py](../app/ai.py), [infra/deploy.sh](../infra/deploy.sh) |
| Customer vs staff data | Internal fields | The customer view is built separately and shows only status, SGR number, credit and reply. Staff reads need sign-in. | [app/main.py](../app/main.py) `_customer_safe`, `staff_reader` |
| App to database | SQL | The app logs in as `claims_app`: select, insert, update only. No create, drop or delete. | [app/db.py](../app/db.py) `grant_app_user` |

---

## 3. Workflow graph

**Answer:** six LangGraph nodes. Code picks every edge. The only pause is staff review. Expiry happens outside the graph.

This matches `build_graph()` in [app/workflow.py](../app/workflow.py) node for node and edge for edge.

```mermaid
flowchart TD
  S(("START")) --> V["validate"]
  V -->|"unknown customer: REJECTED_INVALID"| R["reply"]
  V -->|"customer exists: INVESTIGATING"| I["investigate: AI proposal"]
  I -->|"AI down after 3 attempts: FAILED"| R
  I -->|"proposal saved: VERIFYING"| D["decide: fact re-check plus rule table"]
  D -->|"approve, row 13"| C["credit"]
  D -->|"review, rows 1 2 4 7 12 14: AWAITING_REVIEW"| H["review: interrupt, waits for staff"]
  D -->|"reject, rows 3 5 6 8 9 10 11: REJECTED"| R
  H -->|"staff chose credit"| C
  H -->|"staff chose reject: REJECTED"| R
  H -->|"staff chose repair_replace: CLOSED_REPAIR_REPLACE"| R
  C -->|"REFUNDED with SGR number, or FAILED after 3 attempts, or REJECTED if already credited"| R
  R --> E(("END"))
  X["worker expiry pass, every 5 s, outside the graph"] -.->|"no staff decision in 48 h: EXPIRED, worker writes the reply"| H
```

What the diagram compresses:

- **Retries:** inside `investigate` and `reply`, each model call gets 3 attempts with backoff and jitter ([app/ai.py](../app/ai.py)). Inside `credit`, the credit call gets 3 attempts the same way ([app/credit_service.py](../app/credit_service.py)).
- **Double-credit guard:** `credit` locks the invoice and re-checks "already credited" at credit time ([app/workflow.py](../app/workflow.py) `credit`, [app/db.py](../app/db.py) `credit_guard`).
- **Resume:** after every node LangGraph saves a checkpoint in Postgres, keyed by run id. On startup the worker resumes every unfinished run ([app/worker.py](../app/worker.py) `resume_unfinished`, [app/workflow.py](../app/workflow.py) `resume`).
- **Staff decision:** `POST /refund-requests/{run_id}/decision` stores the decision, then resumes the paused graph ([app/main.py](../app/main.py) `staff_decision`).
- **End state before reply:** every path sets the final state first, then `reply` writes the customer message ([app/workflow.py](../app/workflow.py) `reply`).

---

## 4. Data flow for one claim

**Answer:** the request is stored once, the AI proposes, code checks and decides, the credit is booked once, the customer reads the result.

```mermaid
sequenceDiagram
  autonumber
  actor Cust as Customer
  participant API as FastAPI app/main.py
  participant DB as Postgres
  participant WF as LangGraph workflow
  participant AI as AI investigator plus LiteLLM
  participant OR as OpenRouter
  participant RT as Rule table app/nz_rules.py
  actor Staff as Staff
  participant CS as Fake credit service

  Cust->>API: POST /refund-requests with Idempotency-Key
  API->>DB: insert run, key is UNIQUE
  alt same key seen before
    API-->>Cust: 202 with the first run_id, nothing new starts
  else new key
    API-->>Cust: 202 with run_id
    API->>WF: start run in the background
  end
  WF->>DB: validate: does the customer exist
  WF->>AI: investigate the message
  loop up to 6 tool calls and 20000 tokens
    AI->>OR: model call, gpt-4o-mini
    OR-->>AI: tool call or proposal
    AI->>DB: find_invoices or get_invoice for this customer only
  end
  AI-->>WF: proposal: invoice, lines, claim type, confidence
  WF->>DB: fact re-check: invoice, lines, quantities, dates, flags
  WF->>RT: proposal plus verified facts plus clock
  RT-->>WF: row, outcome, amount, source, checks
  WF->>DB: save checks and history row
  alt approve, row 13
    WF->>CS: credit with run_id as key, 3 attempts
    CS->>DB: book payment once per run
    WF->>DB: issue SGR number, state REFUNDED
  else reject
    WF->>DB: state REJECTED with rule source
  else review
    WF->>DB: state AWAITING_REVIEW, staff have 48 h
    Staff->>API: POST /refund-requests/run_id/decision with note
    API->>WF: resume from checkpoint
    opt staff chose credit
      WF->>CS: credit with run_id as key, 3 attempts
    end
  end
  WF->>AI: reply: AI drafts wording, code fills numbers
  WF->>DB: save reply
  Cust->>API: GET /refund-requests/run_id/customer
  API-->>Cust: status, SGR number, credit, reply
```

---

## 5. Reference tables

### 5a. Components

**Answer:** standard pieces, each picked for one job. Where no source exists, the table says so.

| Component | What it does | Why this one | Source |
|---|---|---|---|
| FastAPI ([app/main.py](../app/main.py)) | API and dashboard files | Python web framework with typed request models | config, no source |
| LangGraph ([app/workflow.py](../app/workflow.py)) | Workflow graph, checkpoints, human pause | Saved progress after each step and a built-in `interrupt()` for staff review | LangGraph docs: persistence / checkpointers; human-in-the-loop / interrupts (cited in [app/workflow.py](../app/workflow.py)) |
| LiteLLM ([app/ai.py](../app/ai.py)) | One gateway for every model call | Models come from config only, so they swap without code changes. It computes cost per call. | assessment brief C2, L1 to L3 (cited in [app/ai.py](../app/ai.py)) |
| OpenRouter | Hosts the OpenAI models | Both models offer tools and structured outputs on its model list | https://openrouter.ai/api/v1/models, checked 2026-12-08 ([app/config.py](../app/config.py)) |
| Postgres 16 (flexible server, Burstable B1ms) | Claims, history, checkpoints, payments | One store for app data and LangGraph checkpoints | learn.microsoft.com/cli/azure/postgres/flexible-server ([infra/deploy.sh](../infra/deploy.sh)) |
| Rule table ([app/nz_rules.py](../app/nz_rules.py)) | 14 rows, first match wins | Rules are ASSA ABLOY NZ's published terms, each row cites its source code | [docs/S1_ASSA_RETURNS_SOURCES.md](S1_ASSA_RETURNS_SOURCES.md) |
| Fake credit service ([app/credit_service.py](../app/credit_service.py)) | Stands in for finance; can be switched down | Idempotency key per run; retries with backoff and full jitter | Stripe-style idempotency keys; AWS Builders' Library, "Timeouts, retries and backoff with jitter" |
| Background worker ([app/worker.py](../app/worker.py)) | Resumes unfinished runs; expires reviews every 5 s | Runs inside the app, so no extra service | config, no source |
| Azure Container Apps | Runs the image, 0.25 vCPU, 0.5 GiB, 1 replica | Code-to-cloud quickstart path | learn.microsoft.com/azure/container-apps/quickstart-code-to-cloud |
| Entra sign-in (Container Apps auth) | Sign-in in front of the whole app | Platform injects the identity header; "External requests aren't allowed to set these headers" | learn.microsoft.com/azure/container-apps/authentication, .../authentication-entra |
| Key Vault | Holds db-url, openrouter-key, appinsights-conn, aad-secret | App reads secrets with its own managed identity, role "Key Vault Secrets User" only | learn.microsoft.com/azure/container-apps/manage-secrets, .../key-vault/general/rbac-guide |
| Container Registry (Basic) | Stores the image; admin password off | App pulls with its managed identity, role AcrPull | learn.microsoft.com/azure/container-apps/managed-identity-image-pull |
| Application Insights + Log Analytics | Log store, 30-day retention | Azure Monitor OpenTelemetry distro sends the app's log events | learn.microsoft.com/azure/azure-monitor/app/opentelemetry-enable?tabs=python |
| GitHub Actions ([.github/workflows/tests.yml](../.github/workflows/tests.yml)) | Runs all tests on every push, Postgres 16 service, stub AI | No key and no cost in CI | GitHub docs: "Building and testing Python", "Creating PostgreSQL service containers" |

### 5b. Models per task

**Answer:** the cheap model does the work, the strong model only judges the eval. Set in [app/config.py](../app/config.py), switched by `MODEL_SET`.

| Task | `optimized` (default) | `baseline` | Used where |
|---|---|---|---|
| investigate | openrouter/openai/gpt-4o-mini | openrouter/openai/gpt-4o | [app/investigator.py](../app/investigator.py) |
| reply | openrouter/openai/gpt-4o-mini | openrouter/openai/gpt-4o | [app/replies.py](../app/replies.py) |
| judge (eval only) | openrouter/openai/gpt-4o | openrouter/openai/gpt-4o | [evals/judge.py](../evals/judge.py) |

Price per token, from OpenRouter's model list on 2026-12-08: gpt-4o-mini USD 0.15 / 0.60 per million (input / output), gpt-4o USD 2.50 / 10.00 per million. Every call: temperature 0, 10 s timeout, 3 attempts ([app/ai.py](../app/ai.py), [app/config.py](../app/config.py)). `AI_MODE=stub` uses LiteLLM mock answers on the same code path (tests, CI).

### 5c. Tools the AI can call

**Answer:** two read-only lookups, scoped to the customer of the run.

| Tool | Input | Returns | Guard |
|---|---|---|---|
| `find_invoices` | `product_text` | This customer's invoices whose product names contain the text | Customer id comes from the run, not the model |
| `get_invoice` | `invoice_id` | Dates and lines (line_id, product, quantity) of one of this customer's invoices | Another customer's invoice returns "no such invoice for this customer" |

Limits: 6 tool calls and 20,000 tokens per investigation, then abstain to a human (config, no source). Repeat calls with the same arguments get "You already have this result". Source: [app/investigator.py](../app/investigator.py), [app/config.py](../app/config.py).

### 5d. State stores

**Answer:** everything lives in one Postgres database. Nothing important is held only in memory.

| Table | Holds | Written by |
|---|---|---|
| `customers` | Customer id and name (synthetic) | seed, [app/db.py](../app/db.py) |
| `invoices` | Order date, delivery date, credited flag | seed |
| `invoice_lines` | Product, brand, family, quantity, unit price, made-to-order and clearance flags | seed |
| `runs` | One row per claim: state, outcome row and source, amounts, SGR number, AI summary, reply, staff decision and note, rule checks. `idempotency_key` is UNIQUE. | API, workflow, worker |
| `run_history` | One row per step: time, step, reason, rule row, source code | `db.record_step` |
| `ai_calls` | One row per model attempt: task, model, retries, ok, tokens, latency, cost, error | [app/ai.py](../app/ai.py) |
| `payments` | The fake credit service's ledger; `run_id` UNIQUE, so one credit per run | [app/credit_service.py](../app/credit_service.py) |
| `claim_lines` | Invoice lines a claim covers, written after code verified them | `decide` node |
| `sgr_numbers` (sequence) | SGR number counter, format `SGR-000001` (format: config, no source) | `db.issue_sgr` |
| `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` | LangGraph saved state per run (thread id = run id) | LangGraph `PostgresSaver`, [app/workflow.py](../app/workflow.py) |

### 5e. Observability

**Answer:** every event is one JSON line carrying the run id, so one claim can be followed end to end.

| What | Where | How to read it |
|---|---|---|
| JSON log lines: `run_created`, `step`, `ai_call`, errors, each with `run_id` | stdout, [app/logs.py](../app/logs.py) | Locally: filter the output by the run id |
| Same events in Azure | Application Insights `traces` table | `traces \| where customDimensions.run_id == "<run id>"` ([app/logs.py](../app/logs.py), [infra/deploy.sh](../infra/deploy.sh)) |
| Step history with rule row and source | `run_history` table | `GET /refund-requests/{run_id}` (staff sign-in) |
| AI usage and cost per run | `ai_calls` table | `ai_usage` in the same status response |
| Rule checks made for the decision | `runs.checks` | Same status response; staff dashboard |
| All staff decisions | `runs` | `GET /staff/decisions.md` (staff sign-in) |

---

## 6. Key design decisions

**Answer:** keep the AI on a short leash, and make every step survive a crash.

1. **Workflow, not a free agent.** Code picks every next step; the AI only acts inside `investigate` and `reply`. Trade-off: fewer paths the AI can explore, in exchange for predictable routing.
2. **AI proposes, code decides.** The rule table, amounts, SGR numbers and credits are code ([app/nz_rules.py](../app/nz_rules.py)); AI doubt can only send a case to staff (row 1). Trade-off: unclear claims cost staff time instead of being auto-decided.
3. **Postgres checkpoints for resume.** LangGraph saves after every node with `durability="sync"`, so a restart carries on (LangGraph docs: persistence). Trade-off: one database write per step.
4. **Idempotency at two points.** Submit key is UNIQUE in `runs`; the credit is keyed by run id in `payments` (Stripe-style idempotency keys). Trade-off: clients must send an Idempotency-Key header.
5. **No numbers from the AI in replies.** The model writes wording; code fills amount, SGR number and invoice; rejections use code templates only ([app/replies.py](../app/replies.py)). Trade-off: replies are less varied.
6. **Single replica for now.** The worker thread lives in the app, so two copies would both resume and expire runs ([app/worker.py](../app/worker.py), [infra/deploy.sh](../infra/deploy.sh) step 8). Trade-off: no horizontal scaling until the worker moves out (config, no source).
7. **Cheap model by default.** gpt-4o-mini for investigate and reply, gpt-4o only for the eval judge; both sets run on the same cases ([docs/eval/COST_COMPARISON.md](eval/COST_COMPARISON.md)). Trade-off: a smaller model needs tighter prompts and guards.
