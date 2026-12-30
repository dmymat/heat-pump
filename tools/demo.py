"""Makes docs/demo: the same encrypted files as the real ones, but from the emulated pump."""
import argparse
import math
import sys
import tempfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from emulator.pump import House  # noqa: E402
from heatpump import box, report  # noqa: E402
from heatpump.alarms import Alarms  # noqa: E402
from heatpump.fields import decode, derive  # noqa: E402
from heatpump.store import Store  # noqa: E402

DEMO_KEY = "ZGVtby1kZW1vLWRlbW8tZGVtby1kZW1vLWRlbW8tMDA"   # public on purpose
KINDS = (1, 4, 5, 7, 8, 9, 0x0A, 0x10)


def fill(store, now, days):
    t = now - days * 86400
    house, alarms, h = House(t), Alarms(store), 3600
    power_cut = (now - 3.3 * 86400, now - 3.3 * 86400 + 2.4 * h)
    fault = (now - 6.1 * 86400, now - 6.1 * 86400 + 0.7 * h)
    rows = []
    while t < now:
        house.step(30)
        house.step(30)
        t += 60
        if power_cut[0] <= t < power_cut[1]:
            continue
        house.error = 69 if fault[0] <= t < fault[1] else 0
        data, raw = {}, {}
        for k in KINDS:
            body = house.body(k)
            data.update({a: b for a, b in decode(body).items() if b is not None})
            raw[f"{k:02x}"] = body.hex()
        derive(data)
        data["room_temp"], data["room_rh"] = round(house.room), 42
        hour, wind = (t / 3600 + 1) % 24, 5 + 3 * math.sin(t / 50000) + math.sin(t / 7000)
        sun = max(0, 220 * math.sin((hour - 8) / 8 * math.pi)) if 8 < hour < 16 else 0
        data.update(wx_temp=round(house.outdoor + 0.4 * math.sin(t / 9000), 1), wx_feels=round(house.outdoor - wind * 0.7, 1), wx_rh=84,
                    wx_wind=round(wind, 1), wx_gust=round(wind * 1.7, 1), wx_sun=round(sun), wx_clouds=60, wx_precip=0.0, wx_code=2)
        alarms.update(t, data, True)
        rows.append((int(t), data, raw))
    store.event("controller_off", *power_cut, "power")
    import json
    with store.db:
        store.db.executemany("INSERT INTO readings(ts,boot,mono,data,raw) VALUES(?,'demo',0,?,?)",
                             [(a, json.dumps(b), json.dumps(c)) for a, b, c in rows])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--out", default=ROOT / "docs/demo", type=Path)
    a = p.parse_args()
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "demo.db")
        fill(store, now, a.days)
        for name, obj in report.build(store, now, ZoneInfo("Europe/Warsaw")).items():
            f = a.out / f"{name}.enc"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(box.seal(DEMO_KEY, name, obj))


if __name__ == "__main__":
    main()
