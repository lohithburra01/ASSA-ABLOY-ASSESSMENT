"""Hidden tests for eval case 4 (brake request). The agent never reads these. Each test checks only what the
request states."""
import pytest
from hidden_hud import (
    ORIGINAL,
    REAL,
    SIM,
    assert_only_in_speed_row_column,
    assert_unchanged_without_option,
    column,
)


def test_brake_at_endpoints_and_between_samples():
    from brake import brake_at
    distance, brake = [0.0, 100.0, 200.0, 300.0], [0.0, 100.0, 0.0, 100.0]
    assert brake_at(0.0, distance, brake) is False
    assert brake_at(1.0, distance, brake) is True
    assert brake_at(0.5, distance, brake) is True     # 150 m: last sample at or before is 100 m (100)
    assert brake_at(0.6, distance, brake) is True     # 180 m: still the 100 m sample
    assert brake_at(2 / 3, distance, brake) is False  # exactly on the 200 m sample (0)


@pytest.mark.parametrize("lap", [SIM, REAL])
def test_brake_at_matches_every_sample_of_a_lap(lap):
    from brake import brake_at
    d, b = column(lap, "distance"), column(lap, "brake")
    for i in range(0, len(d) - 1, max(1, len(d) // 50)):   # midway between samples i and i+1
        assert brake_at((d[i] + d[i + 1]) / 2 / d[-1], d, b) is (b[i] > 0), f"sample {i}"


def test_brake_sits_in_the_speed_rows_right_column_and_nothing_else_changes(tmp_path):
    assert_only_in_speed_row_column(tmp_path, "right", "--brake-csv", SIM)


@pytest.mark.skipif(not ORIGINAL, reason="needs S3_ORIGINAL_REPO (set by the runner)")
def test_without_brake_csv_the_frame_is_unchanged(tmp_path):
    assert_unchanged_without_option(tmp_path)
