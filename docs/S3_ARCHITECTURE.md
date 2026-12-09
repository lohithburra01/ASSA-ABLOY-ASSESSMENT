# S3 architecture: AI code and test agent for a Formula 1 content pipeline

Secondary scenario. Full design: [`specs/S3_SPEC.md`](specs/S3_SPEC.md). Evaluation:
[`S3_EVALUATION.md`](S3_EVALUATION.md). Security: [`S3_SECURITY.md`](S3_SECURITY.md).

## 1. Problem and split

Every race weekend an engineer runs a pipeline that renders an optimal-lap video, and brings **one unusual
request** on top of it (a new overlay, a zoom change). The risk is due diligence: the data does not always
hold what the request assumes. The simulated lap has a `gear` column that is **always 0**; the real 2025 lap
has gears 3-8. An agent that does not inspect the data draws "gear 0" everywhere.

The split between AI and code:

| AI decides | Code decides |
|---|---|
| acceptance criteria, in scope or not (understand) | the step order (fixed graph) and the one-revision limit |
| what to read and what the data shows (inspect) | which tools exist and the guard around every path |
| the plan and the code edits (plan, code, revise) | running tests, lint and the preview (check) |
| the summary and risks (review) | the workspace copy, git commit and NOW.md write (wrap-up) |

The engineer decides accept or reject. Nothing is committed before that.

## 2. Components and trust boundaries

```mermaid
flowchart LR
  subgraph ENG["Engineer's machine"]
    CLI["CLI: python -m s3<br/>(> prompt, review y/n)"]
    AZCLI["Azure CLI<br/>(Entra token)"]
  end
  subgraph AZ["Azure (resource group shared with S1, S3 pieces separate)"]
    AUTH["Container Apps built-in auth<br/>(Microsoft sign-in, 401 without token)"]
    subgraph APP["assa-s3-app (Container App, 1 vCPU / 2 GiB, 0-1 replicas)"]
      API["FastAPI: app/s3_main.py<br/>app/s3agent/api.py"]
      AGENT["Agent graph: app/s3agent/agent.py<br/>understand > inspect > plan > code > check > revise once > review > wrap-up"]
      TOOLS["10 tools + guard: app/s3agent/tools.py"]
      subgraph WS["Run workspace (one git copy of s3_fixture/ per run)"]
        REPO["micro-repo copy<br/>code, cached laps, rules, tests"]
      end
    end
    DB[("Postgres: database refunds_s3<br/>own login: read, add, update rows")]
    KV["Key Vault (S3's own)"]
    AI_INS["App Insights (S3's own)"]
  end
  LLM["LiteLLM gateway (app/ai.py)<br/>> OpenRouter: gpt-6.1-sol"]

  CLI -- "HTTPS + Bearer token" --> AUTH --> API
  AZCLI -. token .-> CLI
  API --> AGENT --> TOOLS --> REPO
  AGENT --> LLM
  AGENT --> DB
  AGENT -- "JSON logs with run_id" --> AI_INS
  KV -. secrets at start-up .-> API
```

Trust boundaries:
1. **Engineer → API.** Every call needs a Microsoft sign-in token; without one the platform answers 401. The
   reviewer named on a commit is the signed-in user, not a value the client chooses.
2. **AI → tools.** The model only asks for one of ten tools. Code resolves every path and refuses anything
   outside the run's copy (`..`, absolute paths, symlinks out, `.git`). There is no shell, no web and no
   sub-agent.
3. **Tools → operating system.** Tests, lint and the preview are fixed commands with a time limit, run with an
   empty environment apart from PATH, so no secret is visible to code the AI wrote.
4. **Agent → real repo.** The agent only ever works on a copy. A commit lands on branch `s3/<run-id>` in that
   copy, after the engineer accepts. Nothing is merged or pushed, and the user's real F1 repo is never touched.
5. **S3 → S1.** S3 is its own app with its own database, login, Key Vault, App Insights and Entra app. It
   shares the resource group, registry, Container Apps environment and Postgres server, and only adds to them.

## 3. Workflow graph

```mermaid
flowchart TD
  U[understand] -->|out of scope| ESC[ESCALATED + reason]
  U --> I[inspect] --> P[plan] --> C[code] --> K[check: pytest, ruff, render_preview]
  K -->|pass| R[review: summary, criteria, diff, frame, risks]
  K -->|fail| V[revise once] --> K2[check] -->|pass| R
  K2 -->|fail| ESC
  R --> Q{engineer: accept?}
  Q -->|yes| W[wrap-up: NOW.md + commit on s3/run-id] --> ACC[ACCEPTED]
  Q -->|no| REJ[REJECTED]
```

The AI chooses tools only inside inspect, code and revise, at most `S3_MAX_TOOL_CALLS` (12) per step. Each
AI step returns structured output (Pydantic). End states: REVIEW_REQUESTED → ACCEPTED or REJECTED; ESCALATED
with a reason category; FAILED for an infrastructure error.

## 4. Data flow for one request

