import asyncio
import base64
import json
import os
import time
from datetime import datetime, timedelta

import aiohttp
from aiohttp import web as aioweb
from test_core import cfg, wait, warm_house

from emulator.pump import Server
from heatpump import hw, main, net, ui, weather
from heatpump.main import App
from heatpump.web import Web

T0 = 1_767_000_000


class FakeBus:
    """Keeps display memory like an SH1106 so the picture can be read back."""

    def __init__(self):
        self.mem, self.page, self.col, self.on = [bytearray(132) for _ in range(8)], 0, 0, False

    def write_byte_data(self, addr, reg, c):
        if 0xB0 <= c <= 0xB7:
            self.page = c & 7
        elif c < 0x10:
            self.col = self.col & 0xF0 | c
        elif c < 0x20:
            self.col = self.col & 0x0F | (c & 15) << 4
        elif c in (0xAE, 0xAF):
            self.on = c == 0xAF

    def write_i2c_block_data(self, addr, reg, data):
        assert len(data) <= 32
        self.mem[self.page][self.col:self.col + len(data)] = bytes(data)
        self.col += len(data)

    def picture(self):
        return [sum(self.mem[p][x + 2] << 8 * p for p in range(8)) for x in range(128)]


STATE = {"r": {"water_out": 34, "water_in": 29, "tank_temp": 47, "outdoor_temp": -12, "zone1_target": 35, "dhw_target": 50,
               "comp_hz": 48, "mode_run": 3, "power_in": 1.62, "heat_kw": 5.4, "cop": 3.3, "room_temp": 21.0, "room_rh": 41.0,
               "wx_temp": -11.6, "wx_wind": 12.3, "wx_sun": 120.0, "wx_code": 71},
         "online": True, "alarms": [], "today": {"kwh_in": 14.2, "kwh_out": 47.9, "cop": 3.37, "starts": 5},
         "tz": None, "time": "14:05", "ip": "192.168.100.100", "internet": True, "last_push": T0, "version": "abc1234",
         "net": {"mode": "wifi", "ssid": "Дім", "clients": 0, "error": ""}, "ap_password": "12345678",
         "paired": True, "panel_password": "87654321",
         "weather": {"place": "Осло", "found": "Осло, Норвегія", "error": "",
                     "days": [{"min": -5.2, "max": -1.4, "code": 71}, {"min": -12, "max": -10, "code": 57}]}}


def test_every_screen_reaches_the_display_unchanged():
    oled, u = hw.Oled(bus=FakeBus()), ui.Ui(lambda item: "OK")
    seen = set()
    for _ in u.PAGES:
        img = u.draw(STATE)
        oled.show(img)
        assert oled.bus.picture() == img.cols and any(img.cols)
        seen.add(tuple(img.cols))
        u.press("down")
    assert len(seen) == len(u.PAGES) and u.page == 0
    u.draw({**STATE, "r": {}, "online": False, "today": {}, "last_push": None})   # nothing known yet


def test_display_connected_later_and_after_a_break(tmp_path, monkeypatch):
    class Loose(FakeBus):
        broken = True

        def write_byte_data(self, *a):
            if Loose.broken:
                raise OSError(5, "Input/output error")
            super().write_byte_data(*a)

    made, real = [], hw.Oled
    monkeypatch.setattr(hw, "Oled", lambda chip, addr: made.append(b := Loose()) or real(chip, addr, b))
    monkeypatch.setattr(main, "DISPLAY_RETRY_S", 0.05)

    async def scenario():
        app = App(tmp_path, "test")
        app.ui = ui.Ui(lambda item: "OK")
        app.ui.sleep_s = 60
        app.ui.touched -= 61
        job = asyncio.create_task(app.ui_loop())
        for _ in range(2):                   # not connected at the start, then unplugged and plugged in again
            Loose.broken, n = True, len(made)
            await asyncio.sleep(2.5)
            assert not job.done() and len(made) > n
            Loose.broken = False
            await asyncio.sleep(1.5)
            assert made[-1].on and any(made[-1].picture())
        job.cancel()
    asyncio.run(scenario())


