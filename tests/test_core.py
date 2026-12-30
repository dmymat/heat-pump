import asyncio
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from emulator.pump import DEVICE_ID, KEY, TOKEN, House, Server  # noqa: E402
from heatpump import box, clock, report  # noqa: E402
from heatpump.alarms import Alarms  # noqa: E402
from heatpump.fields import FIELDS, decode  # noqa: E402
from heatpump.publish import Publisher  # noqa: E402
from heatpump.pump import Pump, pair  # noqa: E402
from heatpump.store import Store  # noqa: E402

UTC = timezone.utc


def cfg(port, key=KEY):
    return {"device_id": DEVICE_ID, "ip": "127.0.0.1", "port": port, "protocol": 3, "token": TOKEN.hex(), "key": key.hex()}


async def wait(cond, s=15):
    for _ in range(s * 10):
        if cond():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("timeout")


def warm_house():
    h = House(1_767_000_000)
    for _ in range(400):
        h.step(30)
    return h


def test_reads_everything_over_encrypted_link():
    async def go():
        h = warm_house()
        srv = Server(h)
        p = Pump(cfg(await srv.start(port=0)), poll_s=2)
        await p.start()
        await wait(lambda: {1, 4, 5, 7, 8, 9, 0x0A, 0x10} <= set(p.frames))
        data, raw = p.read()
        assert p.online
        assert data["outdoor_temp"] == round(h.outdoor)
        assert data["energy_in"] == round(h.e_in)
        assert abs(data["power_in"] - h.p_in) < 0.01
        have = set(data) | {"room_temp", "room_rh", "tw2_zone2", "tbt1_buffer", "tbt2_buffer", "tsolar", "cop"}
        assert {f.key for f in FIELDS if f.group != "Погода"} <= have            # nothing in the table is unreachable
        assert b"FAKE0001".hex() not in raw["10"]          # serial number is cut off
        await p.stop()
        await srv.stop()
    asyncio.run(go())


def test_pump_that_refuses_extended_frame_still_gives_energy():
    async def go():
        srv = Server(warm_house(), refuse=[0x10, 0x0A])
        p = Pump(cfg(await srv.start(port=0)), poll_s=2)
        await p.start()
        await wait(lambda: {1, 4} <= set(p.frames))
        data, _ = p.read()
        assert data["energy_in"] and data["tank_temp"] and "comp_hz" not in data
        await p.stop()
        await srv.stop()
    asyncio.run(go())


def test_reconnects_after_pump_goes_silent():
    async def go():
        srv = Server(warm_house())
        port = await srv.start(port=0)
        p = Pump(cfg(port), poll_s=1)
        await p.start()
        await wait(lambda: p.online)
        await srv.stop()
        await wait(lambda: not p.online)
        assert p.read()[0] == {}                           # stale values are not reported as fresh
        srv2 = Server(warm_house())
        await srv2.start(port=port)
        await wait(lambda: p.online, 60)
        await p.stop()
        await srv2.stop()
    asyncio.run(go())


def test_negative_temperatures():
    b = bytearray(100)
    b[0], b[8], b[7] = 0x10, 0xFF, 0x7F
    d = decode(bytes(b))
    assert d["outdoor_temp"] == -1 and d["t3_coil"] is None


class FakeCloud:
    def __init__(self, keys):
        self.keys = keys

    async def login(self):
        return True

    async def get_cloud_keys(self, _):
        return self.keys


def test_pairing_tries_keys_until_one_works():
    async def go():
        srv = Server(warm_house())
        port = await srv.start(port=0)

        async def find(_):
            return {DEVICE_ID: {"ip_address": "127.0.0.1", "port": port, "protocol": 3}}
        keys = {1: {"token": TOKEN.hex(), "key": bytes(32).hex()}, 2: {"token": TOKEN.hex(), "key": KEY.hex()}}
        got = await pair("a", "b", None, find, lambda *a: FakeCloud(keys))
        assert got["key"] == KEY.hex()
        with pytest.raises(PermissionError):
            await pair("a", "b", None, find, lambda *a: FakeCloud({}))
        with pytest.raises(LookupError):
            async def none(_):
                return {}
            await pair("a", "b", None, none)
        await srv.stop()
    asyncio.run(go())


def test_power_cut_is_logged_from_ntp_time(tmp_path):
    s = Store(tmp_path / "db")
    t = [1_800_000_000.0]
    c = clock.Clock(s, ask=lambda _: t[0], boot="A")
    asyncio.run(c.check())
    c.heartbeat()
    # power cut for one hour; on the next boot there is no time at first
    def dead(_):
        raise OSError
    c2 = clock.Clock(s, ask=dead, boot="B")
    asyncio.run(c2.check())
    assert c2.now() is None
    s.add(None, "B", clock.mono(), {"comp_hz": 1}, {})
    t[0] += 3600
    c2.ask = lambda _: t[0]
    asyncio.run(c2.check())
    ev = s.events()
    assert [(e["kind"], e["detail"]) for e in ev] == [("controller_off", "power")]
    assert abs(ev[0]["end"] - ev[0]["start"] - 3600) <= 2
    assert abs(s.last()[0] - t[0]) <= 2                    # early reading got its real time


