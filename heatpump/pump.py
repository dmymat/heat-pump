"""Local link to the pump's Wi-Fi module (Midea C3, protocol V3). Read only."""
import logging
import time
from pathlib import Path

import aiohttp
from midealocal.cloud import get_midea_cloud
from midealocal.const import DeviceType, ProtocolVersion
from midealocal.devices.c3 import MideaC3Device
from midealocal.devices.c3.message import MessageQuery, MessageQueryHMIPara, MessageQueryInstall
from midealocal.discover import discover
from midealocal.exceptions import SocketException

from .fields import clean, decode, derive
from .official import Official

log = logging.getLogger("pump")
CLOUDS = ("SmartHome", "NetHome Plus", "Midea Air")
C3 = int(DeviceType.C3)
POLLED = {1, 5, 7, 8, 9, 0x0A, 0x10}
SCAN_TO = 0x1F      # body types tried once each to find frames nobody has described


def _query(kind, version):
    # The library remembers unanswered queries by class name, so each type needs its own class.
    return type(f"Query{kind:02X}", (MessageQuery,), {})(version, kind)


class _Link(MideaC3Device):
    """The library driver, but every raw frame goes to us and nothing is dropped."""

    def __init__(self, sink, **kw):
        super().__init__(**kw)
        self._sink, self.extra = sink, []

    def build_query(self):
        v = self._message_protocol_version
        return [*super().build_query(), MessageQueryInstall(v), MessageQueryHMIPara(v),
                *(_query(k, v) for k in self.extra)]

    def process_message(self, msg):
        body = bytes(msg[10:-1])
        if body:
            self._sink(body, bytes(msg))
        return {"frame": body[0] if body else None}


class Pump:
    def __init__(self, cfg, poll_s=60):
        self.cfg, self.poll_s = cfg, poll_s
        self.frames = {}                    # type -> (monotonic time, body)
        self.full = {}                      # type -> whole frame, only in memory: it may hold the serial number
        self.link = None
        self.official = None
        if cfg.get("lua"):
            try:
                self.official = Official(Path(cfg["lua"]).read_text())
            except Exception as e:  # a foreign script; the built-in table still works
                log.warning("protocol file not usable: %s", e)
        self._lost_since = time.monotonic()

    def _sink(self, body, frame):
        self.frames[body[0]], self.full[body[0]] = (time.monotonic(), clean(body)), frame

    async def start(self):
        c = self.cfg
        self.link = _Link(self._sink, name="pump", device_id=int(c["device_id"]), ip_address=c["ip"],
                          port=int(c["port"]), token=c["token"], key=c["key"],
                          device_protocol=ProtocolVersion(c["protocol"]), model="", subtype=0)
        self.link.extra = c.setdefault("extra", [])
        self.link.set_refresh_interval(self.poll_s)
        await self.link.open()

    async def stop(self):
        if self.link:
            await self.link.close()

    @property
    def online(self):
        """True if the pump answered a status query recently."""
        seen = self.frames.get(1)
        return bool(seen) and time.monotonic() - seen[0] < 3 * self.poll_s

    def refresh(self):
        if self.link:
            self.link.request_refresh()

    def read(self):
        """Return (values, raw frames in hex). Values too old to trust are left out."""
        now, data, raw = time.monotonic(), {}, {}
        # 0x04 only comes when something changes, so its age says nothing;
        # it goes first so that the polled 0x10 counters win.
        for kind in sorted(self.frames, key=lambda k: (k != 4, k)):
            seen, body = self.frames[kind]
            if now - seen < 3 * self.poll_s or (kind == 4 and self.online):
                data.update({k: v for k, v in decode(body).items() if v is not None})
                data.update(self._official(kind))
                raw[f"{kind:02x}"] = body.hex()
        return derive(data) if data else {}, raw

    def _official(self, kind):
        if not self.official:
            return {}
        try:
            return self.official.decode(self.full[kind])
        except Exception as e:  # one odd frame must not stop the log
            log.debug("protocol file, frame %02x: %s", kind, e)
            return {}

    def scan_step(self):
        """Ask for one unknown body type; types that answer are polled from then on.

        Only read queries are sent. Returns True when cfg changed and must be saved.
        """
        last = self.cfg.get("scanned", 1)
        if not self.online or last > SCAN_TO:
            return False
        if last in self.frames and last not in POLLED | {4, *self.link.extra}:
            self.link.extra.append(last)
        if last < SCAN_TO and last + 1 not in POLLED:
            try:
                self.link.build_send(_query(last + 1, self.link._message_protocol_version))
            except SocketException:     # just disconnected: ask for the same type next time
                return False
        self.cfg["scanned"] = last + 1
        return True

    async def find_again(self):
        """The router may have given the pump a new address: look for it by id."""
        await self.link.open()          # does nothing unless the library's connection task has died
        if self.online:
            self._lost_since = time.monotonic()
            return None
        if time.monotonic() - self._lost_since < 300:
            return None
        self._lost_since = time.monotonic()
        dev = (await discover([C3])).get(int(self.cfg["device_id"]))
        if dev and dev["ip_address"] != self.cfg["ip"]:
            log.info("pump moved to a new address")
            self.cfg["ip"] = dev["ip_address"]
            await self.link.set_ip_address(dev["ip_address"])
            return self.cfg
        return None


async def pair(account, password, folder=None, find=discover, cloud_factory=get_midea_cloud):
    """Find the pump in this network, get its key and protocol file. The password is not stored."""
    found = await find([C3])
    if not found:
        raise LookupError("Помпу не знайдено в цій мережі. Контролер і помпа мають бути в одному Wi-Fi.")
    device_id, dev = next(iter(found.items()))
    base = {"device_id": device_id, "ip": dev["ip_address"], "port": dev["port"],
            "protocol": int(dev["protocol"]), "token": "", "key": ""}
    if base["protocol"] != 3:
        return base
    problems = []
    async with aiohttp.ClientSession() as session:
        for name in CLOUDS:
            try:
                cloud = cloud_factory(name, session, account, password)
                if not await cloud.login():
                    problems.append(f"{name}: вхід не вдався")
                    continue
                keys = await cloud.get_cloud_keys(device_id)
            except Exception as e:  # each cloud fails in its own way; try the next one
                problems.append(f"{name}: {type(e).__name__}")
                continue
            for k in keys.values():
                cfg = {**base, "token": k["token"], "key": k["key"]}
                if await _works(cfg):
                    return {**cfg, "lua": await _protocol_file(cloud, dev, folder)}
            problems.append(f"{name}: ключ не підійшов" if keys else f"{name}: ключ не видано")
    raise PermissionError("; ".join(problems))


async def _protocol_file(cloud, dev, folder):
    """Midea's own description of this model. Useful but not required, so failure is only logged."""
    if folder:
        try:
            return await cloud.download_lua(str(folder), C3, dev["sn"], dev.get("model"))
        except Exception as e:  # not every cloud offers it
            log.warning("no protocol file: %s", type(e).__name__)
    return None


async def _works(cfg):
    p = Pump(cfg)
    await p.start()
    await p.stop()
    ok = await p.link.connect(check_protocol=True)
    await p.link.close_socket()
    return ok
