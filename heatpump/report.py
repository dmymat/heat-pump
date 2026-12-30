"""Builds what gets published: columns for charts and AI, and a plain daily summary."""
from datetime import datetime, timedelta

from . import explain
from .fields import FIELDS
from .official import PREFIX



def field_info(keys=()):
    """What every key means. Keys from Midea's protocol file have only their official names."""
    known = [{"key": f.key, "label": f.label, "unit": f.unit, "group": f.group} for f in FIELDS]
    return known + [{"key": k, "label": k.removeprefix(PREFIX), "unit": "", "group": "Офіційна карта Midea"}
                    for k in sorted(keys) if k.startswith(PREFIX)]


def day_bounds(day, tz):
    start = datetime.combine(day, datetime.min.time(), tz)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def columns(rows):
    """[(ts, {..})] -> {"t": [...], "v": {key: [...]}}; keys that never appear are left out."""
    seen = set().union(*(d for _, d in rows))
    keys = [f["key"] for f in field_info(seen) if f["key"] in seen]
    return {"t": [t for t, _ in rows], "v": {k: [d.get(k) for _, d in rows] for k in keys}}


def _avg(xs):
    return round(sum(xs) / len(xs), 1) if xs else None


def summary(day, rows, events, bounds):
    """One day in numbers a person can read."""
    def col(k):
        return [d[k] for _, d in rows if d.get(k) is not None]

    def grew(k):
        c = col(k)
        return max(c[-1] - c[0], 0) if len(c) > 1 else None

    # Counters step in whole kWh, so short days are taken from power instead.
    def integral(k):
        total = 0.0
        for (t0, a), (t1, b) in zip(rows, rows[1:]):
            if t1 - t0 <= 300 and a.get(k) is not None:
                total += a[k] * (t1 - t0) / 3600
        return round(total, 2)

    minutes = {k: 0.0 for k in ("run_heating", "run_cooling", "run_dhw", "run_ibh", "comp_hz")}
    starts = 0
    for (t0, a), (t1, b) in zip(rows, rows[1:]):
        for k in minutes:
            if a.get(k) and t1 - t0 <= 300:
                minutes[k] += (t1 - t0) / 60
        starts += a.get("comp_hz") == 0 and bool(b.get("comp_hz"))

    lo, hi = bounds
    end = min(hi, rows[-1][0]) if rows else hi

    def lasted(kind):
        return round(sum(max(0, min(e["end"] or end, hi) - max(e["start"], lo))
                         for e in events if e["kind"] == kind) / 60)

    used = integral("power_in")
    made = round(used + integral("power_renew"), 2)
    return {
        "day": day.isoformat(), "samples": len(rows),
        "kwh_in": used, "kwh_out": made, "cop": round(made / used, 2) if used >= 0.5 else None,
        "counter_in": grew("energy_in"), "counter_out": grew("energy_out"),
        "outdoor_avg": _avg(col("outdoor_temp")), "outdoor_min": min(col("outdoor_temp"), default=None),
        "outdoor_max": max(col("outdoor_temp"), default=None),
        "wx_avg": _avg(col("wx_temp")), "wx_min": min(col("wx_temp"), default=None), "wx_max": max(col("wx_temp"), default=None),
        "wind_avg": _avg(col("wx_wind")), "sun_kwh_m2": round(integral("wx_sun") / 1000, 2) if col("wx_sun") else None,
        "precip_mm": round(integral("wx_precip") * 4, 1) if col("wx_precip") else None,       # the value is for 15 minutes
        "supply_avg": _avg([d["water_out"] for _, d in rows if d.get("comp_hz") and d.get("water_out") is not None]),
        "starts": starts, "comp_min": round(minutes["comp_hz"]),
        "heat_min": round(minutes["run_heating"]), "cool_min": round(minutes["run_cooling"]),
        "dhw_min": round(minutes["run_dhw"]), "ibh_min": round(minutes["run_ibh"]),
        "off_min": lasted("controller_off"), "net_off_min": lasted("internet_off"),
        "pump_off_min": lasted("pump_offline"),
        "errors": sorted({e["detail"] for e in events if e["kind"] == "pump_error"}),
    }


def build(store, now, tz, today_only=False):
    """Return {file name: object} to publish now."""
    today = datetime.fromtimestamp(now, tz).date()
    lo, hi = day_bounds(today, tz)
    rows = store.between(lo, hi)
    ts, latest = store.last()
    files = {"live": {"now": int(now), "tz": str(tz), "latest_ts": ts, "latest": latest,
                      "headline": explain.headline(latest), "story": explain.story(latest), "fields": field_info(latest),
                      "day": summary(today, rows, store.events(lo, hi), (lo, hi)),
                      "recent": columns(store.between(now - 48 * 3600, now + 60)),
                      "events": store.events(now - 30 * 86400)}}
    if today_only:
        return files
    done = set(store.get("published_days", []))
    summaries = {d["day"]: d for d in store.get("summaries", [])}
    first = store.first_ts()
    day = datetime.fromtimestamp(first, tz).date() if first else today
    while day < today:
        name = day.isoformat()
        if name not in done:
            b = day_bounds(day, tz)
            full = store.between(*b, raw=True)
            if full:
                ev = store.events(*b)
                summaries[name] = summary(day, [(t, d) for t, d, _ in full], ev, b)
                files[f"days/{name}"] = {**columns([(t, d) for t, d, _ in full]), "summary": summaries[name],
                                         "events": ev, "raw": _raw(full)}
                files[f"days/{name}"]["fields"] = field_info(files[f"days/{name}"]["v"])
        day += timedelta(days=1)
    if len(files) > 1:
        files["index"] = {"days": [summaries[k] for k in sorted(summaries)], "fields": field_info(latest)}
    return files


def _raw(full):
    """Raw frames, written only when they change: {type: [[ts, hex], ...]}."""
    out = {}
    for t, _, raw in full:
        for kind, hx in raw.items():
            seq = out.setdefault(kind, [])
            if not seq or seq[-1][1] != hx:
                seq.append([t, hx])
    return out
