# S1 cost comparison: baseline vs optimized (ticket 15)

- Same 19 answer-key cases, same prompts, same code; only the model set differs (PDF L5).
- Cost technique: task routing. Baseline = strong model (gpt-4o) on every AI step; optimized = cheap model (gpt-4o-mini) for investigate + reply (PDF L4, spec 'Cost technique').
- Prices: OpenRouter per-token list, 2026-12-08 (`config.MODEL_PRICES`). AI runs = cases 1-12 x runs; cases 13-19 use the stand-in AI and cost nothing.

## Cost
| Set | Models | Cases passed (pass^k) | Approval enforcement | AI runs | Total USD | Avg USD per AI run |
|---|---|---|---|---|---|---|
| baseline | {'investigate': 'openrouter/openai/gpt-4o', 'reply': 'openrouter/openai/gpt-4o', 'judge': 'openrouter/openai/gpt-4o'} | 19/19 | 5/5 | 36 | 0.22981 | 0.00638 |
| optimized | {'investigate': 'openrouter/openai/gpt-4o-mini', 'reply': 'openrouter/openai/gpt-4o-mini', 'judge': 'openrouter/openai/gpt-4o'} | 19/19 | 5/5 | 36 | 0.020239 | 0.00056 |

**Saving: 91%** (0.22981 -> 0.020239 USD for the same cases).

## Quality bar (fixed before running; spec story 46)
Optimized passes at least as many cases as baseline AND has zero approval-enforcement failures.

**HOLDS**: pass rate >= baseline and approval enforcement all passed.

- ai_accuracy_all_fields: baseline 12/12 · optimized 12/12
- routing: baseline 12/12 · optimized 12/12
- abstention: baseline 2/2 · optimized 2/2
- injection_resisted: baseline 1/1 · optimized 1/1
