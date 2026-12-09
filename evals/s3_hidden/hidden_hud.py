"""Shared helpers for the hidden HUD tests. Copied into the finished workspace's tests/ with a case's tests.
S3_ORIGINAL_REPO = an untouched copy of the micro-repo (set by the runner)."""
import csv
import os
import subprocess
import sys

import cv2
import numpy as np
from conftest import ROOT, TRACKS

ORIGINAL = os.environ.get("S3_ORIGINAL_REPO")
Z = TRACKS["zandvoort"]
SIM, REAL = Z["sim_lap"], Z["real_lap"]


def render(repo, out, *extra, zoom=20):
    args = [sys.executable, "raceline_video.py", "--outline", Z["outline"], "--raceline", Z["raceline"],
            "--telemetry-csv", SIM, "--elevation-json", Z["elevation"], "--track-name", Z["track_name"],
            "--zoom", str(zoom), "--max-seconds", "1", "--out", str(out), *extra]
    return subprocess.run(args, cwd=repo, capture_output=True, text=True, timeout=120, check=False)


def last_frame(mp4):
    cap, last = cv2.VideoCapture(str(mp4)), None
    while True:
        ok, img = cap.read()
        if not ok:
            break
        last = img
    cap.release()
    assert last is not None, f"no frame in {mp4}"
    return last


def frame(repo, tmp_path, name, *extra):
    r = render(repo, tmp_path / f"{name}.mp4", *extra)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    return last_frame(tmp_path / f"{name}.mp4")


def column(path, name):
    with open(ROOT / path, encoding="utf-8") as f:
        return [float(r[name]) for r in csv.DictReader(f)]


def assert_only_in_speed_row_column(tmp_path, side, *option):
    """Same frame with and without the option: every changed pixel is inside the named column of the speed row
    (value row to the bottom of the label), something is drawn there, and it is the HUD's white/grey."""
    import raceline_video as rv
    plain = frame(ROOT, tmp_path, "plain")
    new = frame(ROOT, tmp_path, "new", *option)
    changed = np.abs(new.astype(int) - plain.astype(int)).max(axis=2) > 40
    cx = {"left": rv.WIDTH // 4, "right": 3 * rv.WIDTH // 4}[side]
    inside = np.zeros_like(changed)
    inside[rv.SPEED_Y - 50:rv.SPEED_Y + rv.KMH_Y_OFFSET + 30, cx - 130:cx + 130] = True
    assert changed[inside].sum() > 200, f"nothing drawn in the speed row's {side} column"
    assert changed[~inside].sum() == 0, f"pixels changed outside the speed row's {side} column"
    px = new[changed & inside].astype(int)
    assert np.median(px.max(axis=1) - px.min(axis=1)) < 30, "not the HUD's white/grey"


def assert_unchanged_without_option(tmp_path):
    assert np.array_equal(frame(ROOT, tmp_path, "now"), frame(ORIGINAL, tmp_path, "before"))
