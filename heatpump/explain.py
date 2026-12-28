"""Says in plain Ukrainian what the pump is doing. Used by the display, the page and AI clients."""
import json
from pathlib import Path

CODES = json.loads((Path(__file__).parent / "error_codes.json").read_text())


def deg(v):
    return "?" if v is None else f"{v:.0f}°"


def error_parts(code):
    """(name on the wired controller, what is wrong, what to do)."""
    return CODES.get(str(code)) or [f"№{code}", "невідома помилка", "Подивись код на пульті й подзвони в сервіс."]


def state(r):
    """One word for the current state. Works from flags alone if the pump hides its circuit data."""
    if not r or not ({"comp_hz", "mode_run"} & r.keys()):
        return "offline"
    if r.get("error_code"):
        return "error"
    flags = r.get("run_heating") or r.get("run_cooling") or r.get("run_dhw")
    if not (r["comp_hz"] if "comp_hz" in r else flags):
        return "idle"
    cooling = r.get("mode_run") == 2 and not r.get("run_dhw")
    coil, outside = r.get("t3_coil"), r.get("outdoor_temp")
    # While heating the outdoor coil is colder than the air. A warm coil means ice is being melted.
    if not cooling and coil is not None and outside is not None and coil > max(outside, 0) + 8:
        return "defrost"
    return "dhw" if r.get("run_dhw") else "cooling" if cooling else "heating"


HEAD = {"offline": "Немає звʼязку", "idle": "Відпочиває", "defrost": "Топить лід", "dhw": "Гріє воду",
        "cooling": "Охолоджує дім", "heating": "Гріє дім"}


def headline(r):
    s = state(r)
    return f"Помилка {error_parts(r['error_code'])[0]}" if s == "error" else HEAD[s]


def story(r):
    """Two or three short sentences: what, why, and whether to worry."""
    s = state(r)
    water, target = deg(r.get("water_out")), deg(r.get("zone1_target"))
    if s == "offline":
        return "Помпа не відповідає контролеру. Гріти вона може й далі. Перевір Wi-Fi і живлення."
    if s == "error":
        _, what, todo = error_parts(r["error_code"])
        return f"{what[0].upper()}{what[1:]}. {todo}"
    if s == "idle":
        return f"Тепла поки вистачає: у трубах {water}, у бойлері {deg(r.get('tank_temp'))}. Увімкнеться сама."
    if s == "defrost":
        return "Зовнішній блок узявся льодом, помпа його топить. Кілька хвилин може парувати. Це нормально."
    if s == "dhw":
        return f"Гріє воду для кранів: зараз {deg(r.get('tank_temp'))}, треба {deg(r.get('dhw_target'))}. Потім повернеться до дому."
    if s == "cooling":
        return f"Забирає тепло з дому на вулицю. У трубах {water}, треба {target}."
    return f"Бере тепло надворі ({deg(r.get('outdoor_temp'))}) і гріє труби: зараз {water}, треба {target}."


def benefit(cop):
    """COP in words."""
    if cop is None:
        return ""
    return "чудово" if cop >= 4 else "добре" if cop >= 3 else "нормально" if cop >= 2 else "слабо"
