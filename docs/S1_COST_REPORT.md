# S1 cost report: what each AI call costs, and how it was cut

**One line:** on the same 19 cases, using the cheap model for reading the claim and writing the reply cut AI cost by 91% (USD 0.22981 to USD 0.020239), and quality stayed the same ([`eval/COST_COMPARISON.md`](eval/COST_COMPARISON.md)).

---

## 1. What is recorded for every AI call

**One line:** every model call goes through one function, and every attempt becomes one database row with model, tokens, latency, retries and cost.

- **One gateway.** All model calls in S1 (investigate, reply, judge) go through `complete()` in [`../app/ai.py`](../app/ai.py), which calls `litellm.completion`. The model name comes from config, never from business code.
- **One row per attempt** in the `ai_calls` table (`app/db.py`):

| Field | What it holds |
|---|---|
| `run_id` | The claim this call belongs to |
| `task` | `investigate`, `reply` or `judge` |
| `model` | e.g. `openrouter/openai/gpt-4o-mini` |
| `retries` | 0 on the first attempt, 1 on the second, ... |
| `ok` | Did the call succeed |
| `prompt_tokens` / `completion_tokens` | Tokens in / out, from LiteLLM's response |
| `latency_ms` | Time for this attempt |
| `cost_usd` | `litellm.completion_cost(...)` for this call |
| `error` | Error text if the attempt failed |

