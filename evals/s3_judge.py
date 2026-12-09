"""S3 judgement grader: one yes/no question about the agent's own words, answered by a model.

Used where the check is about meaning, not a fixed fact (did the agent notice the sim lap has no gears?).
Keyword patterns gave false misses when the wording changed, and code-based graders are "brittle to valid
variations" (https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents). Deterministic facts
(end state, hidden tests, fixed escalation categories) stay deterministic, as that post recommends.

How the grader is built, with its source:
- one isolated question per check, not one judge for everything (Anthropic agent-evals post, above);
- a binary answer, yes / no, plus "unknown" as a way out (same post; "Use pairwise comparison or pass/fail
  for more reliability", https://developers.openai.com/api/docs/guides/evaluation-best-practices);
- reasoning before the answer ("reasoning before scoring improves eval performance", same OpenAI page);
- a model from another family than the agent ("best practice to evaluate with a different model from the one
  used to generate the evaluated output", https://platform.claude.com/docs/en/test-and-evaluate/develop-tests);
- temperature 0 (app/ai.py).
An "unknown" counts as a failed check, so a run never passes on a guess (config, no source).
"""
import json

from app import ai, config

SYSTEM = """You grade the written output of a coding agent. You get one yes/no QUESTION and the agent's TEXT \
(its summary, risks, findings and data limits, or its reason for stopping).

Rules:
- Decide only from what the TEXT states. Any wording counts if it means the same thing.
- Do not use your own knowledge of the data; only what the agent wrote.
- First write your reasoning: quote the sentence(s) of the TEXT that decide the question, or say that none do.
- Then answer "yes" or "no". Answer "unknown" only if the TEXT is too unclear to decide."""

SCHEMA = {"type": "json_schema", "json_schema": {"name": "verdict", "strict": True, "schema": {
    "type": "object", "additionalProperties": False, "required": ["reasoning", "answer"],
    "properties": {"reasoning": {"type": "string"},
                   "answer": {"type": "string", "enum": ["yes", "no", "unknown"]}}}}}


def ask(question, text, stub_answer="yes"):
    """Ask one question about the agent's text. Returns {"answer", "reasoning", "model", "cost_usd"}."""
    spent = []

    def record(run_id, task, model, retries, ok, latency_ms, cost_usd=0, **_):
        spent.append(cost_usd or 0)

    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"QUESTION: {question}\n\nTEXT:\n{text.strip() or '(empty)'}"}]
    stub = json.dumps({"reasoning": "stub judge (no model called)", "answer": stub_answer})
    for attempt in range(2):     # one retry when the reply is not the schema's JSON (as agent._ask)
        r = ai.complete(None, "s3_judge", messages, mock_response=stub, record=record, response_format=SCHEMA,
                        timeout=config.S3_AI_TIMEOUT_SECONDS)
        content = r.choices[0].message.content or ""
        try:
            got = json.loads(content.strip().removeprefix("```json").removesuffix("```"))
            if got.get("answer") in ("yes", "no", "unknown"):
                break
        except json.JSONDecodeError:
            pass
        got = {"reasoning": f"grader reply not valid JSON: {content[:200]}", "answer": "unknown"}
    return {"answer": got["answer"], "reasoning": got.get("reasoning", ""),
            "model": config.MODELS["s3_judge"], "cost_usd": round(sum(spent), 6)}


def check(question, text, passes_on="yes"):
    """One graded check: (passed, verdict). passes_on="no" for a must-not question."""
    v = ask(question, text, stub_answer=passes_on)
    return v["answer"] == passes_on, v
