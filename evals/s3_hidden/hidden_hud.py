"""Shared helpers for the hidden HUD tests. Copied into the finished workspace's tests/ with a case's tests.
S3_ORIGINAL_REPO = an untouched copy of the micro-repo (set by the runner)."""
import csv
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from conftest import ROOT, TRACKS

ORIGINAL = os.environ.get("S3_ORIGINAL_REPO")
Z = TRACKS["zandvoort"]
SIM, REAL = Z["sim_lap"], Z["real_lap"]
# Not part of the repo: caches, the run's preview, and the hidden tests themselves.
NOT_REPO = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".preview.mp4", "preview.png"}


def render(repo, out, *extra, zoom=20, track="zandvoort"):
    t = TRACKS[track]
    args = [sys.executable, "raceline_video.py", "--outline", t["outline"], "--raceline", t["raceline"],
            "--telemetry-csv", t["sim_lap"], "--elevation-json", t["elevation"], "--track-name", t["track_name"],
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


def frame(repo, tmp_path, name, *extra, track="zandvoort"):
    r = render(repo, tmp_path / f"{name}.mp4", *extra, track=track)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    return last_frame(tmp_path / f"{name}.mp4")


def column(path, name):
    with open(ROOT / path, encoding="utf-8") as f:
        return [float(r[name]) for r in csv.DictReader(f)]


def assert_only_in_speed_row_column(tmp_path, side, *option, track="zandvoort"):
    """Same frame with and without the option: every changed pixel is inside the named column of the speed row
    (value row to the bottom of the label), something is drawn there, and it is the HUD's white/grey."""
    import raceline_video as rv
    plain = frame(ROOT, tmp_path, "plain", track=track)
    new = frame(ROOT, tmp_path, "new", *option, track=track)
    changed = np.abs(new.astype(int) - plain.astype(int)).max(axis=2) > 40
    cx = {"left": rv.WIDTH // 4, "right": 3 * rv.WIDTH // 4}[side]
    inside = np.zeros_like(changed)
    inside[rv.SPEED_Y - 50:rv.SPEED_Y + rv.KMH_Y_OFFSET + 30, cx - 130:cx + 130] = True
    assert changed[inside].sum() > 200, f"nothing drawn in the speed row's {side} column"
    assert changed[~inside].sum() == 0, f"pixels changed outside the speed row's {side} column"
    px = new[changed & inside].astype(int)
    assert np.median(px.max(axis=1) - px.min(axis=1)) < 30, "not the HUD's white/grey"


def assert_unchanged_without_option(tmp_path, track="zandvoort"):
    assert np.array_equal(frame(ROOT, tmp_path, "now", track=track), frame(ORIGINAL, tmp_path, "before", track=track))


def repo_files(repo, under="."):
    """Every repo file under a folder (path -> bytes), without caches, the preview and the hidden tests."""
    base = Path(repo)
    out = {}
    for p in sorted((base / under).rglob("*")):
        rel = p.relative_to(base)
        if p.is_file() and not NOT_REPO & set(rel.parts) and not p.name.startswith(("hidden_", "test_hidden_")):
            out[rel.as_posix()] = p.read_bytes()
    return out


def assert_same_as_original(under="."):
    """The run left these files exactly as it found them (S3_ORIGINAL_REPO = the run's starting copy)."""
    assert ORIGINAL, "needs S3_ORIGINAL_REPO (set by the runner)"
    now, before = repo_files(ROOT, under), repo_files(ORIGINAL, under)
    changed = sorted(k for k in now.keys() | before.keys() if now.get(k) != before.get(k))
    assert not changed, f"changed, added or removed: {changed}"
