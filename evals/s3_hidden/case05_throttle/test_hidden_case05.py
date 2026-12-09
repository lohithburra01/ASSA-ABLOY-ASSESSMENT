"""Hidden tests for eval case 5 (throttle request). The agent never reads these. Each test checks only what
the request states."""
import pytest
from hidden_hud import (
    ORIGINAL,
    REAL,
    assert_only_in_speed_row_column,
    assert_unchanged_without_option,
    column,
)


def test_throttle_at_endpoints_and_between_samples():
    from throttle import throttle_at
    distance, throttle = [0.0, 100.0, 200.0, 300.0], [100.0, 37.0, 0.0, 64.0]
    assert throttle_at(0.0, distance, throttle) == 100
    assert throttle_at(1.0, distance, throttle) == 64
    assert throttle_at(0.5, distance, throttle) == 37     # 150 m: last sample at or before is 100 m
    assert throttle_at(2 / 3, distance, throttle) == 0    # exactly on the 200 m sample


def test_throttle_at_is_a_whole_number_percentage_on_the_real_lap():
    from throttle import throttle_at
    d, t = column(REAL, "distance"), column(REAL, "throttle")
    for i in range(0, len(d) - 1, max(1, len(d) // 50)):   # midway between samples i and i+1
        v = throttle_at((d[i] + d[i + 1]) / 2 / d[-1], d, t)
        assert isinstance(v, int) and 0 <= v <= 100, f"sample {i}: {v!r}"
        assert abs(v - t[i]) < 1, f"sample {i}: {v} vs {t[i]}"


def test_throttle_sits_in_the_speed_rows_left_column_and_nothing_else_changes(tmp_path):
    assert_only_in_speed_row_column(tmp_path, "left", "--throttle-csv", REAL)


@pytest.mark.skipif(not ORIGINAL, reason="needs S3_ORIGINAL_REPO (set by the runner)")
def test_without_throttle_csv_the_frame_is_unchanged(tmp_path):
    assert_unchanged_without_option(tmp_path)
