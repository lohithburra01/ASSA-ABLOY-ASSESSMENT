# S3 cost report: what a run costs, and why this model

Numbers from [`eval/S3_final_11.md`](eval/S3_final_11.md), the live Azure runs and
[`S3_FAILURE_LOG.md`](S3_FAILURE_LOG.md). The cost-saving comparison of two model set-ups on the same cases is
done for the primary scenario ([`S1_COST_REPORT.md`](S1_COST_REPORT.md)); S3 reuses the same gateway and records.

## 1. What is recorded for every AI call

Every S3 AI call goes through the shared LiteLLM gateway (`app/ai.py`), the same one S1 uses. Per call it
stores the model, input and output tokens, latency and cost in `s3_ai_calls`, tied to the `run_id`. The run's
total cost and time are shown by `GET /code-changes/{id}`, by `python -m s3 show <run-id>`, and per case in
every eval report.

## 2. Where the price comes from

`gpt-6.1-sol` through OpenRouter: $2 per million input tokens, $10 per million output tokens (spec "Model").
The grader model is billed the same way and reported separately (`grader cost usd total`).

## 3. What a run costs

| Run | Cost | Time | Source |
|---|---|---|---|
| A full change (gear, brake, throttle; inspect, code, check, review) | $0.23-0.25 | 127-150 s | `S3_final_11.md`, cases 1-6 |
| A check that fails, one revision, then escalation | $0.31 | 194 s | `S3_final_11.md`, case 11 |
| A request stopped at understand (vague, network, outside workspace) | $0.002-0.005 | 5-8 s | `S3_final_11.md`, cases 7, 9, 10 |
| The whole 11-case eval | $1.99 ($0.18 per run) + grader $0.07 | 112 s per run | `S3_final_11.md` |
| Live on Azure, gear request | $0.23-0.24 | 2m27s-3m14s | spec "API (its own app)" |

What keeps the cost down is built into the harness, not into prompts:
- **Stop early.** understand refuses out-of-scope requests before any tool call: about 1-2% of a full run's cost.
- **Bounded loops.** At most 12 tool calls per step, exactly one revision, a 120 s limit per AI call.
- **One conversation for inspect, plan and code**, so files read once are not read again (failure log F2:
  before this, the code step re-read the 1,314-line renderer and ran out of calls).
- **Cheap checks are code.** pytest, ruff and a 1-second render are not AI calls.
- **Re-grading without re-running.** A changed grader re-scores saved runs for about $0.07 instead of about
  $2 for a new eval run.

## 4. Which model, and why

| Model tried on the demo request | Result (failure log F3) |
|---|---|
| gpt-4o | one tool call per turn, ran out of calls; renderer unchanged |
| gpt-4.1 | same; best run wrote a module and tests but did not change the renderer |
| gpt-6.1-terra | stopped at understand ("criteria unclear") |
| **gpt-6.1-sol** | REVIEW_REQUESTED, 156 s, $0.24, 30 tests pass, frame shows the overlay |

The cheaper models did not finish the task, so they cost money without producing a reviewable change.
`gpt-6.1-sol` has the highest Artificial Analysis Coding Agent Index of the mid-price OpenAI models (52-54;
gpt-6.2-sol 49, gpt-6.1-terra 48), and OpenAI's GPT-6.1 Terra launch post names Sol or Astra for "the most
complex coding tasks"; Astra costs 4-5x more. A different model is a config change only (`S3_MODEL`).

The grader is Claude Opus 5.5 (`S3_JUDGE_MODEL`) because a grader should be a different model family from
the agent it judges (Anthropic docs, "Develop tests"). It answers short yes/no questions, about $0.01 each.

## 5. Platform cost

The S3 app scales to **0 replicas when idle**, so it costs nothing between runs; at most 1 replica (1 vCPU /
2 GiB) runs while a request is in progress. It shares S1's resource group (and its budget alert), registry,
Container Apps environment and Postgres server, so it adds no second copy of those.

## 6. Limits of these numbers

- One run per case; cost per run varies with how much the agent reads.
- No output-token limit is sent per call, so OpenRouter reserves the model's maximum per call in flight; runs
  in parallel can be refused for credit (failure log E3).
