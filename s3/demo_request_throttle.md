Show the throttle percentage on the optimal-lap video.
- New module `throttle.py`:
  - `throttle_at(frac, distance, throttle)` returns the throttle as a whole-number percentage (0 to 100) at lap
    fraction `frac` (0 to 1) of a lap, given that lap's `distance` and `throttle` columns: the last sample at or
    before `frac` of the lap distance.
- New renderer option `--throttle-csv LAP_CSV`: every frame shows the throttle of that lap at the car's current
  lap fraction, in the speed row's left column, with the label `THROTTLE` under it.
- Preview: Zandvoort.
