import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TRACKS = {k: v for k, v in json.loads((ROOT / "data" / "tracks.json").read_text()).items()
          if not k.startswith("_")}
