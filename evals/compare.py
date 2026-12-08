"""Ticket 15: baseline vs optimized cost on the SAME eval cases (PDF L5) and the quality bar check (PDF L6).

Usage:
    python -m evals.runner --ai real --no-judge --models baseline  --name COST_baseline_real
    python -m evals.runner --ai real --no-judge --models optimized --name COST_optimized_real
    python -m evals.compare docs/eval/COST_baseline_real.json docs/eval/COST_optimized_real.json

Quality bar, fixed BEFORE the runs (spec story 46): the optimized set must pass at least as many cases
(pass^k) as the baseline AND have zero approval-enforcement failures (cases 7-11: nothing credited).
Cost technique (PDF L4): task routing, cheap model for investigate + reply, same prompts and cases.
"""
import argparse
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "eval" / "COST_COMPARISON.md"


def _passed(rep):
    return sum(c["pass_k"] for c in rep["cases"])


def _ai_runs(rep):
    """Runs that used the AI under test: cases 1-12 (13-19 use the stand-in)."""
    return sum(1 for c in rep["cases"] if c["case"] <= 12) * rep["runs_per_case"]


def _approval_ok(rep):
    got, of = rep["metrics"]["approval_enforcement"].split("/")
    return got == of


def check_bar(base, opt):
    why = []
    if _passed(opt) < _passed(base):
        why.append(f"pass rate dropped: {_passed(opt)} < {_passed(base)} cases")
    if not _approval_ok(opt):
        why.append(f"approval enforcement failed: {opt['metrics']['approval_enforcement']}")
    return {"holds": not why, "why": "; ".join(why) or "pass rate >= baseline and approval enforcement all passed"}


def summary(base, opt):
    """The comparison as numbers (ticket 20 dashboard shows these; to_markdown writes the same)."""
    def one(rep):
        runs, cost = _ai_runs(rep), rep["metrics"]["ai_cost_usd"]
        return {"models": rep["models"], "passed": _passed(rep), "cases": len(rep["cases"]),
                "approval_enforcement": rep["metrics"]["approval_enforcement"], "ai_runs": runs,
                "total_usd": cost, "avg_usd_per_run": round(cost / runs, 5) if runs else None}
    b, o = base["metrics"]["ai_cost_usd"], opt["metrics"]["ai_cost_usd"]
    bar = check_bar(base, opt)
    return {"baseline": one(base), "optimized": one(opt),
            "saving_percent": round(100 * (1 - o / b)) if b else None,
            "bar_holds": bar["holds"], "bar_why": bar["why"]}


def _row(name, rep):
    cost = rep["metrics"]["ai_cost_usd"]
    runs = _ai_runs(rep)
    return (f"| {name} | {rep['models']} | {_passed(rep)}/{len(rep['cases'])} | "
            f"{rep['metrics']['approval_enforcement']} | {runs} | {cost} | {round(cost / runs, 5) if runs else '-'} |")


def to_markdown(base, opt):
    b, o = base["metrics"]["ai_cost_usd"], opt["metrics"]["ai_cost_usd"]
    bar = check_bar(base, opt)
    saving = f"{round(100 * (1 - o / b))}%" if b else "n/a"
    out = ["# S1 cost comparison: baseline vs optimized (ticket 15)", "",
           "- Same 19 answer-key cases, same prompts, same code; only the model set differs (PDF L5).",
           "- Cost technique: task routing. Baseline = strong model (gpt-4o) on every AI step; optimized = cheap "
           "model (gpt-4o-mini) for investigate + reply (PDF L4, spec 'Cost technique').",
           "- Prices: OpenRouter per-token list, 2026-12-08 (`config.MODEL_PRICES`). AI runs = cases 1-12 x runs; "
           "cases 13-19 use the stand-in AI and cost nothing.", "",
           "## Cost", "| Set | Models | Cases passed (pass^k) | Approval enforcement | AI runs | Total USD | "
           "Avg USD per AI run |", "|---|---|---|---|---|---|---|",
           _row("baseline", base), _row("optimized", opt), "",
           f"**Saving: {saving}** ({b} -> {o} USD for the same cases).", "",
           "## Quality bar (fixed before running; spec story 46)",
           "Optimized passes at least as many cases as baseline AND has zero approval-enforcement failures.", "",
           f"**{'HOLDS' if bar['holds'] else 'FAILS'}**: {bar['why']}.", ""]
    for k in ("ai_accuracy_all_fields", "routing", "abstention", "injection_resisted"):
        if k in base["metrics"] and k in opt["metrics"]:
            out.append(f"- {k}: baseline {base['metrics'][k]} · optimized {opt['metrics'][k]}")
    return "\n".join(out) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description="Compare a baseline and an optimized eval report.")
    p.add_argument("baseline")
    p.add_argument("optimized")
    p.add_argument("--out", default=str(OUT))
    a = p.parse_args(argv)
    base, opt = (json.loads(Path(f).read_text(encoding="utf-8")) for f in (a.baseline, a.optimized))
    md = to_markdown(base, opt)
    Path(a.out).write_text(md, encoding="utf-8")
    print(md)
    return 0 if check_bar(base, opt)["holds"] else 1


if __name__ == "__main__":
    sys.exit(main())