def test_short_restart_is_not_an_outage_and_internet_loss_is(tmp_path):
    s = Store(tmp_path / "db")
    c = clock.Clock(s, ask=lambda _: 1_800_000_000.0, boot="A")
    asyncio.run(c.check()), c.heartbeat()
    c = clock.Clock(s, ask=lambda _: 1_800_000_060.0, boot="B")
    asyncio.run(c.check())
    assert s.events() == []

    def dead(_):
        raise OSError
    good, c.ask = c.ask, dead
    asyncio.run(c.check()), asyncio.run(c.check()), asyncio.run(c.check())
    assert [e["kind"] for e in s.events()] == ["internet_off"] and s.events()[0]["end"] is None
    c.ask = good
    asyncio.run(c.check())
    assert s.events()[0]["end"]


def test_alarms(tmp_path):
    s = Store(tmp_path / "db")
    a = Alarms(s)
    assert a.update(1000, {"comp_hz": 0}, True) == {}
    act = a.update(1060, {"comp_hz": 0, "error_code": 69}, True)
    assert "E8" in act["pump_error"] and a.loud(act) == ["pump_error"]
    a.muted.add("pump_error")
    assert a.loud(act) == []
    a.update(1120, {"comp_hz": 0, "error_code": 0}, True)
    assert s.events()[0]["end"] == 1120 and not a.muted
    a.update(2000, {}, False)
    assert a.update(2400, {}, False).keys() == {"pump_offline"}
    assert s.open_event("pump_offline")[1] == 2000
    for i in range(16):
        act = a.update(3000 + i * 60, {"comp_hz": 40 * (i % 2)}, True)
    assert "short_cycling" in act


def test_page_can_use_a_password_as_key():
    blob = box.seal("a password", "live", {"x": 1})
    assert box.unseal("a password", "live", blob) == {"x": 1}
    with pytest.raises(ValueError):
        box.unseal("a passwore", "live", blob)


def test_box_rejects_wrong_key_and_swapped_name():
    k = box.new_key()
    blob = box.seal(k, "live", {"a": 1})
    assert box.unseal(k, "live", blob) == {"a": 1} and b'"a"' not in blob
    for key, name in ((box.new_key(), "live"), (k, "index")):
        with pytest.raises(Exception):
            box.unseal(key, name, blob)


def test_publish_keeps_one_live_commit_and_one_per_day(tmp_path):
    s = Store(tmp_path / "db")
    h = House(datetime(2026, 1, 10, tzinfo=UTC).timestamp())
    for i in range(3 * 1440):
        h.step(60)
        d = {}
        for k in (4, 1, 0x10):
            d.update({a: b for a, b in decode(h.body(k)).items() if b is not None})
        s.add(h.t, "A", i, d, {"01": h.body(1).hex()})
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", origin], check=True)
    key = box.new_key()
    p = Publisher(s, tmp_path / "pub", str(origin), key)
    p.push(h.t - 60, UTC), p.push(h.t, UTC), p.push(h.t, UTC)

    def git(*a):
        return subprocess.run(["git", *a], cwd=origin, check=True, capture_output=True).stdout
    assert git("rev-list", "--count", "live").strip() == b"1"
    assert git("rev-list", "--count", "data").strip() == b"2"
    names = git("ls-tree", "-r", "--name-only", "data").decode().split()
    assert names == ["days/2026-01-10.enc", "days/2026-01-11.enc", "days/2026-01-12.enc", "index.enc"]
    day = box.unseal(key, "days/2026-01-11", git("show", "data:days/2026-01-11.enc"))
    assert len(day["t"]) == 1440 and day["raw"]["01"]
    sm = day["summary"]
    assert abs(sm["kwh_in"] - sm["counter_in"]) < 1.5 and 1.5 < sm["cop"] < 6.5


def test_summary_counts_downtime():
    d0 = datetime(2026, 1, 10, tzinfo=UTC)
    lo = d0.timestamp()
    rows = [(lo + 60 * i, {"comp_hz": 30, "power_in": 1.0, "power_renew": 3.0}) for i in range(1440)]
    ev = [{"kind": "controller_off", "start": lo - 600, "end": lo + 1200, "detail": "power"}]
    s = report.summary(d0.date(), rows, ev, (lo, lo + 86400))
    assert s["off_min"] == 20 and s["cop"] == 4.0 and 23.9 < s["kwh_in"] < 24.1
