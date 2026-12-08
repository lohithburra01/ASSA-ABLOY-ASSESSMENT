"""Ticket 20: what the dashboard page needs once: customers and results.

Results are read from named, committed report files (spec story 26), so the screen and the reports never
disagree. The Docker image includes exactly these files (see .dockerignore / Dockerfile).
"""
import json
from pathlib import Path

from app import db
from evals import compare

EVAL_DIR = Path(__file__).resolve().parent.parent / "docs" / "eval"
REPORTS = {   # latest committed runs (NOW.md eval history)
    "eval": "after_F6_real",                 # 19 answer-key cases, pass^3, real AI
    "heldout": "HELDOUT_after_F6_real",      # 12 reworded cases, pass^3
    "judge": "with_judge_real_after_fixes",  # last run with the gpt-4o judge on
    "cost_baseline": "COST_baseline_real",
    "cost_optimized": "COST_optimized_real",
}


def _load(key):
    return json.loads((EVAL_DIR / f"{REPORTS[key]}.json").read_text(encoding="utf-8"))


def data():
    ev, ho, jd = _load("eval"), _load("heldout"), _load("judge")
    return {
        "customers": [{"id": cid, "name": name} for cid, name in db.CUSTOMERS.items()],
        "results": {
            "eval": {"file": REPORTS["eval"], "when": ev["when"], "models": ev["models"],
                     "runs_per_case": ev["runs_per_case"], "metrics": ev["metrics"]},
            "heldout": {"file": REPORTS["heldout"], "when": ho["when"], "metrics": ho["metrics"]},
            "judge": {"file": REPORTS["judge"], "when": jd["when"], "model": jd["judge_model"],
                      "scores": jd["judge"]},
            "cost": {"files": [REPORTS["cost_baseline"], REPORTS["cost_optimized"]],
                     **compare.summary(_load("cost_baseline"), _load("cost_optimized"))},
        },
    }
