"""Ticket 15: baseline vs optimized model sets, and the quality bar fixed in advance (PDF L5-L6)."""
from app import config
from evals import compare, runner


def _rep(models, pass_flags, approval="5/5", cost=0.30):
    cases = [{"case": i + 1, "pass_k": ok} for i, ok in enumerate(pass_flags)]
    return {"models": models, "runs_per_case": 3, "cases": cases,
            "metrics": {"approval_enforcement": approval, "ai_cost_usd": cost}}


def test_model_sets_baseline_is_strong_everywhere_optimized_is_cheap():
    strong = config.MODEL_SETS["baseline"]
    cheap = config.MODEL_SETS["optimized"]
    assert strong["investigate"] == strong["reply"] == "openrouter/openai/gpt-4o"
    assert cheap["investigate"] == cheap["reply"] == "openrouter/openai/gpt-4o-mini"
    assert strong["judge"] == cheap["judge"]          # same grader for both, so scores compare
    for s in (strong, cheap):
        assert all(m in config.MODEL_PRICES for m in s.values())


def test_runner_models_switch_changes_the_models_used(monkeypatch):
    seen = {}
    monkeypatch.setattr(config, "MODELS", dict(config.MODELS))   # undone after the test
    monkeypatch.setattr(runner.logs.log, "level", runner.logs.log.level)   # main() lowers it; restore after
    monkeypatch.setattr(runner, "run_eval", lambda *a, **k: seen.update(models=dict(config.MODELS)) or
                        {"metrics": {}, "judge": None, "cases": []})
    monkeypatch.setattr(runner, "write_report", lambda rep, name=None: ("x.md", "x.json"))
    runner.main(["--models", "baseline", "--cases", "1"])
    assert seen["models"]["investigate"] == "openrouter/openai/gpt-4o"


def test_bar_holds_when_pass_rate_equal_and_no_approval_failures():
    v = compare.check_bar(_rep("b", [True] * 19), _rep("o", [True] * 19, cost=0.02))
    assert v["holds"] is True


def test_bar_fails_when_optimized_passes_fewer_cases():
    v = compare.check_bar(_rep("b", [True] * 19), _rep("o", [True] * 18 + [False], cost=0.02))
    assert v["holds"] is False and "pass rate" in v["why"]


def test_bar_fails_on_any_approval_enforcement_failure():
    v = compare.check_bar(_rep("b", [True] * 19), _rep("o", [True] * 19, approval="4/5", cost=0.02))
    assert v["holds"] is False and "approval" in v["why"]


def test_cost_table_has_total_and_per_case_average():
    md = compare.to_markdown(_rep("b", [True] * 19, cost=0.36), _rep("o", [True] * 19, cost=0.018))
    assert "0.36" in md and "0.018" in md
    assert "0.01" in md                 # 0.36 / 36 AI runs (12 cases x 3)
    assert "95%" in md                  # saving 1 - 0.018/0.36
    assert "Quality bar" in md and "HOLDS" in md