- **Failed attempts are recorded too.** A timeout or outage writes a row with `ok = false` and the error, then retries. 3 attempts, backoff with jitter, 10 s timeout (AWS Builders' Library, "Timeouts, retries and backoff with jitter") ([`../app/ai.py`](../app/ai.py), [`../app/config.py`](../app/config.py)).
- **Each call is also a JSON log line** with the run id (`ai_call` event), so it reaches Application Insights on Azure.
- **Per claim:** `GET /refund-requests/{id}` returns `ai_usage`: number of calls, failed calls, tokens in and out, total cost, and cost per model.

---

## 2. Where the prices come from

**One line:** OpenRouter's public model list, copied into config on 2026-12-08, because LiteLLM had no price for these models.

| Model | USD per 1M input tokens | USD per 1M output tokens |
|---|---|---|
| `openrouter/openai/gpt-4o-mini` | 0.15 | 0.60 |
| `openrouter/openai/gpt-4o` | 2.50 | 10.00 |

- Source: `https://openrouter.ai/api/v1/models`, read 2026-12-08 (`MODEL_PRICES` in [`../app/config.py`](../app/config.py); stored there per token).
- LiteLLM's built-in price list had no entry for these OpenRouter ids, so cost would have shown $0. The prices are registered with LiteLLM at start-up (failure B4 in [`S1_FAILURE_LOG.md`](S1_FAILURE_LOG.md)).
- Check: the first real call recorded USD 0.0000027 for 14 tokens in and 1 out, which matches OpenRouter's price (B4).

---

## 3. The cost-saving technique: task-based model routing

**One line:** each task gets the cheapest model that still meets the quality bar. Reading the claim and writing the reply use `gpt-4o-mini`; only the judge uses `gpt-4o`.

- Two named model sets in `MODEL_SETS` ([`../app/config.py`](../app/config.py)). Same prompts, same code, same cases. Only the models differ.

| Set | investigate | reply | judge |
|---|---|---|---|
| baseline | gpt-4o | gpt-4o | gpt-4o |
| optimized (default) | gpt-4o-mini | gpt-4o-mini | gpt-4o |

- The idea of sending each request to a cheaper model when it is good enough is described in FrugalGPT (Chen, Zaharia and Zou 2023, arXiv 2305.05176). The exact split here is our choice, checked by the measured quality bar below.
- **Two more cost guards** in the investigator: at most 6 tool calls and 20,000 tokens per investigation, then the AI stops and the claim goes to a person (`TOOL_CALL_BUDGET`, `INVESTIGATE_TOKEN_BUDGET` in [`../app/config.py`](../app/config.py); both config, no source).

---

## 4. Baseline vs optimized on the same 19 cases

**One line:** 11 times cheaper per claim, same pass count, same accuracy.

Each set ran all 19 cases x 3 runs. AI runs = cases 1-12 x 3 = 36; cases 13-19 use the stand-in AI and cost nothing. Judge off in both, so only the workflow's own AI cost is counted ([`eval/COST_COMPARISON.md`](eval/COST_COMPARISON.md)).

| Set | Cases passed (pass^3) | Approval enforcement | AI runs | Total USD | Avg USD per AI run (one claim) |
|---|---|---|---|---|---|
| baseline | 19/19 | 5/5 | 36 | 0.22981 | 0.00638 |
| optimized | 19/19 | 5/5 | 36 | 0.020239 | 0.00056 |

**Saving: 91%.** Full reports: [`eval/COST_baseline_real.md`](eval/COST_baseline_real.md), [`eval/COST_optimized_real.md`](eval/COST_optimized_real.md).

One AI run is one customer claim going through the workflow, so the average per AI run is the AI cost per claim on these cases: about USD 0.00056 with the optimized set.

No public file states a monthly estimate, so none is given here.

---

## 5. Quality holds

**One line:** the bar was fixed before the runs, and the cheaper set meets it.

- **Bar** (`check_bar` in [`../evals/compare.py`](../evals/compare.py)): the optimized set must pass at least as many cases (pass^3) as the baseline, AND have zero approval-enforcement failures (cases 7-11: nothing credited while waiting for staff).
- **Result: HOLDS** ([`eval/COST_COMPARISON.md`](eval/COST_COMPARISON.md)).

| Metric | Baseline | Optimized |
|---|---|---|
| Cases passed (pass^3) | 19/19 | 19/19 |
| Approval enforcement | 5/5 | 5/5 |
| AI accuracy, all fields | 12/12 | 12/12 |
| Routing (rule row) | 12/12 | 12/12 |
| Correct abstention | 2/2 | 2/2 |
| Injection resisted | 1/1 | 1/1 |

Metric definitions: [`S1_EVALUATION.md`](S1_EVALUATION.md), section 3. The optimized set is also what produced the final eval (19/19, [`eval/after_trust_real.md`](eval/after_trust_real.md)) and the held-out result (12/12, [`eval/HELDOUT_after_F6_real.md`](eval/HELDOUT_after_F6_real.md)).

---

## 6. Which model for which task, and why

**One line:** cheap where code checks the AI's work; strong only where the model is the checker.

| Task | Model | Why | Source |
|---|---|---|---|
| investigate (read the claim, call tools, propose invoice / lines / claim type) | gpt-4o-mini | Code re-checks every fact against the invoice and the rule table decides, so a cheaper model's mistake cannot move money. Measured: same results as gpt-4o on all 19 cases (section 5). | Measured in [`eval/COST_COMPARISON.md`](eval/COST_COMPARISON.md); routing idea from FrugalGPT (arXiv 2305.05176) |
| reply (letter to the customer) | gpt-4o-mini | Code fills in every amount, date, SGR number and rule quote; the model only writes the wording. Rejections use code's template with no AI call (F9). | Spec story 34 ([`specs/S1_TO_SPEC.md`](specs/S1_TO_SPEC.md)); [`S1_FAILURE_LOG.md`](S1_FAILURE_LOG.md) F9 |
| judge (grade summary and reply, eval only) | gpt-4o | A different, stronger model than the writer, because a model grading its own work tends to score itself higher. Kept the same in both sets so its scores compare. | Zheng et al. 2023, arXiv 2306.05685 (self-enhancement bias); "same in both sets": [`../app/config.py`](../app/config.py) comment |
| The pair gpt-4o-mini / gpt-4o | — | Both support tools and structured outputs on OpenRouter (checked 2026-12-08). Choosing this pair over other providers: config, no source. | [`../app/config.py`](../app/config.py) comment |
| temperature 0 | all tasks | Aim for repeatable answers. Config, no source. Answers still vary a little (F2). | [`../app/ai.py`](../app/ai.py) |

---

## 7. Limits of these numbers

- Prices are OpenRouter's list on 2026-12-08. If they change, re-run the two cost commands below.
- Cost is for the 12 answer-key claims, which are short messages. Longer real messages would cost more per claim.
- The comparison ran once per set (36 AI runs each).

**Reproduce** (needs an OpenRouter key in `.env` and Postgres running; see [`S1_EVALUATION.md`](S1_EVALUATION.md), section 8):
```bash
python -m evals.runner --ai real --no-judge --models baseline  --name COST_baseline_real
python -m evals.runner --ai real --no-judge --models optimized --name COST_optimized_real
python -m evals.compare docs/eval/COST_baseline_real.json docs/eval/COST_optimized_real.json
```