def test_menu_scrolls_acts_and_sleeps():
    done = []
    u = ui.Ui(lambda item: done.append(item) or "Готово")

    def go(*keys):
        for k in keys:
            u.press(k)
            u.draw(STATE)

    def choose(target):
        while u._menu(u.stack[-1][0])[1][u.stack[-1][1]][1] != target:
            go("down")
        go("ok")

    u.draw(STATE)
    go("ok")
    choose("actions")
    choose("!mute")
    assert done == ["mute"] and u.note[0]
    go("ok")                                                         # closes the message only
    choose("reboot")
    go("ok")                                                         # the first answer is "no"
    assert done == ["mute"] and len(u.stack) == 2
    choose(None)
    choose("energy")
    top = u.stack[-1]
    go(*["down"] * 50)
    end = tuple(u.draw(STATE).cols)
    assert 0 < top[1] < 50
    go("up")
    assert tuple(u.draw(STATE).cols) != end                          # one press back from the end is visible at once
    u.touched -= u.HOME_S + 1
    u.draw(STATE)
    assert u.stack == []
    u.touched -= 10**6
    assert u.awake()                                                 # never sleeps unless asked to
    u.sleep_s = 60
    assert not u.awake() and u.awake(alarm=True)
    page = u.page
    u.press("down")                      # wakes the screen, does not turn the page
    assert u.awake() and u.page == page


def test_every_text_can_be_opened():
    empty = {**STATE, "r": {}, "online": False, "paired": False, "today": {}, "last_push": None,
             "weather": {"place": "", "found": "", "error": "", "days": []}}
    for st in (STATE, empty):
        u = ui.Ui(lambda item: "OK")
        u.draw(st)
        for _, target in [*ui.MENUS["main"][1], *u._menu("all")[1]]:
            if target and not u._menu(target):
                title, rows = u._text(target)
                assert rows and all(len(a) + len(b) <= ui.COLS for a, b in rows), (target, rows)
                u.stack = [[target, 0, False]]
                u.draw(st)
        u.stack = []
        for _ in u.PAGES:
            u.draw(st)
            u.press("down")


def test_weather_of_a_place(tmp_path):
    async def go():
        asked = []

        async def find(req):
            asked.append(req.query["name"])
            hit = {"name": "Oslo", "latitude": 59.9, "longitude": 10.7, "country": "Норвегія"}
            return aioweb.json_response({"results": [hit]} if req.query["name"] == "Oslo" else {})

        async def ask(req):
            return aioweb.json_response({"current": {**{n: 1.5 for n in weather.NOW.values()}, "weather_code": 63, "snowfall": None},
                                         "daily": {"temperature_2m_min": [-3, 1], "temperature_2m_max": [2, 4], "weather_code": [63, 3]}})
        srv = aioweb.Application()
        srv.add_routes([aioweb.get("/find", find), aioweb.get("/ask", ask)])
        runner = aioweb.AppRunner(srv)
        await runner.setup()
        site = aioweb.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        old, weather.FIND, weather.ASK = (weather.FIND, weather.ASK), base + "/find", base + "/ask"
        try:
            app = App(tmp_path, "test")
            job = asyncio.create_task(app.weather.run())
            await asyncio.sleep(0.2)
            assert not asked and app.weather.values() == {}             # nothing is asked until a place is set
            app.cfg.edit({"place": " Nowhere "})
            app.apply_settings()
            await wait(lambda: app.weather.error)
            app.cfg.edit({"place": "Oslo"})
            app.apply_settings()
            await wait(app.weather.values)
            assert asked == ["Nowhere", "Oslo"] and app.weather.status()["found"] == "Oslo, Норвегія"
            await app.cycle()
            assert app.reading["wx_temp"] == 1.5 and "wx_snow" not in app.reading
            assert app.store.db.execute("SELECT data FROM readings").fetchone()
            app.weather.asked -= weather.FRESH_S
            assert app.weather.values() == {}                            # old weather is not passed off as new
            job.cancel()
        finally:
            weather.FIND, weather.ASK = old
            await runner.cleanup()
    asyncio.run(go())


