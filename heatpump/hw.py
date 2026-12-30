"""Display, buttons, buzzer and room sensor. Every part is optional: a missing one is skipped.

Buttons, buzzer and DHT11 are handled by kernel drivers (see deploy/config.txt),
so no GPIO library is needed.
"""
import asyncio
import glob
import itertools
import logging
import struct
import time
from pathlib import Path

log = logging.getLogger("hw")
KEYS = {103: 11, 28: 13, 108: 15}              # Linux key code set in deploy/config.txt -> pin of the button
# What the buttons on pins 11, 13, 15 do; the setting "buttons" is a number in this list
LAYOUTS = list(itertools.permutations(("up", "ok", "down")))
BUZZER = Path("/sys/class/pwm/pwmchip0/pwm0")   # GPIO 18; exported by the udev rule
EVENT = struct.Struct("@llHHi")                # struct input_event


class Oled:
    """1.3" 128x64 I2C display. SH1106 has 132 columns, SSD1306 has 128."""

    INIT = (0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40, 0xAD, 0x8B, 0xA1, 0xC8, 0xDA, 0x12,
            0x81, 0x60, 0xD9, 0x22, 0xDB, 0x35, 0xA4, 0xA6)

    def __init__(self, chip="sh1106", addr=0x3C, bus=None):
        if bus is None:
            from smbus2 import SMBus
            bus = SMBus(1)
        self.bus, self.addr, self.shift = bus, addr, 2 if chip == "sh1106" else 0
        init = list(self.INIT)
        if chip != "sh1106":                   # SSD1306: charge pump command and page addressing
            i = init.index(0xAD)
            init[i:i + 2] = [0x8D, 0x14, 0x20, 0x02]
        self._cmd(*init)
        self._sent = [None] * 8

    def _cmd(self, *c):
        for x in c:
            self.bus.write_byte_data(self.addr, 0x00, x)

    def power(self, on):
        self._cmd(0xAF if on else 0xAE)        # sent every time: this is how a lost display is noticed

    def show(self, canvas):
        """Send the picture; unchanged rows are skipped."""
        columns = [c.to_bytes(8, "little") for c in canvas.cols]
        for page in range(8):
            row = bytes(c[page] for c in columns)
            if row == self._sent[page]:
                continue
            self._sent[page] = None            # stays unset if the wire fails half way
            self._cmd(0xB0 | page, self.shift & 0x0F, 0x10 | self.shift >> 4)
            for i in range(0, 128, 32):
                self.bus.write_i2c_block_data(self.addr, 0x40, list(row[i:i + 32]))
            self._sent[page] = row


class Buttons:
    """Reads key presses from the kernel gpio-keys driver, which also removes contact bounce."""

    def __init__(self, on_press, pattern="/dev/input/heatpump-*"):
        self.on_press, self.layout = on_press, 0
        self.held = {}                          # key code -> timer that repeats a held button
        self.files = [open(p, "rb", buffering=0) for p in glob.glob(pattern)]
        if not self.files:
            raise FileNotFoundError(pattern)

    def start(self):
        for f in self.files:
            asyncio.get_running_loop().add_reader(f, self._read, f)

    def _read(self, f):
        data = f.read(EVENT.size * 16)
        for _, _, kind, code, value in EVENT.iter_unpack(data):
            if kind == 1 and code in self.held:
                self.held.pop(code).cancel()
            if kind == 1 and value == 1 and code in KEYS:
                name = LAYOUTS[self.layout][(KEYS[code] - 11) // 2]
                log.info("button on pin %d: %s", KEYS[code], name)
                self.on_press(name)
                if name != "ok":
                    self._again(code, name, 0.5)

    def _again(self, code, name, delay):
        def fire():
            self.on_press(name)
            self._again(code, name, 0.15)
        self.held[code] = asyncio.get_running_loop().call_later(delay, fire)


def tone(hz, on):
    """The module sounds while its input is LOW, so silence means a constantly high output (duty = period).

    A passive buzzer needs a square wave of `hz`; an active one (hz = 0) needs a steady low level.
    """
    period = round(1e9 / (hz or 2700))
    duty = (period // 2 if hz else 0) if on else period
    if int((BUZZER / "duty_cycle").read_text()) > period:      # the kernel refuses duty > period
        (BUZZER / "duty_cycle").write_text(str(period))
    (BUZZER / "period").write_text(str(period))
    (BUZZER / "duty_cycle").write_text(str(duty))


async def beep(hz=2700, times=3):
    if BUZZER.exists():
        try:
            for _ in range(times):
                tone(hz, True)
                await asyncio.sleep(0.12)
                tone(hz, False)
                await asyncio.sleep(0.15)
        finally:
            tone(hz, False)


def read_dht11():
    """Kernel driver (dtoverlay=dht11). Single failed reads are normal, so try a few times."""
    for path in glob.glob("/sys/bus/iio/devices/iio:device*/in_temp_input"):
        for _ in range(4):
            try:
                with open(path) as t, open(path.replace("in_temp", "in_humidityrelative")) as h:
                    return {"room_temp": int(t.read()) / 1000, "room_rh": int(h.read()) / 1000}
            except OSError:
                time.sleep(1.1)
    return {}


def optional(name, make):
    try:
        return make()
    except Exception as e:  # any driver error means "not connected"; the logger must keep running
        log.warning("%s not available: %s", name, e)
        return None
