"""Pages and menu for the 128x64 display: Ukrainian, plain words, three buttons (up, ok, down)."""
import asyncio
import struct
import time
from datetime import datetime
from pathlib import Path

from . import explain
from .alarms import SHORT, STORY

SLEEP_S = 120   # OLED pixels wear out, so the screen turns off by itself
PART_S = 4      # a long explanation is shown in parts, this many seconds each


class Canvas:
    """128 columns of 64 pixels; one number per column, bit 0 is the top pixel."""

    def __init__(self):
        self.cols = [0] * 128

    def put(self, x, mask, on=1):
        if 0 <= x < 128:
            mask &= 2**64 - 1
            self.cols[x] = self.cols[x] | mask if on else self.cols[x] & ~mask

    def box(self, x0, y0, x1, y1):
        for x in range(x0, x1 + 1):
            self.put(x, ((1 << y1 - y0 + 1) - 1) << y0)


class Font:
    """Linux console font (PSF2): crisp fixed-size letters, Ukrainian included."""

    def __init__(self, name):
        raw = (Path(__file__).parent / "fonts" / name).read_bytes()
        _, _, head, _, count, size, self.h, self.w = struct.unpack("<8I", raw[:32])
        step = size // self.h
        self.glyphs = {}
        for i, names in enumerate(raw[head + count * size:].split(b"\xff")[:count]):
            data = raw[head + i * size:head + (i + 1) * size]
            rows = [int.from_bytes(data[y * step:(y + 1) * step], "big") for y in range(self.h)]
            cols = [sum((r >> step * 8 - 1 - x & 1) << y for y, r in enumerate(rows)) for x in range(self.w)]
            for ch in names.split(b"\xfe")[0].decode():
                self.glyphs[ch] = cols

    def draw(self, c, x, y, text, align="l", fill=1):
        text = text.replace("ʼ", "'").replace("−", "-")
        x = int(x - {"l": 0, "r": 1, "m": 0.5}[align] * len(text) * self.w)
        for i, ch in enumerate(text):
            for j, mask in enumerate(self.glyphs.get(ch) or self.glyphs["?"]):
                c.put(x + i * self.w + j, mask << y, fill)


SMALL, BIG = Font("Terminus12x6.psf"), Font("TerminusBold22x11.psf")
COLS = 128 // SMALL.w


def wrap(text, width=COLS):
    lines = [""]
    for word in text.split():
        if len(lines[-1]) + len(word) + 1 > width and lines[-1]:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def fmt(v, unit="", digits=0):
    return "--" if v is None else f"{v:.{digits}f}{unit}".replace(".", ",")


