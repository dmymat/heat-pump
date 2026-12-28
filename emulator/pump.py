"""Emulated heat pump: speaks the same encrypted Midea V3 protocol as the real one.

The numbers come from a simple model of a house, a water tank and an inverter
compressor. They are invented; only the message format is real.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import time

from midealocal.packet_builder import PacketBuilder
from midealocal.security import MSGTYPE_ENCRYPTED_RESPONSE, LocalSecurity

DEVICE_ID = 150000000000001
TOKEN = hashlib.sha512(b"emulator token").digest()
KEY = hashlib.sha256(b"emulator key").digest()

ANSWERS = {1, 2, 4, 5, 7, 8, 9, 0x0A, 0x0C, 0x10}   # other types get no reply; 0x0C stands for an undocumented one


class House:
    """State of the simulated system. step(dt) moves it forward by dt seconds."""

    def __init__(self, t0, seed=1, cooling=False):
        self.t, self.rnd, self.cooling = t0, random.Random(seed), cooling
        self.room, self.tank, self.water = 21.0, 46.0, 33.0
        self.hz = 0.0
        self.p_in = self.p_out = 0.05
        self.e_in, self.e_out, self.run_s, self.run_min = 4321.0, 16850.0, 5_400_000, 0.0
        self.dhw = self.on = False
        self.off_since = -9999.0
        self.error = 0
        self.weather = 0.0
        self.outdoor = self._outdoor()

    def _outdoor(self):
        lt = time.localtime(self.t)
        hour = lt.tm_hour + lt.tm_min / 60
        base = 29 if self.cooling else 1.5
        return base + self.weather + 4 * math.sin((hour - 9) / 24 * 2 * math.pi)

    def step(self, dt):
        self.t += dt
        self.weather += self.rnd.gauss(0, 0.012) * math.sqrt(dt) - self.weather * dt / 400000
        self.outdoor = self._outdoor()
        hour = time.localtime(self.t).tm_hour
        shower = 6 <= hour < 8 or 19 <= hour < 22
        self.tank -= dt / 3600 * (0.25 + (3.2 if shower else 0))
        if self.tank < 43:
            self.dhw = True
        elif self.tank >= 48:
            self.dhw = False
        self.target = 48 + 5 if self.dhw else (12 if self.cooling else round(36 - 0.55 * self.outdoor))
        err = (self.room - 24) if self.cooling else (21.3 - self.room)
        if not self.on and self.t - self.off_since > 420 and (self.dhw or err > 0.15):
            self.on, self.run_min = True, 0.0
        elif self.on and not self.dhw and err < -0.25:
            self.on, self.off_since = False, self.t
        if self.error:
            self.on = False
        want = 0 if not self.on else 68 if self.dhw else max(24, min(80, 34 + 60 * err))
        self.hz += (want - self.hz) * min(1, dt / 90)
        if self.hz < 5:
            self.hz = 0.0
        lift = abs((self.water + 4) - (self.outdoor - 5)) if not self.cooling else abs(self.outdoor + 12 - self.water)
        self.cop = max(1.6, min(6.5, 0.42 * (self.water + 277) / max(lift, 12)))
        self.p_out = 0.082 * self.hz
        self.p_in = 0.05 + self.p_out / self.cop
        self.water += ((self.target if self.on else self.room + 3) - self.water) * min(1, dt / 700)
        to_house = 0 if self.dhw else self.p_out * (-1 if self.cooling else 1)
        self.tank += dt / 3600 * (self.p_out / 0.232 if self.dhw else 0)
        self.room += dt / 3600 * (to_house - 0.16 * (self.room - self.outdoor)) / 9
        self.e_in += self.p_in * dt / 3600
        self.e_out += self.p_out * dt / 3600
        if self.hz:
            self.run_s += dt
            self.run_min += dt / 60

    # -- wire format ---------------------------------------------------------
    def body(self, kind):
        b = bytearray(160 if kind == 0x10 else 27)
        b[0] = kind

        def t(i, v):
            b[i] = int(round(v)) & 0xFF

        def w(i, v, n=2):
            b[i:i + n] = int(round(v)).to_bytes(n, "big")
        if kind == 1:
            b[1], b[2] = 0x0D, 0x17
            b[4], b[5] = (2, 2) if self.cooling else (3, 3)
            t(6, self.target if not self.dhw else 36)
            b[7], b[8], b[9] = 30, 48, 42
            b[10:22] = bytes([55, 25, 25, 5, 55, 25, 25, 5, 60, 34, 60, 20])
            t(22, self.tank)
            b[23], b[24] = self.error, 0xE0
        elif kind == 4:
            run = self.hz > 0
            b[1] = (run and not self.dhw and not self.cooling) | (run and self.cooling and not self.dhw) << 1 \
                | (run and self.dhw) << 2
            w(2, self.e_in, 4), w(6, self.e_out, 4), t(10, self.outdoor)
            t(11, self.target)
            b[12], b[13], b[14] = 30, 48, 42
        elif kind == 5:
            b[2:10] = bytes([22, 0, 7, 0, 0, 0, 0, 0])
        elif kind == 7:
            b[2:6] = bytes([8, 0, 19, 0])
        elif kind == 9:
            b[2:5] = bytes([0x10, 23, 0])
        elif kind == 0x0A:
            w(2, self.run_min), w(4, self.run_s / 3600), w(6, self.run_s / 3600 * 1.1)
        elif kind == 0x10:
            flow = 1.05 if self.hz else 0.0
            dt = self.p_out / 1.163 / flow if flow else 0
            dt = -dt if self.cooling and not self.dhw else dt
            b[1], b[2], b[3] = round(self.hz), b[2], round(62 if self.hz else 0)
            t(7, self.outdoor - 6 if self.hz else self.outdoor), t(8, self.outdoor)
            t(9, self.water + 32 if self.hz else self.water)
            t(10, self.water - dt), t(11, self.water)
            b[12] = 0x7F
            b[17] = round(self.p_in * 4.3)
            w(18, 232), w(20, 180 if self.hz else 0)
            t(34, self.water)
            b[35] = 0x7F
            t(36, self.water - 2), t(37, self.water + 9), t(38, self.tank), t(39, self.room)
            b[40] = b[41] = 0x7F
            w(43, 2350 if self.hz else 1200), w(45, 720 if self.hz else 1150)
            t(47, self.outdoor - 3), t(52, self.outdoor + 18)
            b[49], b[50], b[51] = round(self.hz), round(self.p_in * 2.8), 36
            t(53, self.target), t(54, 30)
            w(55, flow * 100), w(58, self.p_out * 100)
            b[64] = 70 if self.hz else 0
            w(67, self.e_in, 4), w(71, self.e_out, 4), w(75, self.e_in * 0.8, 4), w(79, self.e_out * 0.83, 4)
            b[2], b[33], b[23], b[42] = 2 if self.cooling else 3, 0x40 if self.hz else 0, 1, 60
            w(83, self.p_in * 100), w(85, max(self.p_out - self.p_in, 0) * 100)
            b[96:118] = b"0000C3171H120FFAKE0001"
        return bytes(b)


def _frame(mtype, body):
    f = bytearray([0xAA, 10 + len(body), 0xC3, 0, 0, 0, 0, 0, 3, mtype]) + body
    f.append((~sum(f[1:]) + 1) & 0xFF)
    return bytes(f)


class Server:
    def __init__(self, house, refuse=()):
        self.house, self.refuse, self.silent = house, set(refuse), False
        self.writers = set()

    async def start(self, host="127.0.0.1", port=6444):
        self.srv = await asyncio.start_server(self._client, host, port)
        return self.srv.sockets[0].getsockname()[1]

    async def stop(self):
        self.srv.close()
        for w in list(self.writers):
            w.close()

    async def _client(self, r, w):
        sec, buf = LocalSecurity(), b""
        self.writers.add(w)
        try:
            hello = await r.readexactly(72)
            if hello[8:] != TOKEN:
                return
            plain = os.urandom(32)
            w.write(b"\x83\x70\x00\x40\x20\x01\x00\x00" + sec.aes_cbc_encrypt(plain, KEY) + hashlib.sha256(plain).digest())
            sec._tcp_key = bytes(a ^ b for a, b in zip(plain, KEY))

            def send(mtype, body):
                packet = PacketBuilder(DEVICE_ID, _frame(mtype, body)).finalize()
                w.write(sec.encode_8370(packet, MSGTYPE_ENCRYPTED_RESPONSE))
            while data := await r.read(4096):
                msgs, buf = sec.decode_8370(buf + data)
                for m in msgs:
                    q = sec.aes_decrypt(bytes(m[40:-16])) if len(m) > 56 else b""
                    if self.silent or len(q) < 11:
                        continue
                    if q[9] == 0xA0:
                        send(0xA0, bytes(20))
                    elif q[10] in ANSWERS and q[10] not in self.refuse:
                        send(3, self.house.body(q[10]))
                        if q[10] == 1:
                            send(4, self.house.body(4))
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.writers.discard(w)
            w.close()


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=6444)
    p.add_argument("--cooling", action="store_true")
    p.add_argument("--error", type=int, default=0, help="fault code, for example 69 = E8 water flow")
    a = p.parse_args()
    house = House(time.time(), cooling=a.cooling)
    house.error = a.error
    await Server(house).start(port=a.port)
    print(json.dumps({"device_id": DEVICE_ID, "ip": "127.0.0.1", "port": a.port, "protocol": 3,
                      "token": TOKEN.hex(), "key": KEY.hex()}), flush=True)
    while True:
        await asyncio.sleep(5)
        house.step(5)


if __name__ == "__main__":
    asyncio.run(main())
