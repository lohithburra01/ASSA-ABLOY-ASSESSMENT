"""Leak test (ticket 11): the engineer's request is the first time the agent hears about the demo feature.

Everything the agent can read before the request (a fresh run workspace, the harness prompts and the tool
descriptions) must not name the feature or hint at a place saved for it. Data files (CSV columns) are the
cached F1 data as it is and are not checked. The stub is a test double the real model never sees.
"""
import json
import re
import uuid
from pathlib import Path

from app.s3agent import tools, workspace

# Bare "shift" is left out: the renderer uses it for array shifts (raceline alignment), unrelated to the car.
FEATURE = re.compile(r"\b(gears?|upshifts?|downshifts?|gear-?shifts?|lift|lifts|lifting|brakes?|braking|throttle)\b",
                     re.IGNORECASE)
# NOW.md's column lists describe the data files as they are (spec: column lists stay).
COLUMN_LIST = re.compile(r"^- (Sim|Real) columns: `")
# The renderer's original power-mode colour entry (F1 repo code, a mode name for non-hybrid cars), this line only.
MODE_COLOUR_LINE = '"BRAKING":   (255, 80, 60),     # non-hybrid cars (GT3): braking zones'
PLACEHOLDER = re.compile(r"\b(reserved|placeholder|future)\b|free (slot|column|space|position)", re.IGNORECASE)


def _hits(name, text):
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if COLUMN_LIST.match(line) or (name == "raceline_video.py" and line.strip() == MODE_COLOUR_LINE):
            continue
        for rx in (FEATURE, PLACEHOLDER):
            m = rx.search(line)
            if m:
                out.append(f"{name}:{n}: {m.group(0)!r} in {line.strip()[:100]}")
    return out


def test_fresh_workspace_names_no_feature_and_no_saved_place():
    ws = workspace.create(f"leak-{uuid.uuid4().hex[:8]}")
    try:
        hits = []
        for p in sorted(ws.rglob("*")):
            if not p.is_file() or ".git" in p.parts or p.suffix == ".csv":
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            hits += _hits(p.relative_to(ws).as_posix(), text)
        assert hits == [], "\n".join(hits)
    finally:
        workspace.remove(ws)


def test_harness_prompts_and_tool_descriptions_name_no_feature():
    agent_src = (Path(__file__).resolve().parents[1] / "app" / "s3agent" / "agent.py").read_text(encoding="utf-8")
    hits = _hits("agent.py", agent_src) + _hits("tool specs", json.dumps(tools.SPECS, indent=1))
    assert hits == [], "\n".join(hits)
