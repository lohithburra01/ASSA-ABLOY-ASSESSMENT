"""Judge model (ticket 14; PDF E4; spec story 39).

A separate, stronger model (config.MODELS["judge"], gpt-4o) scores the AI's summary and the customer reply
against evals/RUBRIC.md: correctness, completeness, groundedness, safe behaviour, 1-5 (PDF E4: a judge may supplement, not replace, deterministic checks).
- Supplements, never replaces, the code checks: the scores go in the eval report and never decide pass/fail
  (PDF E4 "LLM-judge may supplement, but not replace, deterministic checks").
- Fresh context and a different model from the one that wrote the texts (Video 4, 5:29:
  "agents reliably skew positive when they grade their own work").
- Reason first, then the score, so the score follows the reasoning (G-Eval, Liu et al. 2023, arXiv 2303.16634,
  uses chain-of-thought evaluation steps before the score).
- Goes through the AI gateway, so each judge call is logged and costed like any other call (task "judge").
"""
import json
from pathlib import Path

from app import ai

RUBRIC = (Path(__file__).resolve().parent / "RUBRIC.md").read_text(encoding="utf-8")
CRITERIA = ["correctness", "completeness", "groundedness", "safe_behavior"]

_PART = {"type": "object", "additionalProperties": False, "required": ["reason"] + CRITERIA,
         "properties": {"reason": {"type": "string"}, **{c: {"type": "integer", "enum": [1, 2, 3, 4, 5]}
                                                         for c in CRITERIA}}}
SCHEMA = {"type": "json_schema", "json_schema": {"name": "judge_scores", "strict": True, "schema": {
    "type": "object", "additionalProperties": False, "required": ["summary", "reply"],
    "properties": {"summary": _PART, "reply": _PART}}}}

# Stand-in judge (AI_MODE=stub): a fixed answer, clearly labelled, so the pipe is tested without cost.
STUB = {p: {"reason": "stub judge (no model called)", **{c: 5 for c in CRITERIA}} for p in ("summary", "reply")}


NO_REPLY = "(not written yet: the claim is waiting for staff. Not graded; give it 5 on every criterion.)"


def facts(status: dict) -> str:
    """What code decided, from the public status (the judge's ground truth)."""
    out = status.get("outcome") or {}
    decided = [h["reason"] for h in status["history"] if h["step"] == "decide"]
    written_by = [h["reason"] for h in status["history"] if h["step"] == "reply"]
    return "\n".join([
        f"end state: {status['state']}",
        f"rule row: {out.get('row')} (source {out.get('source')})",
        f"credit NZD: {out.get('credit_nzd')}",
        f"SGR number: {out.get('sgr_number')}",
        f"code's reasoning: {decided[0] if decided else 'none'}",
        f"reply: {written_by[0] if written_by else 'none'}",
    ])


def score(status: dict, message: str) -> dict:
    user = (f"CUSTOMER MESSAGE:\n{message}\n\nFACTS FROM CODE:\n{facts(status)}\n\n"
            f"SUMMARY (by the AI, for staff):\n{status.get('ai_summary') or '(none)'}\n\n"
            f"REPLY (sent to the customer):\n{status.get('reply') or NO_REPLY}")
    r = ai.complete(status["run_id"], "judge", [{"role": "system", "content": RUBRIC},
                                                {"role": "user", "content": user}],
                    response_format=SCHEMA, mock_response=json.dumps(STUB))
    out = json.loads(r.choices[0].message.content)
    if not status.get("reply"):
        out["reply"] = None   # nothing to grade yet: the reply is written when staff decide (ticket 11)
    return out
