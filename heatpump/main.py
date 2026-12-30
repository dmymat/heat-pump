"""Starts everything and runs the one-minute cycle."""
import argparse
import asyncio
import json
import logging
import os
import signal
import socket
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import explain, hw, net, report
from .alarms import Alarms
from .clock import Clock, mono
from .config import Config
from .publish import Publisher
from .pump import Pump
from .store import Store
from .weather import Weather
from .web import Web

log = logging.getLogger("main")
REBOOT = Path("/run/heatpump/reboot")


def my_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sends nothing, only picks the outgoing address
            return s.getsockname()[0]
        except OSError:
            return "немає мережі"


DISPLAY_RETRY_S = 5


class App:
    def __init__(self, state_dir, version="dev"):
        self.dir, self.version = Path(state_dir), version
        self.cfg = Config(self.dir / "config.json")
        self.tz = ZoneInfo(self.cfg["tz"])
        self.store = Store(self.dir / "heatpump.db")
        self.clock = Clock(self.store)
        self.alarms = Alarms(self.store, self.cfg["max_starts"])
        self.active, self.reading, self.pump = {}, {}, None
        self.loop_at = self.beep_at = time.monotonic()
        self.cycles = 0
        self.want_push, self.push_error = asyncio.Event(), ""
        self._today = (None, {})
        self.buttons = self.ui = None
        self.weather = Weather(self.cfg["place"])
        c = self.cfg
        self.publisher = Publisher(self.store, self.dir / "publish.git", c["remote"], c["data_key"],
                                   c["ssh_key"]) if c["remote"] else None

    # -- network helper, a separate root service --------------------------------
    def net(self):
        return net.read_status()

    def ask_net(self, **request):
        tmp = net.REQUEST.with_suffix(".tmp")
        tmp.touch(0o600)
        tmp.write_text(json.dumps(request))
        tmp.replace(net.REQUEST)

    # -- state shown to people and AI ------------------------------------------
    def healthy(self):
        return self.cycles > 0 and time.monotonic() - self.loop_at < 3 * self.cfg["poll_s"] + 60

    def today(self):
        now = self.clock.now()
        if now is None:
            return {}
        minute = int(now // 300)          # reading a whole day is slow on a Zero W
        if self._today[0] != minute:
            day = datetime.fromtimestamp(now, self.tz).date()
            b = report.day_bounds(day, self.tz)
            self._today = (minute, report.summary(day, self.store.between(*b), self.store.events(*b), b))
        return self._today[1]

    def status(self):
        now = self.clock.now()
        return {"time": now and datetime.fromtimestamp(now, self.tz).isoformat(timespec="seconds"),
                "pump_online": bool(self.pump and self.pump.online), "now": explain.headline(self.reading),
                "explanation": explain.story(self.reading), "values": self.reading, "alarms": self.active,
                "today": self.today(), "internet": self.clock.online, "last_push": self.store.get("last_push"),
                "push_error": self.push_error, "version": self.version, "weather": self.weather.status()}

    # -- actions ------------------------------------------------------------------
    def act(self, item):
        """Shared by the display menu and the web panel. Returns a short reply for people."""
        if item == "mute":
            self.alarms.muted.update(self.active)
            return "Сигнал вимкнено"
        if item == "beep":
            asyncio.ensure_future(hw.beep(self.cfg["buzzer_hz"]))
            return "Пищу"
        if item == "read" and self.pump:
            self.pump.refresh()
            return "Опитую помпу"
        if item == "push" and self.publisher:
            self.want_push.set()
            return "Надсилаю дані"
        if item == "reboot":
            self.clock.heartbeat(clean=True)
            REBOOT.touch()                            # a systemd path unit does the rest as root
            return "Перезапускаюся"
        return "Поки недоступно"

    def apply_settings(self):
        self.alarms.max_starts = self.cfg["max_starts"]
        self.weather.move(self.cfg["place"])
        if self.ui:
            self.ui.sleep_s = self.cfg["screen_off_min"] * 60
        if self.buttons:
            self.buttons.layout = self.cfg["buttons"]
        if self.pump:
            self.pump.poll_s = self.cfg["poll_s"]
            self.pump.link.set_refresh_interval(self.cfg["poll_s"])

    async def use_pump(self, pump_cfg):
        if self.pump:
            await self.pump.stop()
        self.cfg["pump"] = pump_cfg
        self.cfg.save()
        self.pump = Pump(pump_cfg, self.cfg["poll_s"])
        await self.pump.start()

    # -- loops ----------------------------------------------------------------------
    async def cycle(self):
        data, raw = self.pump.read() if self.pump else ({}, {})
        data.update(await asyncio.to_thread(hw.read_dht11))
        data.update(self.weather.values())
        self.reading = data
        now = self.clock.now()
        if data:
            self.store.add(now, self.clock.boot, mono(), data, raw)
        if now is not None:
            self.clock.heartbeat()
            if self.pump:
                self.active = self.alarms.update(now, data, self.pump.online)
        if self.pump and (self.pump.scan_step() | bool(await self.pump.find_again())):
            self.cfg.save()
        await self._maybe_beep(now)
        self.loop_at, self.cycles = time.monotonic(), self.cycles + 1
        net.sd_notify("WATCHDOG=1")

    def quiet(self, now):
        a, b = self.cfg["quiet_from"], self.cfg["quiet_to"]
        h = datetime.fromtimestamp(now, self.tz).hour
        return a <= h < b if a <= b else h >= a or h < b

    async def _maybe_beep(self, now):
        if (self.cfg["buzzer"] and now and not self.quiet(now) and self.alarms.loud(self.active)
                and time.monotonic() >= self.beep_at):
            self.beep_at = time.monotonic() + 600   # a reminder every ten minutes, not a siren
            await hw.beep(self.cfg["buzzer_hz"])

    async def main_loop(self):
        await asyncio.sleep(5)
        while True:
            try:
                await self.cycle()
            except Exception:
                log.exception("cycle failed")
            await asyncio.sleep(self.cfg["poll_s"])

    async def push_loop(self):
        await asyncio.sleep(60)
        while True:
            now = self.clock.now()
            if now is not None and self.store.first_ts():
                try:
                    await asyncio.to_thread(self._push, now)
                    self.push_error = ""
                except Exception as e:  # no internet, GitHub down: keep the data and try again later
                    self.push_error = str(e)
                    log.warning("publish failed: %s", e)
            self.want_push.clear()
            try:
                await asyncio.wait_for(self.want_push.wait(), self.cfg["publish_min"] * 60)
            except TimeoutError:
                pass

    def _push(self, now):
        store = Store(self.dir / "heatpump.db")     # sqlite objects stay in their own thread
        try:
            self.publisher.store = store
            self.publisher.push(now, self.tz)
            store.prune(now)
        finally:
            store.db.close()

    async def ui_loop(self):
        oled, told = None, ""
        while True:
            state = self.ui_state()
            on = self.ui.awake(bool(self.alarms.loud(self.active)) or state["net"]["mode"] in ("ap", "joining"))
            try:
                if oled is None:                      # start, or the wires were moved: set the display up again
                    oled = hw.Oled(self.cfg["oled"], self.cfg["oled_addr"])
                    log.info("display connected")
                    self.ui.touched, on = time.monotonic(), True      # show something at once
                    told = ""
                if on:
                    oled.show(self.ui.draw(state))
                oled.power(on)
            except (OSError, ImportError) as e:       # a loose wire must not stop the logger
                oled = None
                if str(e) != told:
                    told = str(e)
                    log.warning("display not available: %s", e)
                await asyncio.sleep(DISPLAY_RETRY_S)
            self.ui.pressed.clear()
            try:                                      # redraw once a second, or at once after a press
                await asyncio.wait_for(self.ui.pressed.wait(), 1)
            except TimeoutError:
                pass

    def ui_state(self):
        now = self.clock.now()
        return {"r": self.reading, "online": bool(self.pump and self.pump.online), "alarms": list(self.active),
                "today": self.today(), "tz": self.tz,
                "time": datetime.fromtimestamp(now, self.tz).strftime("%H:%M") if now else "--:--",
                "ip": my_ip(), "internet": self.clock.online, "last_push": self.store.get("last_push"),
                "version": self.version, "net": self.net(), "ap_password": self.cfg["ap_password"],
                "paired": bool(self.pump), "weather": self.weather.status(), "panel_password": self.cfg["panel_password"]}

    async def run(self):
        from .ui import Ui
        self.ui = Ui(self.act)
        self.buttons = hw.optional("buttons", lambda: hw.Buttons(self.ui.press))
        self.apply_settings()
        await Web(self).start(self.cfg["port"])
        if self.cfg["pump"]:
            await self.use_pump(self.cfg["pump"])
        jobs = [self.clock.run(), self.main_loop(), self.weather.run()]
        if self.publisher:
            jobs.append(self.push_loop())
        if self.cfg["oled"]:
            jobs.append(self.ui_loop())
        if self.buttons:
            self.buttons.start()
        net.sd_notify("READY=1")
        tasks = [asyncio.create_task(j) for j in jobs]
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await asyncio.wait([asyncio.create_task(stop.wait()), *tasks], return_when=asyncio.FIRST_COMPLETED)
        self.clock.heartbeat(clean=stop.is_set())
        if self.pump:
            await self.pump.stop()
        for t in tasks:
            if t.done() and t.exception():
                raise t.exception()                   # systemd restarts the service


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--state", default="/var/lib/heatpump")
    p.add_argument("--version", default=os.environ.get("HP_VERSION", "dev"))
    p.add_argument("--check", action="store_true", help="import everything and exit; used before an update")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("midealocal").setLevel(logging.ERROR)
    if a.check:
        from . import ui  # noqa: F401
        return
    asyncio.run(App(a.state, a.version).run())


if __name__ == "__main__":
    main()
