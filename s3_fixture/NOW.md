# NOW: micro-repo state (the agent updates this at wrap-up)

## What this is
A small copy of the F1 repo's optimal-lap renderer (`OPTIMAL LAP SCRIPTS/raceline_video.py`, unchanged)
with cached data for four tracks. No Blender, landmarks, jets, fence or network. House rules: `rules/`.

## How to run
- Tests (regression set): `python -m pytest -q` (19 pass).
- Lint (coding standard): `python -m ruff check .` (config in `pyproject.toml`).
- 1-second preview (Zandvoort; arguments from `data/tracks.json`):
  `python raceline_video.py --outline data/tracks/dutch_grand_prix_outline.json --raceline data/tracks/dutch_grand_prix_raceline.json --telemetry-csv data/laps/zandvoort_2026_synthetic.csv --elevation-json data/tracks/dutch_grand_prix_elevation.json --track-name "Dutch Grand Prix" --zoom 30 --max-seconds 1 --out preview.mp4`
  Measured 2026-12-08: 2.8 s, exit 0, 30 frames.

## Data facts (measured 2026-12-08, every row of every file)
| Lap file | Rows | Gears present | Lap time (s) |
|---|---|---|---|
| zandvoort_2026_synthetic.csv (sim) | 2141 | 0 only | 71.31 |
| spa_2026_synthetic.csv (sim) | 3059 | 0 only | 101.91 |
| hungary_2026_synthetic.csv (sim) | 2292 | 0 only | 76.36 |
| sao_paulo_2026_synthetic.csv (sim) | 2124 | 0 only | 70.74 |
| reference_2025_zandvoort_q.csv (real) | 263 | 3-8 | 68.60 |
| reference_2025_spa_q.csv (real) | 375 | 2-8 | 100.76 |
| reference_2025_hungary_q.csv (real) | 290 | 3-8 | 75.04 |
| reference_2025_brazil_q.csv (real) | 274 | 3-8 | 69.80 |

- **The sim does not model gears: its `gear` column is always 0.** Any gear-change feature can only use
  the real lap. Do not draw sim gears.
- Sim columns: `frame,time_s,distance,speed,throttle,brake,gear,rpm,soc_pct,mode,power_kw`.
- Real columns: `frame,time_s,distance,speed,throttle,brake,gear,rpm,ers_deploy`.
- Real laps are low-rate (~4 Hz); sim laps are ~30 Hz.
- Brazil runs anticlockwise. Its raceline in `data/tracks/` is already in the real orientation and is
  drawn on the normal outline (F1 repo `make_sao_paulo_2026_lap.bat` lines 8-9, 36-37).

## Renderer: what works here
- `--telemetry-csv` takes the **sim** lap (`data/laps/*_2026_synthetic.csv`). The docstring's "VER's real
  telemetry" is older wording from the F1 repo.
- Always pass `--raceline`. Without it the renderer computes a line with `trajectory_planning_helpers`,
  which is not installed here.
- Not available here (their modules stay in the F1 repo): `--fence`, `--export-camera`,
  `--landmark-frames`, `--flights`. Do not use or remove them.
- Rules for changes: `rules/HOUSE_RULES.md`.

## Lint baseline (untouched renderer, 2026-12-08)
`ruff check .` = 14 findings, all in `raceline_video.py` (13 x E701/E702 one-line statements, 1 x I001
import order). Tests are clean. A change must not add new findings.

## Known limits
- `load_font` looks for the Formula1 font on the author's PC, then Windows Arial, then PIL's default
  font. Elsewhere the default font is used. Local files only, no network.

## History
- 2026-12-08: micro-repo created from the F1 repo (F1 repo commit a881123).