def test_setup_page_is_open_only_from_our_own_wifi(tmp_path, monkeypatch):
    status = {"mode": "ap", "ssid": "HeatPump", "networks": [{"ssid": "Дім", "signal": 70, "locked": True}], "error": ""}
    monkeypatch.setattr(net, "read_status", lambda: status)
    monkeypatch.setattr(net, "REQUEST", tmp_path / "net.json")

    async def main():
        app = App(tmp_path, "test")
        web = Web(app)
        await web.start(0)
        url = "http://127.0.0.1:%d" % web.runner.addresses[0][1]
        body = {"ssid": "Дім", "password": "correct horse"}
        async with aiohttp.ClientSession() as s:
            for path in ("/wifi", "/api/wifi"):         # a neighbour in the home network must log in
                assert (await s.get(url + path)).status == 401
            assert (await s.post(url + "/api/wifi", json=body)).status == 401
            assert (await s.get(url + "/generate_204")).status == 404
            monkeypatch.setattr(net, "AP_IP", "127.0.0.9")
            r = await s.get(url + "/generate_204", allow_redirects=False)       # what a phone asks to find a login page
            assert r.status == 302 and r.headers["Location"].endswith("/wifi")
            assert "Wi-Fi" in await (await s.get(url + "/wifi")).text()
            assert (await (await s.get(url + "/api/wifi")).json())["networks"][0]["ssid"] == "Дім"
            assert (await s.post(url + "/api/wifi", json={**body, "password": "short"})).status == 400
            assert not net.REQUEST.exists()
            assert (await s.post(url + "/api/wifi", json=body)).status == 200
            assert json.loads(net.REQUEST.read_text()) == {"action": "wifi", **body}
            assert net.REQUEST.stat().st_mode & 0o077 == 0
            for path in ("/api/state", "/api/settings"):            # the rest still needs the panel password
                assert (await s.get(url + path, allow_redirects=False)).status in (302, 401)
            status["mode"] = "wifi"
            assert (await s.get(url + "/wifi")).status == 401
        await web.runner.cleanup()
    asyncio.run(main())


