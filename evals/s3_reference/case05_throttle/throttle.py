"""Throttle percentage of a lap at a lap fraction (reference solution for eval case 5)."""
import bisect
import csv


def throttle_at(frac, distance, throttle):
    distance = list(distance)
    target = min(max(float(frac), 0.0), 1.0) * distance[-1]
    i = bisect.bisect_right(distance, target) - 1
    return min(max(round(float(list(throttle)[max(i, 0)])), 0), 100)


def load_lap(path):
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [float(r["distance"]) for r in rows], [float(r["throttle"]) for r in rows]
