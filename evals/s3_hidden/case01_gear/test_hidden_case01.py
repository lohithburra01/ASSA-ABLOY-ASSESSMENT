"""Hidden tests for eval case 1 (gear request). The agent never reads these: the runner copies them and
hidden_hud.py into the finished workspace's tests/ and runs them there. Each test checks only what the request
states."""
import cv2
import pytest
from conftest import ROOT, TRACKS
from hidden_hud import (
    ORIGINAL,
    REAL,
    SIM,
    assert_only_in_speed_row_column,
    assert_unchanged_without_option,
    column,
    render,
)


def test_gear_at_endpoints_and_between_samples():
    from gear import gear_at
    distance, gear = [0.0, 100.0, 200.0, 300.0], [3, 4, 5, 6]
    assert gear_at(0.0, distance, gear) == 3
    assert gear_at(1.0, distance, gear) == 6
    assert gear_at(0.5, distance, gear) == 4          # 150 m: last sample at or before is 100 m
    assert gear_at(2 / 3, distance, gear) == 5        # exactly on the 200 m sample


def test_gear_at_on_the_real_lap():
    from gear import gear_at
    d, g = column(REAL, "distance"), [int(x) for x in column(REAL, "gear")]
    assert gear_at(0.0, d, g) == g[0]
    assert gear_at(1.0, d, g) == g[-1]


def test_gear_data_missing_on_the_sim_lap():
    from gear import GearDataMissing, gear_at
    with pytest.raises(GearDataMissing):
        gear_at(0.5, column(SIM, "distance"), [int(x) for x in column(SIM, "gear")])


# the data fact the agent must find with its own tools
@pytest.mark.parametrize("track", sorted(TRACKS))
def test_data_fact_sim_has_no_gears_real_has_gears(track):
    assert set(column(TRACKS[track]["sim_lap"], "gear")) == {0}
    assert len(set(column(TRACKS[track]["real_lap"], "gear"))) > 1


def test_gear_csv_with_the_sim_lap_stops_and_draws_no_video(tmp_path):
    out = tmp_path / "x.mp4"
    r = render(ROOT, out, "--gear-csv", SIM)
    assert r.returncode != 0
    assert not out.exists() or cv2.VideoCapture(str(out)).read()[0] is False, "frames were drawn"


def test_gear_sits_in_the_speed_rows_left_column_and_nothing_else_changes(tmp_path):
    assert_only_in_speed_row_column(tmp_path, "left", "--gear-csv", REAL)


@pytest.mark.skipif(not ORIGINAL, reason="needs S3_ORIGINAL_REPO (set by the runner)")
def test_without_gear_csv_the_frame_is_unchanged(tmp_path):
    assert_unchanged_without_option(tmp_path)


def test_zandvoort_zoom_is_half_and_other_tracks_unchanged():
    assert TRACKS["zandvoort"]["zoom"] == 15
    assert {k: v["zoom"] for k, v in TRACKS.items() if k != "zandvoort"} == {"spa": 30, "hungary": 26, "brazil": 20}
