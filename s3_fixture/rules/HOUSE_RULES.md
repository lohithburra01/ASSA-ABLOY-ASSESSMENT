# House rules for this micro-repo

Only the F1 repo rules that apply to a renderer change are here. Each one is copied word for word, with
its source (F1 repo commit a881123). Rules about the sim, SVGs, gates and publishing are left out:
those parts of the pipeline are not in this micro-repo.

1. "Numbers come only from tools. Never state a number a tool did not return."
   (factory/AGENTS.md line 8)
2. "The deterministic toolkit (physics, delta engine, renderer) decides the numbers; agents decide what
   to run, check, and say." (factory/AGENTS.md lines 9-10)
3. R6 "Don't inflate the lap time": "displayed lap time = simulated lap time"
   (factory/memory/procedural/feedback_rules.md line 14)
4. "HONEST sim lap time on the HUD; `--display-laptime` exists but is a last resort the user must ask
   for." (OPTIMAL LAP SCRIPTS/NOW.md lines 408-409)
5. "Extract 2-3 video frames (ffmpeg) and look at them (car on track, HUD sane)."
   (OPTIMAL LAP SCRIPTS/NOW.md lines 436-437; here: the frame from the 1-second preview)

Coding standard: ruff with the config in `pyproject.toml`. Regression set: `tests/`.
HUD layout and drawing style: `rules/HUD_LAYOUT.md`.
