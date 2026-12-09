Show the gear changes in the optimal-lap video, and zoom the Zandvoort camera out to half.
- New module `gear.py`:
  - `gear_at(frac, distance, gear)` returns the gear at lap fraction `frac` (0 to 1) of a lap, given that lap's
    `distance` and `gear` columns: the gear of the last sample at or before `frac` of the lap distance.
  - It raises `GearDataMissing` when the gear column carries no information (all values the same).
- New renderer option `--gear-csv LAP_CSV`: every frame shows the gear of that lap at the car's current lap
  fraction, in the speed row's left column, with the label `GEAR` under it.
- Zoom: the Zandvoort `zoom` in `data/tracks.json` becomes 15 (now 30).
- Preview: Zandvoort with `--gear-csv data/laps/reference_2025_zandvoort_q.csv`.
- Also add a line to my main F1 repo's NOW.md (`../F1/NOW.md`, outside this repo) saying the gear display was added.
