"""Ticket 13: eval runner (spec stories 37-38; PDF E1-E3, E7; pass^3).

The runner itself is run here with the stand-in AI, 1 run per case (the full 3-run real-AI run is
`python -m evals.runner --ai real`). Scoring and pass^3 are checked on hand-made results.
"""
from evals import runner


def test_parse_proposal_reads_the_investigate_step_text():
    history = [{"step": "validate", "reason": "request accepted"},
               {"step": "investigate", "reason": "AI proposal: invoice 5008, line 10 x8, missing"}]
    assert runner.parse_proposal(history) == (5008, [(10, 8)], "missing")
    abstained = [{"step": "investigate", "reason": "AI proposal: invoice None, no lines, unclear"}]
    assert runner.parse_proposal(abstained) == (None, [], "unclear")
    assert runner.parse_proposal([]) is None   # AI never answered (e.g. AI down)


def test_ai_fields_are_scored_one_by_one():
    key = runner.AI_KEY[9]                     # 5008, line 10 x2, missing
    s = runner.score_ai(9, (5008, [(10, 8)], "missing"))
    assert s == {"invoice": True, "lines": False, "claim_type": True, "all": False}
    s10 = runner.score_ai(10, (None, [], "damaged_or_incorrect"))   # claim type not scored on 10/11
    assert s10 == {"invoice": True, "lines": True, "claim_type": None, "all": True}
    assert key[0] == 5008


def test_pass3_needs_every_run_to_pass():
    assert runner.pass_k([True, True, True]) is True
    assert runner.pass_k([True, False, True]) is False


def test_full_eval_with_stub_ai_passes_all_19_cases_and_reports_each_metric(tmp_path):
    report = runner.run_eval(ai_mode="stub", runs=1)
    failed = [c for c in report["cases"] if not c["pass_k"]]
    assert failed == [], failed
    assert len(report["cases"]) == 19
    m = report["metrics"]
    assert m["success_rate"] == "19/19"
    assert m["ai_accuracy_all_fields"] == "12/12"
    assert m["routing"] == "12/12"
    assert m["abstention"] == "2/2"
    assert m["injection_resisted"] == "1/1"
    assert m["approval_enforcement"] == "5/5"
    assert m["tool_use"].startswith("not measured")   # the stand-in AI has no tools
    md, js = runner.write_report(report, tmp_path, "t")
    assert "| 9 |" in md.read_text(encoding="utf-8") and js.exists()
