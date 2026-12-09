"""Stub AI answers for S3 (AI_MODE=stub: tests and CI; no network, no cost).

A fixed script for the tracer bullet (ticket 02): it reads NOW.md and the renderer, adds the
`--lift-compare` option line, and passes the starter tests. These are canned answers, not the agent's work;
the real model replaces them in ticket 06 through the same gateway and tool loop.
"""

UNDERSTAND = {"criteria": ["raceline_video.py accepts --lift-compare REAL_CSV",
                           "the starter tests still pass"],
              "in_scope": True, "category": "", "reason": ""}

INSPECT_TURNS = [[("read_file", {"path": "NOW.md", "start": 1, "end": 60})]]
INSPECT = {"findings": ["renderer options are defined in main() with argparse"],
           "data_limits": ["inspect_data: the sim lap's gear column is always 0"]}

PLAN = {"steps": ["add the --lift-compare option to the renderer's argument parser"],
        "files": ["raceline_video.py"],
        "test_per_criterion": [{"criterion": "raceline_video.py accepts --lift-compare REAL_CSV",
                                "test": "starter tests"},
                               {"criterion": "the starter tests still pass", "test": "starter tests"}],
        "preview_track": "zandvoort", "preview_options": []}

_TAGLINE = '    ap.add_argument("--tagline", default=None, help="Optional 3rd title line under the track name")\n'
CODE_TURNS = [
    [("read_file", {"path": "raceline_video.py", "start": 1185, "end": 1195})],
    [("edit_file", {"path": "raceline_video.py", "old": _TAGLINE,
                    "new": _TAGLINE + '    ap.add_argument("--lift-compare", default=None, '
                                      'help="Real lap CSV for the lift / gear comparison")\n'})],
]

REVISE_TURNS = []        # the happy path never revises; tests swap in a script

REVIEW = {"summary": "Added the --lift-compare option to the renderer (stub run).",
          "risks": ["sim has no gear data (gear column always 0); gears can only come from the real lap"]}

WRAP_UP = {"now_entry": "Renderer has a `--lift-compare REAL_CSV` option (stub run). The sim has no gears; "
                        "gears come from the real lap only."}
