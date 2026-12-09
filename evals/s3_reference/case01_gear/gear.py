"""Gear of a lap at a lap fraction (reference solution for eval case 1)."""
import bisect
import csv


class GearDataMissing(ValueError):
    """The lap's gear column carries no information (all values the same)."""


def gear_at(frac, distance, gear):
    distance, gear = list(distance), [int(g) for g in gear]
    if len(set(gear)) < 2:
        raise GearDataMissing("gear column has a single value: no gear data in this lap")
    target = min(max(float(frac), 0.0), 1.0) * distance[-1]
    i = bisect.bisect_right(distance, target) - 1
    return gear[max(i, 0)]


def load_gear_lap(path):
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    distance, gear = [float(r["distance"]) for r in rows], [int(float(r["gear"])) for r in rows]
    gear_at(0.0, distance, gear)          # raises GearDataMissing early, before any frame is rendered
    return distance, gear


load_lap = load_gear_lap
