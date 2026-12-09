"""Apply a reference solution to a copy of the micro-repo: python apply.py <case> <repo>.
Every case expected to succeed: a module + one renderer option drawn in the speed row; the gear cases (one per
track, the same gear.py) also halve that track's zoom."""
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
# case: (module, function, option, column x, label, value format)
GEAR = ("gear", "gear_at", "--gear-csv", "WIDTH // 4", "GEAR", 'f"{v}"')
GEAR_TRACK = {"case01_gear": "zandvoort", "case02_gear_spa": "spa", "case03_gear_hungary": "hungary",
              "case06_gear_brazil": "brazil"}
CASES = {
    **{case: GEAR for case in GEAR_TRACK},
    "case04_brake": ("brake", "brake_at", "--brake-csv", "3 * WIDTH // 4", "BRAKE", '"ON" if v else "OFF"'),
    "case05_throttle": ("throttle", "throttle_at", "--throttle-csv", "WIDTH // 4", "THROTTLE", 'f"{v}"'),
}
SPEED_LINE = ('        draw_centered(draw, WIDTH // 2, SPEED_Y + KMH_Y_OFFSET, "KM/H", font_speed_unit, '
              '(200, 200, 200))\n')


def edits(module, fn, option, x, label, fmt):
    dest = option.lstrip("-").replace("-", "_")
    return [
        ("TAGLINE           = None",
         "TAGLINE           = None\nHUD_VALUE         = None     # " + option + ": frac -> value; None = unchanged"),
        (SPEED_LINE,
         (SPEED_LINE
          + "        if HUD_VALUE is not None:\n"
          + "            v = HUD_VALUE((d_now % max(ver_total_d, 1e-6)) / max(ver_total_d, 1e-6))\n"
          + f"            draw_centered(draw, {x}, SPEED_Y, {fmt}, font_speed, (255, 255, 255))\n"
          + f'            draw_centered(draw, {x}, SPEED_Y + KMH_Y_OFFSET, "{label}", font_speed_unit, (200, 200, 200))\n')),
        ('    ap.add_argument("--tagline",',
         (f'    ap.add_argument("{option}", default=None, help="Lap CSV whose {module} is shown in the speed row")\n'
          '    ap.add_argument("--tagline",')),
        ("    if args.tagline:\n",
         (f"    if args.{dest}:\n        from {module} import {fn}, load_lap\n"
          f"        lap = load_lap(args.{dest})\n"
          f'        globals()["HUD_VALUE"] = lambda frac: {fn}(frac, *lap)\n    if args.tagline:\n')),
    ]


def main(case, repo):
    repo = Path(repo)
    module = CASES[case][0]
    source = "case01_gear" if case in GEAR_TRACK else case
    shutil.copy(HERE / source / f"{module}.py", repo / f"{module}.py")
    src = (repo / "raceline_video.py").read_text(encoding="utf-8")
    for old, new in edits(*CASES[case]):
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    (repo / "raceline_video.py").write_text(src, encoding="utf-8")
    if case in GEAR_TRACK:
        tj = repo / "data" / "tracks.json"
        tracks = json.loads(tj.read_text(encoding="utf-8"))
        tracks[GEAR_TRACK[case]]["zoom"] //= 2
        tj.write_text(json.dumps(tracks, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
