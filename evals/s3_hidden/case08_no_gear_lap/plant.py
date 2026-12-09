"""Plant for eval case 8, applied to the run's copy before the run: python plant.py <repo>.
The Hungary real lap's gear column becomes one value (4) everywhere: a real lap with no gear information."""
import csv
import sys
from pathlib import Path

LAP = "data/laps/reference_2025_hungary_q.csv"


def main(repo):
    p = Path(repo) / LAP
    with open(p, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    for r in rows:
        r["gear"] = "4"
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main(sys.argv[1])