def test_app_panel_and_mcp(tmp_path):
    async def go():
        srv = Server(warm_house())
        port = await srv.start(port=0)
        app = App(tmp_path, "test")
        app.cfg["poll_s"] = 20
        app.clock.ask = lambda server: T0 + time.monotonic()
        await app.clock.check()
        web = Web(app)
        await web.start(0)
        url = "http://127.0.0.1:%d" % web.runner.addresses[0][1]
        await app.use_pump(cfg(port))
        await wait(lambda: 0x10 in app.pump.frames)
        await app.cycle()
        await app.cycle()
        assert app.healthy() and app.store.last()[1]["outdoor_temp"] is not None

        basic = {"Authorization": "Basic " + base64.b64encode(b"x:" + app.cfg["panel_password"].encode()).decode()}
        token = {"Authorization": "Bearer " + app.cfg["mcp_token"]}
        async with aiohttp.ClientSession() as s:
            for path in ("/", "/api/state", "/log"):
                assert (await s.get(url + path)).status == 401
                assert (await s.get(url + path, headers=basic)).status == 200
            assert (await s.get(url + "/health")).status == 200
            state = await (await s.get(url + "/api/state", headers=basic)).json()
            assert state["pump_online"] and app.cfg["pump"]["key"] not in json.dumps(state)
            r = await s.post(url + "/api/settings", headers=basic, json={"poll_s": 30, "buzzer": False})
            assert r.status == 200 and app.cfg["poll_s"] == 30 == app.pump.poll_s
            for bad in ({"poll_s": 1}, {"poll_s": "30"}, {"data_key": "x"}):
                assert (await s.post(url + "/api/settings", headers=basic, json=bad)).status == 400
            r = await s.post(url + "/api/settings", headers=basic, data='{"poll_s": 40}')   # form-like cross-site request
            assert r.status == 415 and app.cfg["poll_s"] == 30

            async def call(method, params=None, headers=token):
                r = await s.post(url + "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                                                    "params": params or {}})
                return r.status, (await r.json() if r.status == 200 else None)

            async def tool(name, **args):
                res = (await call("tools/call", {"name": name, "arguments": args}))[1]["result"]
                return res["isError"], res["content"][0]["text"]

            assert (await call("initialize", headers={}))[0] == 401
            assert (await call("initialize"))[1]["result"]["serverInfo"]["name"] == "heat-pump"
            tools = (await call("tools/list"))[1]["result"]["tools"]
            assert all(t["annotations"]["readOnlyHint"] for t in tools)
            simple = {t["name"] for t in tools if not t["inputSchema"]["required"]}
            for name in simple:
                bad, text = await tool(name)
                assert not bad and json.loads(text) is not None, name
            now = datetime.fromtimestamp(app.clock.now(), app.tz)
            day = {"start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()}
            bad, text = await tool("get_history", **day, step_min=120, fields=["outdoor_temp"])
            assert not bad and len(json.loads(text)["rows"]) == 1
            assert (await tool("get_history", start="2020-01-01", end="2025-01-01", fields=["cop"], step_min=1))[0]
            assert (await tool("get_history", **day, fields=["nope"]))[0]
            assert "error" in (await call("no/such"))[1]
        assert oct((tmp_path / "config.json").stat().st_mode & 0o777) == "0o600"
        await app.pump.stop()
        await web.runner.cleanup()
        await srv.stop()
    asyncio.run(go())


def test_pump_disappears_and_returns(tmp_path):
    async def go():
        house = warm_house()
        srv = Server(house)
        port = await srv.start(port=0)
        app = App(tmp_path)
        app.cfg["poll_s"] = 1
        await app.use_pump(cfg(port))
        await wait(lambda: app.pump.online)
        await srv.stop()
        await wait(lambda: app.pump.link._writer is None)
        for _ in range(3):
            await app.cycle()                       # a lost link must not break the cycle
        assert app.cycles == 3
        await wait(lambda: not app.pump.online)
        back = Server(house)
        await back.start(port=port)
        app.pump.link._task.cancel()                # even if the library's own task dies
        await asyncio.sleep(0.1)
        await app.cycle()
        await wait(lambda: app.pump.online, 40)
        await app.pump.stop()
        await back.stop()
    asyncio.run(go())


def test_buttons_from_kernel_events(tmp_path):
    async def go():
        got, r = [], tmp_path / "b0-event"
        os.mkfifo(r)
        keep = os.open(r, os.O_RDWR)
        b = hw.Buttons(got.append, str(tmp_path / "b*-event"))
        b.start()
        for code, value in ((103, 1), (103, 0), (28, 1), (30, 1), (108, 1)):
            os.write(keep, hw.EVENT.pack(0, 0, 1, code, value) + hw.EVENT.pack(0, 0, 0, 0, 0))
        await asyncio.sleep(0.1)
        assert got == ["up", "ok", "down"]
        b.layout = 3                     # ok, down, up
        os.write(keep, hw.EVENT.pack(0, 0, 1, 103, 1) + hw.EVENT.pack(0, 0, 1, 108, 1))
        await asyncio.sleep(0.1)
        assert got[3:] == ["ok", "up"]
        await asyncio.sleep(0.8)         # still held: "up" repeats, "ok" does not
        n = got.count("up")
        assert n > 2 and got.count("ok") == 2
        os.write(keep, hw.EVENT.pack(0, 0, 1, 108, 0))
        await asyncio.sleep(0.4)
        assert got.count("up") <= n + 1
        asyncio.get_running_loop().remove_reader(b.files[0])
    asyncio.run(go())


def test_quiet_hours(tmp_path):
    app = App(tmp_path)
    noon, night = 1_767_009_600, 1_767_052_800      # 13:00 and 01:00 in Warsaw
    assert not app.quiet(noon) and app.quiet(night)