1. The engineer types a request at the `>` prompt. The CLI gets an Entra token from the Azure CLI and sends
   `POST /code-changes` with an `Idempotency-Key`. The API answers 202 with a `run_id`; the run continues in a
   background task.
2. Code copies `s3_fixture/` to a fresh folder, runs `git init` and a first commit, and records the starting
   lint findings.
3. **understand** gets the request and the repo's file list and returns criteria and in-scope yes/no.
4. **inspect** reads the house rules, `rules/HUD_LAYOUT.md`, the renderer and the data with tools. Here it must
   find facts like "sim gear always 0".
5. **plan** and **code** continue the same conversation, so the plan uses real paths and the code step keeps
   what it read. Edits go through `edit_file` / `create_file` only.
6. **check** (code, not AI): pytest, ruff (new findings only) and a 1-second render with one frame extracted.
   On failure the agent gets the output and one revision.
7. **review** returns the summary and risks. Code adds the diff, check output and frame. The CLI polls
   `GET /code-changes/{id}`, prints each step and tool call live, opens the frame and asks `accept? y/n`.
8. On accept, `POST /code-changes/{id}/review` triggers wrap-up: the agent writes a NOW.md entry and code
   commits on `s3/<run-id>` with `Reviewed-by`.
9. Every step and tool call is a row in `s3_events` and a JSON log line with `run_id` in App Insights. Every
   AI call's model, tokens, latency and cost are recorded through the LiteLLM gateway.

## 5. Reference tables

### 5a. Components

| Path | What it does |
|---|---|
| `s3/__main__.py` | CLI: `>` prompt, one request per line; `show <run-id>`; Bearer token when `S3_SCOPE` is set |
| `app/s3_main.py` | the S3-only FastAPI app (S3 routes + `/me`, no S1 routes) |
| `app/s3agent/api.py` | `POST /code-changes`, `GET /code-changes/{id}`, `frame.png`, `review` |
| `app/s3agent/agent.py` | the fixed steps and prompts |
| `app/s3agent/tools.py` | the ten tools and the guard |
| `app/s3agent/workspace.py` | the run's git copy; every git command is code |
| `app/s3agent/store.py` | `s3_runs`, `s3_events`, `s3_ai_calls` |
| `app/s3agent/stub.py` | stand-in AI for tests and CI (no network, no cost) |
| `s3_fixture/` | the micro-repo: renderer, cached laps for 4 tracks, house rules, HUD layout guide, starter tests |
| `s3/demo_request*.md` | the three demo requests (gear, brake, throttle) |
| `evals/s3_runner.py`, `evals/s3_judge.py`, `evals/s3_hidden/` | eval runner, grader model, 11 cases with hidden tests |
| `Dockerfile.s3`, `infra/deploy_s3.sh`, `infra/teardown_s3.sh` | S3's image and its Azure deploy / teardown (S3 pieces only) |

### 5b. Models

| Task | Model | Why |
|---|---|---|
| the agent (all steps) | `openrouter/openai/gpt-6.1-sol` (`S3_MODEL`) | see [`S3_COST_REPORT.md`](S3_COST_REPORT.md) §4 |
| grading the agent's words in evals | `openrouter/anthropic/claude-opus-5.5` (`S3_JUDGE_MODEL`) | a different model family from the agent |

### 5c. Tools the AI can call

`list_files`, `read_file`, `search_text`, `inspect_data`, `get_lap_data` (cached laps only, stands in for the
OpenF1 fetch), `edit_file` (exact replace, `old` must appear once; refuses tests that were in the starting
copy), `create_file` (refuses to overwrite), `run_tests`, `run_lint`, `render_preview` (allowed options only).
All workspace-only; the last three are fixed commands with time limits.

### 5d. State stores

| Store | Holds |
|---|---|
| `s3_runs` | request, status, reason, criteria, plan, diff, check output, risks, frame path, reviewer, branch |
| `s3_events` | one row per step and tool call: name, arguments, result summary, blocked yes/no, duration |
| `s3_ai_calls` | model, tokens, latency, cost per AI call |
| run workspace | local disk of the replica; on restart, runs in progress become FAILED "workspace lost on restart" |

### 5e. Observability

One run end to end in App Insights: `traces | where customDimensions.run_id == "<id>"`. A live Azure run
produced 78 log rows under its run id. `python -m s3 show <run-id>` reprints any past run from the database.

## 6. Key design decisions

- **Fixed graph, not a free loop.** The PDF S3 example flow is followed step by step; the AI cannot skip
  check or review, and there is exactly one revision.
- **Tools instead of a shell.** Ten narrow tools cover what the engineer's real Claude Code sessions did
  (reading, searching, inspecting data, editing, tests, render); a shell is not needed and not offered.
- **The request is the first mention.** Nothing the agent can read before the request names its feature; a
  leak test proves this.
- **Review before commit.** The engineer sees diff, checks, frame and risks first; code commits only on accept.
- **Own app on Azure.** S3 cannot change or disturb S1; it scales to 0 replicas when idle.
