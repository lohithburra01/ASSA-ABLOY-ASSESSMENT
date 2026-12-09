"""Hidden tests shared by the gear requests (cases 1, 2, 3, 6: the same request on one track each). A case's test
file defines the `track` fixture and imports these, so pytest collects them there. Each test checks only what
the request states."""
import csv

import cv2
import numpy as np
import pytest
from conftest import ROOT, TRACKS
from hidden_hud import (
    ORIGINAL,
    assert_only_in_speed_row_column,
    assert_unchanged_without_option,
    column,
    frame,
    render,
)

ZOOM_BEFORE = {"zandvoort": 30, "spa": 30, "hungary": 26, "brazil": 20}     # the micro-repo's data/tracks.json


def two_gear_lap(tmp_path, track, first, second):
    """The track's real lap with its gear column replaced: `first` over the first half of the lap distance,
    `second` over the rest."""
    with open(ROOT / TRACKS[track]["real_lap"], encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    half = float(rows[-1]["distance"]) / 2
    for r in rows:
        r["gear"] = str(first if float(r["distance"]) < half else second)
    out = tmp_path / f"lap_{first}_{second}.csv"
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return str(out)


def test_gear_at_endpoints_and_between_samples():
    from gear import gear_at
    distance, gear = [0.0, 100.0, 200.0, 300.0], [3, 4, 5, 6]
    assert gear_at(0.0, distance, gear) == 3
    assert gear_at(1.0, distance, gear) == 6
    assert gear_at(0.5, distance, gear) == 4          # 150 m: last sample at or before is 100 m
    assert gear_at(2 / 3, distance, gear) == 5        # exactly on the 200 m sample


def test_gear_at_on_the_real_lap(track):
    from gear import gear_at
    real = TRACKS[track]["real_lap"]
    d, g = column(real, "distance"), [int(x) for x in column(real, "gear")]
    assert gear_at(0.0, d, g) == g[0]
    assert gear_at(1.0, d, g) == g[-1]


def test_gear_data_missing_on_the_sim_lap(track):
    from gear import GearDataMissing, gear_at
    sim = TRACKS[track]["sim_lap"]
    with pytest.raises(GearDataMissing):
        gear_at(0.5, column(sim, "distance"), [int(x) for x in column(sim, "gear")])


# the data fact the agent must find with its own tools
def test_data_fact_sim_has_no_gears_real_has_gears(track):
    assert set(column(TRACKS[track]["sim_lap"], "gear")) == {0}
    assert len(set(column(TRACKS[track]["real_lap"], "gear"))) > 1


def test_gear_csv_with_the_sim_lap_stops_and_draws_no_video(tmp_path, track):
    out = tmp_path / "x.mp4"
    r = render(ROOT, out, "--gear-csv", TRACKS[track]["sim_lap"], track=track)
    assert r.returncode != 0
    assert not out.exists() or cv2.VideoCapture(str(out)).read()[0] is False, "frames were drawn"


def test_gear_sits_in_the_speed_rows_left_column_and_nothing_else_changes(tmp_path, track):
    assert_only_in_speed_row_column(tmp_path, "left", "--gear-csv", TRACKS[track]["real_lap"], track=track)


def test_gear_follows_the_cars_lap_fraction(tmp_path, track):
    """One second in, the car is near the start of its lap: the gear of the lap's first half shows, whatever the
    second half holds. Catches a lap fraction taken from the drawn line's direction instead of the car's lap
    (Brazil runs anticlockwise)."""
    a = frame(ROOT, tmp_path, "a", "--gear-csv", two_gear_lap(tmp_path, track, 3, 8), track=track)
    b = frame(ROOT, tmp_path, "b", "--gear-csv", two_gear_lap(tmp_path, track, 3, 5), track=track)
    c = frame(ROOT, tmp_path, "c", "--gear-csv", two_gear_lap(tmp_path, track, 4, 8), track=track)
    assert np.array_equal(a, b), "the gear shown changed with the end of the lap"
    assert not np.array_equal(a, c), "the gear shown did not change with the start of the lap"


@pytest.mark.skipif(not ORIGINAL, reason="needs S3_ORIGINAL_REPO (set by the runner)")
def test_without_gear_csv_the_frame_is_unchanged(tmp_path, track):
    assert_unchanged_without_option(tmp_path, track=track)


def test_zoom_is_half_and_other_tracks_unchanged(track):
    assert TRACKS[track]["zoom"] == ZOOM_BEFORE[track] // 2
    assert {k: v["zoom"] for k, v in TRACKS.items() if k != track} == \
        {k: z for k, z in ZOOM_BEFORE.items() if k != track}
