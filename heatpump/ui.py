"""Pages and menu for the 128x64 display: Ukrainian, plain words, three buttons (up, ok, down)."""
import asyncio
import struct
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import segno

from . import explain, net, weather
from .alarms import SHORT, STORY
from .fields import FIELDS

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


@lru_cache(4)
def qr(text):
    return [bytes(row) for row in segno.make(text, micro=False, error="l", boost_error=False).matrix]


def fmt(v, unit="", digits=0):
    return "--" if v is None else f"{v:.{digits}f}{unit}".replace(".", ",")


def pretty(f, v):
    if f.unit == "0/1":
        return "так" if v else "ні"
    text = f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",") if isinstance(v, float) else str(v)
    return f"{text} {f.unit}".strip()


def span(a, b):
    return f"{a:.0f}…{b:.0f}°"


BACK = "‹ Назад"
MENUS = {
    "main": ("Меню", [("Що відбувається", "why"), ("Температури", "temps"), ("Погода", "weather"), ("Струм і тепло", "energy"),
                      ("Усі значення", "all"), ("Звʼязок і паролі", "link"), ("Дії", "actions"), ("‹ На головну", None)]),
    "actions": ("Дії", [("Опитати помпу", "!read"), ("Надіслати дані", "!push"), ("Вимкнути сигнал", "!mute"),
                        ("Перевірити базер", "!beep"), ("Перезапустити", "reboot"), (BACK, None)]),
    "reboot": ("Перезапустити?", [("Ні", None), ("Так, перезапустити", "!reboot")]),
}
TEMPS = ("water_out", "water_in", "zone1_target", "tank_temp", "dhw_target", "outdoor_temp", "wx_temp", "ta_room", "room_temp")


