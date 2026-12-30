"""Weather outside from open-meteo.com: free, no account. Only the name of the place and its coordinates are sent."""
import asyncio
import logging
import time

import aiohttp

log = logging.getLogger("weather")
FIND = "https://geocoding-api.open-meteo.com/v1/search"
ASK = "https://api.open-meteo.com/v1/forecast"
EVERY_S, RETRY_S, FRESH_S = 900, 120, 3600
# our key -> name in the service; units are set in fields.py
NOW = {"wx_temp": "temperature_2m", "wx_feels": "apparent_temperature", "wx_rh": "relative_humidity_2m",
       "wx_dew": "dew_point_2m", "wx_wind": "wind_speed_10m", "wx_gust": "wind_gusts_10m",
       "wx_wind_dir": "wind_direction_10m", "wx_sun": "shortwave_radiation", "wx_clouds": "cloud_cover",
       "wx_precip": "precipitation", "wx_snow": "snowfall", "wx_pressure": "pressure_msl", "wx_code": "weather_code"}
WORDS = {0: "ясно", 1: "майже ясно", 2: "хмаринки", 3: "хмарно", 45: "туман", 48: "туман", 56: "крижана мряка",
         57: "крижана мряка", 61: "невеликий дощ", 63: "дощ", 65: "сильний дощ", 66: "крижаний дощ", 67: "крижаний дощ",
         71: "невеликий сніг", 73: "сніг", 75: "сильний сніг", 77: "снігова крупа", 85: "снігопад", 86: "снігопад",
         **dict.fromkeys((51, 53, 55), "мряка"), **dict.fromkeys((80, 81, 82), "злива"),
         **dict.fromkeys((95, 96, 99), "гроза")}


def words(code):
    return WORDS.get(code, "") if code is not None else ""


class Weather:
    def __init__(self, place=""):
        self.place, self.found, self.at = place, "", None      # at: (latitude, longitude)
        self.now, self.days, self.error = {}, [], ""
        self.asked = 0
        self.changed = asyncio.Event()

    def move(self, place):
        if place != self.place:
            self.place, self.found, self.at, self.now, self.days, self.error = place, "", None, {}, [], ""
            self.changed.set()

    def values(self):
        """Measured values for the readings; nothing if the last answer is too old."""
        return dict(self.now) if self.now and time.monotonic() - self.asked < FRESH_S else {}

    def status(self):
        return {"place": self.place, "found": self.found, "error": self.error, "days": self.days}

    async def _get(self, http, url, **params):
        async with http.get(url, params=params) as r:
            r.raise_for_status()
            return await r.json()

    async def fetch(self, http):
        place = self.place
        if self.at is None:
            hits = (await self._get(http, FIND, name=place, count=1, language="uk")).get("results")
            if not hits:
                raise ValueError("такого місця не знайдено")
            p = hits[0]
            self.at = p["latitude"], p["longitude"]
            self.found = ", ".join(dict.fromkeys(x for x in (p["name"], p.get("admin3"), p.get("country")) if x))
        a = await self._get(http, ASK, latitude=self.at[0], longitude=self.at[1], current=",".join(NOW.values()),
                            daily="temperature_2m_min,temperature_2m_max,weather_code", forecast_days=2,
                            timezone="auto", wind_speed_unit="ms")
        if place != self.place:                 # changed while we were waiting
            return
        cur, d = a["current"], a["daily"]
        self.now = {k: cur[n] for k, n in NOW.items() if cur.get(n) is not None}
        self.days = [{"min": lo, "max": hi, "code": c} for lo, hi, c in
                     zip(d["temperature_2m_min"], d["temperature_2m_max"], d["weather_code"])]
        self.asked, self.error = time.monotonic(), ""

    async def run(self):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as http:
            while True:
                pause = EVERY_S
                self.changed.clear()
                if self.place:
                    try:
                        await self.fetch(http)
                    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as e:
                        if not self.error:
                            log.warning("no weather: %r", e)
                        self.error = str(e) if type(e) is ValueError else "сервіс погоди не відповідає"
                        pause = RETRY_S
                try:
                    await asyncio.wait_for(self.changed.wait(), pause)
                except TimeoutError:
                    pass
