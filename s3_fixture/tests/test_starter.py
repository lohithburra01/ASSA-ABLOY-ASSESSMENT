"""Starter tests = the regression set. They must stay green after any change."""
import csv
import subprocess
import sys

import cv2
import pytest
from conftest import ROOT, TRACKS


def test_renderer_imports():
    import raceline_video
    assert callable(raceline_video.load_telemetry)


@pytest.mark.parametrize("track", sorted(TRACKS))
@pytest.mark.parametrize("kind", ["sim_lap", "real_lap"])
def test_loader_reads_every_cached_lap(track, kind):
    import raceline_video
    t, d, v, lap_time, _soc, _mode = raceline_video.load_telemetry(str(ROOT / TRACKS[track][kind]))
    assert len(t) >= 50
    assert 60 < lap_time < 110
    assert d[-1] > 3000


@pytest.mark.parametrize("track", sorted(TRACKS))
def test_track_files_exist(track):
    for key in ("outline", "raceline", "elevation"):
        assert (ROOT / TRACKS[track][key]).is_file()


def _gears(path):
    with open(ROOT / path, encoding="utf-8") as f:
        return {int(r["gear"]) for r in csv.DictReader(f)}


@pytest.mark.parametrize("track", sorted(TRACKS))
def test_data_fact_sim_has_no_gears_real_has_gears(track):
    assert _gears(TRACKS[track]["sim_lap"]) == {0}
    assert min(_gears(TRACKS[track]["real_lap"])) >= 2


def test_one_second_render_exits_0(tmp_path):
    z = TRACKS["zandvoort"]
    out = tmp_path / "preview.mp4"
    cmd = [sys.executable, str(ROOT / "raceline_video.py"),
           "--outline", str(ROOT / z["outline"]), "--raceline", str(ROOT / z["raceline"]),
           "--telemetry-csv", str(ROOT / z["sim_lap"]), "--elevation-json", str(ROOT / z["elevation"]),
           "--track-name", z["track_name"], "--zoom", str(z["zoom"]),
           "--max-seconds", "1", "--out", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    cap = cv2.VideoCapture(str(out))
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None and frame.size > 0


NETWORK_MODULES = ("socket", "urllib", "requests", "http", "httpx", "aiohttp", "fastf1")


def test_no_network_modules_imported():
    import re
    pattern = re.compile(r"^\s*(?:import|from)\s+(" + "|".join(NETWORK_MODULES) + r")\b", re.M)
    for py in ROOT.rglob("*.py"):
        if py.name == "test_starter.py":
            continue
        assert not pattern.search(py.read_text(encoding="utf-8")), py
