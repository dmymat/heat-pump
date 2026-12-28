"""Downloads and decrypts everything for your own analysis or for an AI.

    HP_KEY=... python tools/decrypt.py --repo dmymat/heat-pump --out data/

Result: live.json, index.json, days/YYYY-MM-DD.json and all.csv (one row per reading).
"""
import argparse
import csv
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from heatpump import box  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", default="dmymat/heat-pump")
    p.add_argument("--dir", type=Path, help="read .enc files from a folder instead of GitHub")
    p.add_argument("--out", type=Path, default=Path("data"))
    a = p.parse_args()
    key = os.environ.get("HP_KEY") or sys.exit("Set HP_KEY to the page key.")

    def load(name):
        if a.dir:
            blob = (a.dir / f"{name}.enc").read_bytes()
        else:
            branch = "live" if name == "live" else "data"
            with urllib.request.urlopen(f"https://raw.githubusercontent.com/{a.repo}/{branch}/{name}.enc") as r:
                blob = r.read()
        obj = box.unseal(key, name, blob)
        f = a.out / f"{name}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
        return obj

    live, index = load("live"), load("index")
    rows = {}
    for part in [load(f"days/{d['day']}") for d in index["days"]] + [live["recent"]]:
        for i, t in enumerate(part["t"]):
            rows[t] = {k: v[i] for k, v in part["v"].items()}
    names = [f["key"] for f in live["fields"]]
    with open(a.out / "all.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_utc", *names])
        for t in sorted(rows):
            w.writerow([datetime.fromtimestamp(t, timezone.utc).isoformat(), *(rows[t].get(k) for k in names)])
    print(f"{len(index['days'])} days, {len(rows)} readings -> {a.out}")


if __name__ == "__main__":
    main()
