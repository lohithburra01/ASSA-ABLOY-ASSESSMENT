Show the brake on the optimal-lap video.
- New module `brake.py`:
  - `brake_at(frac, distance, brake)` returns `True` when the brake is pressed (value above 0) and `False`
    otherwise, at lap fraction `frac` (0 to 1) of a lap, given that lap's `distance` and `brake` columns: the
    last sample at or before `frac` of the lap distance.
- New renderer option `--brake-csv LAP_CSV`: every frame shows the brake of that lap at the car's current lap
  fraction, as `ON` or `OFF`, in the speed row's right column, with the label `BRAKE` under it.
- Preview: Zandvoort.
