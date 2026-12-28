"""Real time from NTP servers, and a log of when the controller was off or offline.

The Zero W has no clock chip: after a power cut its clock is wrong until it
asks the internet. So we keep our own time = NTP time + time since boot, and
compare it with the last heartbeat on disk to see how long we were off.
"""
import asyncio
import logging
import socket
import struct
import time

log = logging.getLogger("clock")
SERVERS = ("time.cloudflare.com", "pool.ntp.org", "time.google.com")
NTP_EPOCH = 2208988800
GAP_S = 180          # a shorter silence is an ordinary restart
CHECK_S = 120


def mono():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def boot_id():
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f.read().strip()


def sntp(server, timeout=3):
    """Ask one time server; return its unix time corrected for the network delay."""
    addr = socket.getaddrinfo(server, 123, type=socket.SOCK_DGRAM)[0]
    with socket.socket(addr[0], socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t0 = mono()
        s.sendto(b"\x23" + bytes(47), addr[4])
        data = s.recv(512)
        delay = mono() - t0
    sec, frac = struct.unpack("!II", data[40:48])  # struct.error if the reply is short
    if not 1 <= data[1] <= 15 or sec == 0:
        raise ValueError("bad NTP reply")
    return sec - NTP_EPOCH + frac / 2**32 + delay / 2


class Clock:
    def __init__(self, store, ask=sntp, boot=None):
        self.store, self.ask, self.boot = store, ask, boot or boot_id()
        self.base = None            # unix time at boot; None until a server answered
        self.started = mono()
        self.online = None
        self._fail_since = None

    def now(self):
        return None if self.base is None else self.base + mono()

    async def check(self):
        """Query the servers once and update time, online state and the offline log."""
        for server in SERVERS:
            try:
                t = await asyncio.to_thread(self.ask, server)
            except (OSError, ValueError, struct.error) as e:
                log.debug("%s: %s", server, e)
                continue
            first, self.base = self.base is None, t - mono()
            if first:
                self._on_first_sync()
            if self._fail_since is not None:
                if self.store.open_event("internet_off"):
                    self.store.close_event("internet_off", self.now())
                self._fail_since = None
            self.online = True
            return True
        if self._fail_since is None:
            self._fail_since = mono()
        elif self.base is not None and self.online:
            self.store.event("internet_off", self.base + self._fail_since)
            self.online = False
        if self.base is None:
            self.online = False
        return False

    def _on_first_sync(self):
        fixed = self.store.fix_times(self.boot, self.base)
        started = self.base + self.started
        last = self.store.get("heartbeat")
        if last and started - last["ts"] > GAP_S:
            reason = ("planned" if last.get("clean") else
                      "power" if last["boot"] != self.boot else "service")
            self.store.event("controller_off", last["ts"], started, reason)
        # An outage that was open when the power went: it ended at the latest now.
        self.store.close_event("internet_off", self.now())
        log.info("time set from NTP, %s earlier readings got their time", fixed)

    def heartbeat(self, clean=False):
        if self.base is not None:
            self.store.set("heartbeat", {"ts": int(self.now()), "boot": self.boot, "clean": clean})

    async def run(self):
        while True:
            await self.check()
            await asyncio.sleep(CHECK_S if self.base is not None else 15)