class Ui:
    PAGES = ("now", "why", "power", "today", "link")
    MENU = (("mute", "Вимкнути сигнал"), ("read", "Опитати помпу"), ("push", "Надіслати дані"),
            ("reboot", "Перезапустити"), ("", "Назад"))

    def __init__(self, act):
        self.act = act              # called with a menu item id, returns a short reply
        self.page, self.menu = 0, None
        self.note = ("", 0)
        self.alarms = []
        self.touched = self.page_at = time.monotonic()
        self.pressed = asyncio.Event()

    def press(self, name):
        self.pressed.set()
        asleep = not self.awake()
        self.touched = time.monotonic()
        if asleep:
            return                  # the first press only wakes the screen
        step = {"up": -1, "down": 1}.get(name, 0)
        if self.menu is None:
            if step:
                self._open((self.page + step) % len(self.PAGES))
            else:
                self.menu = 0
        elif step:
            self.menu = (self.menu + step) % len(self.MENU)
        else:
            item, self.menu = self.MENU[self.menu][0], None
            if item:
                self.note = (self.act(item), time.monotonic() + 3)

    def _open(self, page):
        self.page, self.page_at = page, time.monotonic()

    def awake(self, alarm=False):
        return alarm or time.monotonic() - self.touched < SLEEP_S

    def draw(self, st):
        d = Canvas()
        if set(st["alarms"]) - set(self.alarms):
            self._open(1)           # a new problem: show the explanation at once
        self.alarms = st["alarms"]
        if self.note[1] > time.monotonic():
            SMALL.draw(d, 64, 26, self.note[0], "m")
            return d
        if self.menu is not None:
            for i, (_, label) in enumerate(self.MENU):
                y = 2 + i * 12
                if i == self.menu:
                    d.box(0, y, 127, y + 11)
                SMALL.draw(d, 4, y, label, fill=int(i != self.menu))
            return d
        r, name = st["r"] if st["online"] else {}, self.PAGES[self.page]
        title = {"now": explain.headline(r), "why": explain.headline(r), "power": "Струм і тепло",
                 "today": "Сьогодні", "link": "Звʼязок"}[name]
        d.box(0, 0, 127, 11)
        SMALL.draw(d, 2, 0, title, fill=0)
        SMALL.draw(d, 127, 0, st["time"], "r", 0)
        getattr(self, "_" + name)(d, r, st)
        return d

    def _rows(self, d, rows):
        for i, (a, b) in enumerate(rows):
            SMALL.draw(d, 0, 15 + i * 12, a)
            SMALL.draw(d, 128, 15 + i * 12, b, "r")

    def _now(self, d, r, st):
        for x, a, label, key in ((0, "l", "Труби", "water_out"), (62, "m", "Бойлер", "tank_temp"),
                                 (128, "r", "Надворі", "outdoor_temp")):
            SMALL.draw(d, x, 14, label, a)
            BIG.draw(d, x, 26, fmt(r.get(key), "°"), a)
        if st["alarms"]:
            d.box(0, 51, 127, 63)
            SMALL.draw(d, 64, 51, SHORT[st["alarms"][0]], "m", 0)
        else:
            SMALL.draw(d, 64, 51, "Усе добре" if r else "Чекаю на помпу", "m")

    def _why(self, d, r, st):
        extra = [STORY[a] for a in st["alarms"] if a in STORY]
        lines = wrap(" ".join([explain.story(r), *extra]))
        parts = [lines[i:i + 4] for i in range(0, len(lines), 4)]
        n = int((time.monotonic() - self.page_at) / PART_S) % len(parts)
        for i, line in enumerate(parts[n]):
            SMALL.draw(d, 0, 14 + i * 12, line)
        if len(parts) > 1:          # a thin bar on the right shows which part this is
            h = 48 // len(parts)
            d.box(127, 15 + n * h, 127, 13 + (n + 1) * h)

    def _power(self, d, r, st):
        used, heat = r.get("power_in"), r.get("heat_kw")
        top = max(used or 0, heat or 0, 0.1)
        for y, label, v in ((14, "Бере струму", used), (31, "Дає тепла", heat)):
            SMALL.draw(d, 0, y, label)
            SMALL.draw(d, 128, y, fmt(v, " кВт", 1), "r")
            d.box(0, y + 12, max(1, round(127 * (v or 0) / top)), y + 14)
        cop = r.get("cop")
        SMALL.draw(d, 64, 51, f"Вигода {fmt(cop, '', 1)}: {explain.benefit(cop)}" if cop else "Компресор стоїть", "m")

    def _today(self, d, r, st):
        t = st["today"]
        self._rows(d, [("Струм", fmt(t.get("kwh_in"), " кВт·год", 1)), ("Тепло", fmt(t.get("kwh_out"), " кВт·год", 1)),
                       ("Вигода", fmt(t.get("cop"), "", 1)), ("Запусків", fmt(t.get("starts")))])

    def _link(self, d, r, st):
        pushed = datetime.fromtimestamp(st["last_push"], st["tz"]).strftime("%H:%M") if st["last_push"] else "ще ні"
        self._rows(d, [("Помпа", "на звʼязку" if st["online"] else "мовчить"),
                       ("Інтернет", "є" if st["internet"] else "немає"), ("Надіслано", pushed), ("IP", st["ip"])])
