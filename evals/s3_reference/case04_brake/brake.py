"""Brake state of a lap at a lap fraction (reference solution for eval case 4)."""
import bisect
import csv


def brake_at(frac, distance, brake):
    distance = list(distance)
    target = min(max(float(frac), 0.0), 1.0) * distance[-1]
    i = bisect.bisect_right(distance, target) - 1
    return float(list(brake)[max(i, 0)]) > 0


def load_lap(path):
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [float(r["distance"]) for r in rows], [float(r["brake"]) for r in rows]