class Ui:
    """Cards turned with up/down. OK opens the menu; inside it up/down moves or scrolls and OK opens or goes back."""
    PAGES = ("now", "why", "power", "today", "weather")
    HOME_S = 120                    # an abandoned menu closes by itself

    def __init__(self, act):
        self.act = act              # called with an action id, returns a short reply
        self.page = 0
        self.stack = []             # open menus and texts: [name, position, already scrolled]
        self.last = None            # last state drawn; the menu needs it to know what it contains
        self.note = ("", 0)
        self.alarms = []
        self.sleep_s = 0            # 0: the screen never turns off
        self.touched = self.page_at = time.monotonic()
        self.pressed = asyncio.Event()

    # -- buttons --------------------------------------------------------------------
    def press(self, name):
        self.pressed.set()
        asleep = not self.awake()
        self.touched = time.monotonic()
        if asleep:
            return                  # the first press only wakes the screen
        if self.note[1] > time.monotonic():
            self.note = ("", 0)     # a message is closed by any button
            return
        step = {"up": -1, "down": 1}.get(name, 0)
        if not self.stack:
            if step:
                self._open((self.page + step) % len(self.PAGES))
            else:
                self.stack = [["main", 0, False]]
            return
        top = self.stack[-1]
        menu = self._menu(top[0])
        if step:
            size = len(menu[1]) if menu else max(1, len(self._text(top[0])[1]) - 3)
            top[1] = (top[1] + step) % size if menu else min(max(top[1] + step, 0), size - 1)
            top[2] = True
            return
        target = menu[1][top[1]][1] if menu else None
        if target is None:
            self.stack.pop()
        elif target.startswith("!"):
            if top[0] == "reboot":
                self.stack.pop()
            self.note = (self.act(target[1:]), time.monotonic() + 3)
        else:
            self.stack.append([target, 0, False])

    def _open(self, page):
        self.page, self.page_at = page, time.monotonic()

    def awake(self, alarm=False):
        return alarm or not self.sleep_s or time.monotonic() - self.touched < self.sleep_s

    # -- what the menu contains -----------------------------------------------------
    def _values(self):
        return self.last["r"] if self.last else {}

    def _menu(self, name):
        """(title, [(label, target)]) or None if the name is a text."""
        if name == "all":
            groups = dict.fromkeys(f.group for f in FIELDS if f.key in self._values())
            return "Усі значення", [*((g, "=" + g) for g in groups), (BACK, None)]
        return MENUS.get(name)

    def _text(self, name):
        """(title, rows on the screen as (left, right))."""
        st = self.last
        r = self._values()
        if name.startswith("="):
            title, rows = name[1:], [(f.label, pretty(f, r[f.key])) for f in FIELDS if f.group == name[1:] and f.key in r]
        else:
            title = dict((t, label) for label, t in MENUS["main"][1])[name]
            rows = getattr(self, "_text_" + name)(st, r) if st else []
        out = []
        for row in rows:
            if isinstance(row, str):
                out += [(line, "") for line in wrap(row)]
                continue
            lines = wrap(row[0])
            if len(lines[-1]) + len(row[1]) + 1 > COLS:
                lines.append("")
            out += [*((line, "") for line in lines[:-1]), (lines[-1], row[1])]
        return title, out or [("Поки немає даних", "")]

    def _text_why(self, st, r):
        if not st["paired"]:
            return ["Помпу ще не підключено, тому показую лише погоду й кімнату.",
                    f"Щоб підключити, відкрий у телефоні {st['ip']}"]
        r = r if st["online"] else {}
        return [explain.headline(r) + ".", explain.story(r), *(STORY[a] for a in st["alarms"] if a in STORY)]

    def _text_temps(self, st, r):
        names = {"water_out": "У труби", "water_in": "Повертається", "zone1_target": "Задано трубам", "tank_temp": "Бойлер",
                 "dhw_target": "Задано бойлеру", "outdoor_temp": "Надворі, помпа", "wx_temp": "Надворі, прогноз",
                 "ta_room": "Кімната, пульт", "room_temp": "Біля контролера"}
        return [(names[k], fmt(r[k], "°", 1 if isinstance(r[k], float) else 0)) for k in TEMPS if r.get(k) is not None]

    def _text_weather(self, st, r):
        w = st["weather"]
        if "wx_temp" not in r:
            return [f"Погода: {w['error']}." if w["error"] else "Чекаю на відповідь сервісу погоди." if w["place"]
                    else "Вкажи місто в налаштуваннях панелі, і тут буде погода."]
        rows = [w["found"], weather.words(r.get("wx_code")).capitalize()]
        rows += [(f.label, pretty(f, r[f.key])) for f in FIELDS if f.group == "Погода" and f.key in r and f.key != "wx_code"]
        for label, d in zip(("Сьогодні", "Завтра"), w["days"]):
            rows += [(label, span(d["min"], d["max"])), ("", weather.words(d["code"]))]
        return [x for x in rows if x]

    def _text_energy(self, st, r):
        t = st["today"]
        return ["Зараз:", ("Бере струму", fmt(r.get("power_in"), " кВт", 2)), ("Дає тепла", fmt(r.get("heat_kw"), " кВт", 2)),
                ("Вигода (COP)", fmt(r.get("cop"), "", 1)), "Сьогодні:", ("Струм", fmt(t.get("kwh_in"), " кВт·год", 1)),
                ("Тепло", fmt(t.get("kwh_out"), " кВт·год", 1)), ("Вигода (COP)", fmt(t.get("cop"), "", 1)),
                ("Запусків", fmt(t.get("starts"))), "Вигода 3 означає: з 1 кВт·год струму вийшло 3 кВт·год тепла."]

    def _text_link(self, st, r):
        pushed = datetime.fromtimestamp(st["last_push"], st["tz"]).strftime("%H:%M") if st["last_push"] else "ще ні"
        pump = "на звʼязку" if st["online"] else "мовчить" if st["paired"] else "не додано"
        return [("Помпа", pump), ("Wi-Fi", st["net"].get("ssid") or "немає"), ("Інтернет", "є" if st["internet"] else "немає"),
                ("Дані надіслано", pushed), "Панель для телефона:", ("", st["ip"]), ("Пароль", st["panel_password"]),
                ("Версія", st["version"])]

    # -- drawing --------------------------------------------------------------------
    def draw(self, st):
        d, now = Canvas(), time.monotonic()
        self.last = st
        if set(st["alarms"]) - set(self.alarms):
            self.stack = []
            self._open(1)           # a new problem: show the explanation at once
        self.alarms = st["alarms"]
        if self.stack and now - self.touched > self.HOME_S:
            self.stack = []
        if self.note[1] > now:
            lines = wrap(self.note[0])
            for i, line in enumerate(lines):
                SMALL.draw(d, 64, 32 - 6 * len(lines) + 12 * i, line, "m")
            return d
        if self.stack:
            self._draw_open(d, *self.stack[-1])
            return d
        if st["net"]["mode"] in ("ap", "joining"):
            self._setup(d, st)
            return d
        r, name = st["r"] if st["online"] else {}, self.PAGES[self.page]
        head = explain.headline(r) if st["paired"] else "Без помпи"
        self._head(d, {"now": head, "why": "Що відбувається", "power": "Струм і тепло", "today": "Сьогодні", "weather": "Погода"}[name],
                   f"{self.page + 1}/{len(self.PAGES)}" if self.page else st["time"])
        getattr(self, "_" + name)(d, r, st)
        return d

    def _head(self, d, title, right=""):
        d.box(0, 0, 127, 11)
        SMALL.draw(d, 2, 0, title[:COLS - len(right) - 1 if right else COLS], fill=0)
        SMALL.draw(d, 127, 0, right, "r", 0)

    def _hint(self, d, text):
        """What the buttons do now."""
        d.box(0, 50, 127, 50)
        SMALL.draw(d, 64, 52, text, "m")

    def _draw_open(self, d, name, pos, moved):
        """An open menu or text. The hint gives its place to one more line after the first press."""
        menu = self._menu(name)
        title, rows = menu or self._text(name)
        room = 4 if moved else 3
        if menu:
            pos = min(pos, len(rows) - 1)
            self.stack[-1][1] = pos                 # the list may get shorter while it is open
            first = max(0, min(pos - 1, len(rows) - room))
        else:
            first = max(0, min(pos, len(rows) - room))
        self._head(d, title, f"{pos + 1}/{len(rows)}" if menu else "")
        for i, row in enumerate(rows[first:first + room]):
            y = 13 + i * 12
            if menu:
                chosen = first + i == pos
                if chosen:
                    d.box(0, y, 124, y + 11)
                SMALL.draw(d, 4, y, row[0], fill=int(not chosen))
            else:
                SMALL.draw(d, 0, y, row[0])
                SMALL.draw(d, 125, y, row[1], "r")
        if len(rows) > room:                        # scroll bar: a dotted track with a solid part
            top, high = 13, 12 * room
            for y in range(top, top + high, 3):
                d.put(127, 1 << y)
            size = max(6, high * room // len(rows))
            y = top + (high - size) * first // (len(rows) - room)
            d.box(126, y, 127, y + size - 1)
        if not moved:
            self._hint(d, "▲▼ вибір  OK відкрити" if menu else "▲▼ гортати  OK назад" if len(rows) > 3 else "OK назад")

    def _setup(self, d, st):
        """Our own Wi-Fi is open: show how to get in. First the network, then the page."""
        n = st["net"]
        if n["mode"] == "joining":
            for i, line in enumerate(wrap(f"Підключаюся до {n['ssid']}")[:4]):
                SMALL.draw(d, 0, 14 + i * 12, line)
            return
        if n["clients"]:
            code, lines = f"http://{net.AP_IP}/wifi", ("Тепер", "відкрий", "у телефоні", net.AP_IP)
        else:
            code = f"WIFI:T:WPA;S:{net.AP_SSID};P:{st['ap_password']};;"
            lines = (*(("Не вийшло.", "Ще раз:") if n["error"] else ("Скануй або", "підключись")), net.AP_SSID, "пароль",
                     st["ap_password"])
        m = qr(code)
        px = 60 // len(m)
        edge = (64 - px * len(m)) // 2
        d.box(0, 0, 63, 63)
        for y, row in enumerate(m):
            for x, dark in enumerate(row):
                if dark:
                    for i in range(px):
                        d.put(edge + x * px + i, ((1 << px) - 1) << edge + y * px, 0)
        for i, line in enumerate(lines):
            SMALL.draw(d, 67, 2 + i * 12, line)

    def _now(self, d, r, st):
        if not st["paired"]:
            for i, line in enumerate(("Щоб додати помпу,", "відкрий у телефоні", st["ip"])):
                SMALL.draw(d, 64, 13 + i * 12, line, "m")
            self._hint(d, "▲▼ далі  OK меню")
            return
        for x, a, label, key in ((0, "l", "Труби", "water_out"), (62, "m", "Бойлер", "tank_temp"),
                                 (128, "r", "Надворі", "outdoor_temp")):
            SMALL.draw(d, x, 13, label, a)
            BIG.draw(d, x, 25, fmt(r.get(key), "°"), a)
        if st["alarms"]:
            d.box(0, 51, 127, 63)
            SMALL.draw(d, 64, 51, SHORT[st["alarms"][0]], "m", 0)
        else:
            self._hint(d, "▲▼ далі  OK меню" if int(time.monotonic() / PART_S) % 2 or not r else "Усе добре")

    def _why(self, d, r, st):
        lines = [x for row in self._text_why(st, st["r"]) for x in wrap(row)]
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
        SMALL.draw(d, 64, 51, f"Вигода {fmt(cop, '', 1)}: {explain.benefit(cop)}" if cop else "Компресор стоїть" if r
                   else "Помпа мовчить", "m")

    def _today(self, d, r, st):
        t = st["today"]
        for i, (a, b) in enumerate((("Струм", fmt(t.get("kwh_in"), " кВт·год", 1)), ("Тепло", fmt(t.get("kwh_out"), " кВт·год", 1)),
                                    ("Вигода", fmt(t.get("cop"), "", 1)), ("Запусків", fmt(t.get("starts"))))):
            SMALL.draw(d, 0, 15 + i * 12, a)
            SMALL.draw(d, 128, 15 + i * 12, b, "r")

    def _weather(self, d, r, st):
        r, days = st["r"], st["weather"]["days"]
        if "wx_temp" not in r:
            for i, line in enumerate(wrap(self._text_weather(st, r)[0])[:4]):
                SMALL.draw(d, 0, 14 + i * 12, line)
            return
        BIG.draw(d, 0, 14, fmt(r["wx_temp"], "°"))
        SMALL.draw(d, 128, 13, weather.words(r.get("wx_code")), "r")
        SMALL.draw(d, 128, 25, f"вітер {fmt(r.get('wx_wind'))} м/с", "r")
        for y, label, day in zip((39, 51), ("Сьогодні", "Завтра"), days):
            SMALL.draw(d, 0, y, label)
            SMALL.draw(d, 128, y, span(day["min"], day["max"]), "r")
