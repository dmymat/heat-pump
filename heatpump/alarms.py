"""Turns readings into alarms. An alarm is an event row that stays open while it lasts."""
from .explain import error_parts

LOUD = {"pump_error", "pump_offline", "short_cycling"}
# Short enough for one line of the display (21 characters).
SHORT = {"pump_error": "Помилка помпи", "pump_offline": "Помпа не відповідає", "short_cycling": "Надто часті запуски",
         "backup_heater": "Працює дорогий тен"}
STORY = {"short_cycling": "Компресор надто часто вмикається. Це зношує його й марнує струм. Допоможе прохолодніша вода в трубах.",
         "backup_heater": "Помпі не вистачає сили, увімкнувся електричний тен. Він бере втричі більше струму на те саме тепло."}


def error_text(code):
    name, what, _ = error_parts(code)
    return f"{name}: {what}"


class Alarms:
    def __init__(self, store, max_starts=6, offline_after=300):
        self.store, self.max_starts, self.offline_after = store, max_starts, offline_after
        self.muted = set()
        self._offline_since = None
        self._was_on = None
        self._starts = []

    def update(self, now, r, online):
        """Compare the newest reading with open alarms. Returns the active ones."""
        want = {}
        if online:
            self._offline_since = None
            if r.get("error_code"):
                want["pump_error"] = error_text(r["error_code"])
            if r.get("run_ibh"):
                want["backup_heater"] = ""
            on = bool(r.get("comp_hz"))
            if on and self._was_on is False:
                self._starts.append(now)
            self._was_on = on
        else:
            self._offline_since = self._offline_since or now
            if now - self._offline_since >= self.offline_after:
                want["pump_offline"] = ""
            # What we knew about the pump is unknown now; keep its alarms as they are.
            for kind in ("pump_error", "backup_heater"):
                if ev := self.store.open_event(kind):
                    want[kind] = ev[2]
        self._starts = [t for t in self._starts if now - t < 3600]
        if len(self._starts) > self.max_starts:
            want["short_cycling"] = f"{len(self._starts)} за годину"

        for kind in SHORT:
            ev = self.store.open_event(kind)
            if ev and (kind not in want or want[kind] != ev[2] and kind == "pump_error"):
                self.store.close_event(kind, now)
                self.muted.discard(kind)
                ev = None
            if kind in want and not ev:
                start = self._offline_since if kind == "pump_offline" else now
                self.store.event(kind, start, detail=want[kind])
        return want

    def loud(self, active):
        return [k for k in active if k in LOUD and k not in self.muted]
