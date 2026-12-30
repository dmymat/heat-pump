"""Every value the pump reports over the Midea C3 protocol, as one table.

The table drives decoding, the web page, the display and the MCP server.
Offsets: midea-local (MIT) and ha-iletcomfort (MIT, checked on real KJRH-120F
units); where they disagree the hardware-checked one is used. Raw frames are
stored too, so bytes nobody has decoded yet are never lost.
"""
from dataclasses import dataclass
from typing import Callable


def s8(i):
    # 0x7F is "no sensor". 0xFF is a real -1 °C, so it is kept.
    return lambda b: None if b[i] == 0x7F else (b[i] - 256 if b[i] > 127 else b[i])


def u8(i, k=1):
    return lambda b: round(b[i] * k, 2)


def u16(i, k=1):
    def f(b):
        v = b[i] << 8 | b[i + 1]
        return None if v == 0xFFFF else round(v * k, 3)
    return f


def u32(i):
    def f(b):
        v = int.from_bytes(b[i:i + 4], "big")
        return None if v in (0, 0xFFFFFFFF) else v
    return f


def hhmm(i):
    """Clock time as decimal hours: 7.5 = 07:30."""
    return lambda b: None if b[i] > 24 or b[i + 1] > 59 else round(b[i] + b[i + 1] / 60, 2)


def bit(i, mask):
    def f(b):
        return int(bool(b[i] & mask))
    f.flag = True
    return f


@dataclass(frozen=True)
class Field:
    frame: int      # C3 body type the value comes from; 0 = computed here
    key: str
    label: str      # Ukrainian, shown to people
    unit: str
    group: str
    last: int       # highest byte needed; shorter frames leave the field out
    get: Callable


def _f(frame, key, label, unit, group, last, get):
    return Field(frame, key, label, "0/1" if hasattr(get, "flag") else unit, group, last, get)


FIELDS = [
    # 0x01: settings and state
    _f(1, "zone1_on", "Контур 1 увімкнено", "", "Стан", 1, bit(1, 0x01)),
    _f(1, "zone2_on", "Контур 2 увімкнено", "", "Стан", 1, bit(1, 0x02)),
    _f(1, "dhw_on", "Гаряча вода увімкнена", "", "Стан", 1, bit(1, 0x04)),
    _f(1, "zone1_curve", "Погодна крива, контур 1", "", "Стан", 1, bit(1, 0x08)),
    _f(1, "zone2_curve", "Погодна крива, контур 2", "", "Стан", 1, bit(1, 0x10)),
    _f(1, "tbh_on", "Тен бойлера дозволено", "", "Стан", 1, bit(1, 0x20)),
    _f(1, "fast_dhw", "Швидкий нагрів води", "", "Стан", 1, bit(1, 0x40)),
    _f(1, "silent", "Тихий режим", "", "Стан", 3, bit(3, 0x02)),
    _f(1, "holiday", "Режим відпустки", "", "Стан", 3, bit(3, 0x04)),
    _f(1, "eco", "Режим ECO", "", "Стан", 3, bit(3, 0x08)),
    _f(1, "mode_set", "Заданий режим (1 авто, 2 холод, 3 тепло)", "", "Стан", 4, u8(4)),
    _f(1, "mode_run", "Поточний режим (2 холод, 3 тепло)", "", "Стан", 5, u8(5)),
    _f(1, "zone1_target", "Задана вода, контур 1", "°C", "Завдання", 6, u8(6)),
    _f(1, "zone2_target", "Задана вода, контур 2", "°C", "Завдання", 7, u8(7)),
    _f(1, "dhw_target", "Задана гаряча вода", "°C", "Завдання", 8, u8(8)),
    _f(1, "room_target", "Задана кімната", "°C", "Завдання", 9, u8(9, 0.5)),
    _f(1, "tank_temp", "Бойлер", "°C", "Температури", 22, s8(22)),
    _f(1, "error_code", "Код помилки", "", "Стан", 23, u8(23)),
    # 0x04: pushed by the pump when operation changes
    _f(4, "run_heating", "Гріє дім", "", "Робота", 1, bit(1, 0x01)),
    _f(4, "run_cooling", "Охолоджує дім", "", "Робота", 1, bit(1, 0x02)),
    _f(4, "run_dhw", "Гріє воду", "", "Робота", 1, bit(1, 0x04)),
    _f(4, "run_tbh", "Працює тен бойлера", "", "Робота", 1, bit(1, 0x08)),
    _f(4, "run_ibh", "Працює резервний тен", "", "Робота", 1, bit(1, 0x10)),
    # 0x05, 0x07, 0x09
    _f(5, "silent_level2", "Тихий режим, рівень 2", "", "Стан", 1, bit(1, 0x08)),
    _f(7, "eco_timer", "Таймер ECO", "", "Стан", 1, bit(1, 0x02)),
    _f(9, "disinfect_on", "Дезінфекція дозволена", "", "Стан", 1, bit(1, 0x01)),
    _f(9, "disinfect_run", "Іде дезінфекція", "", "Робота", 1, bit(1, 0x02)),
    # 0x0A: run timers
    _f(0x0A, "comp_run_min", "Компресор працює без зупинки", "хв", "Лічильники", 3, u16(2)),
    _f(0x0A, "comp_hours", "Компресор, усього", "год", "Лічильники", 5, u16(4)),
    _f(0x0A, "fan_hours", "Вентилятор, усього", "год", "Лічильники", 7, u16(6)),
    # 0x10: refrigerant circuit and hydraulics
    _f(0x10, "comp_hz", "Частота компресора", "Гц", "Компресор", 1, u8(1)),
    _f(0x10, "comp_target_hz", "Цільова частота компресора", "Гц", "Компресор", 49, u8(49)),
    _f(0x10, "comp_amps", "Струм компресора", "А", "Компресор", 17, u8(17)),
    _f(0x10, "fan_rpm", "Вентилятор", "об/хв", "Компресор", 3, u8(3, 10)),
    _f(0x10, "exv_steps", "Розширювальний клапан", "кроки", "Компресор", 21, u16(20)),
    _f(0x10, "capacity_need", "Запит потужності", "", "Компресор", 6, u8(6)),
    _f(0x10, "outdoor_temp", "Надворі (T4)", "°C", "Температури", 8, s8(8)),
    _f(0x10, "water_in", "Зворотка", "°C", "Температури", 10, s8(10)),
    _f(0x10, "water_out", "Подача", "°C", "Температури", 11, s8(11)),
    _f(0x10, "t1_out", "Вода після тена (T1)", "°C", "Температури", 34, s8(34)),
    _f(0x10, "tw2_zone2", "Вода, контур 2 (Tw2)", "°C", "Температури", 35, s8(35)),
    _f(0x10, "t2_liquid", "Фреон, рідина (T2)", "°C", "Холодоагент", 36, s8(36)),
    _f(0x10, "t2b_gas", "Фреон, газ (T2B)", "°C", "Холодоагент", 37, s8(37)),
    _f(0x10, "t3_coil", "Зовнішній теплообмінник (T3)", "°C", "Холодоагент", 7, s8(7)),
    _f(0x10, "tp_discharge", "Нагнітання (Tp)", "°C", "Холодоагент", 9, s8(9)),
    _f(0x10, "th_suction", "Всмоктування (Th)", "°C", "Холодоагент", 47, s8(47)),
    _f(0x10, "tf_module", "Силовий модуль (Tf)", "°C", "Холодоагент", 52, s8(52)),
    _f(0x10, "t5_tank", "Бойлер (T5)", "°C", "Температури", 38, s8(38)),
    _f(0x10, "ta_room", "Кімната, пульт помпи (Ta)", "°C", "Температури", 39, s8(39)),
    _f(0x10, "tbt1_buffer", "Буфер, верх", "°C", "Температури", 40, s8(40)),
    _f(0x10, "tbt2_buffer", "Буфер, низ", "°C", "Температури", 41, s8(41)),
    _f(0x10, "tsolar", "Сонячний колектор", "°C", "Температури", 12, s8(12)),
    _f(0x10, "curve_z1", "Розрахунок кривої, контур 1", "°C", "Завдання", 53, s8(53)),
    _f(0x10, "curve_z2", "Розрахунок кривої, контур 2", "°C", "Завдання", 54, s8(54)),
    _f(0x10, "press_high", "Високий тиск", "кПа", "Холодоагент", 44, u16(43)),
    _f(0x10, "press_low", "Низький тиск", "кПа", "Холодоагент", 46, u16(45)),
    _f(0x10, "flow", "Протік води", "м³/год", "Гідравліка", 56, u16(55, 0.01)),
    _f(0x10, "water_press", "Тиск води (сире значення)", "", "Гідравліка", 63, u16(62)),
    _f(0x10, "pump_pwm", "Циркуляційний насос (PWM)", "%", "Гідравліка", 64, u8(64)),
    _f(0x10, "grid_volts", "Напруга мережі", "В", "Електрика", 19, u16(18)),
    _f(0x10, "dc_amps", "Струм інвертора", "А", "Електрика", 50, u8(50)),
    _f(0x10, "dc_volts", "Напруга інвертора", "В", "Електрика", 51, u8(51, 10)),
    _f(0x10, "capacity_kw", "Поточна продуктивність", "кВт", "Потужність", 59, u16(58, 0.01)),
    _f(0x10, "energy_in", "Спожито, лічильник", "кВт·год", "Лічильники", 70, u32(67)),
    _f(0x10, "energy_out", "Вироблено тепла, лічильник", "кВт·год", "Лічильники", 74, u32(71)),
    _f(0x10, "power_in", "Споживає зараз", "кВт", "Потужність", 84, u16(83, 0.01)),
    _f(0x10, "power_renew", "Бере з повітря", "кВт", "Потужність", 86, u16(85, 0.01)),
    # Less sure: named in midea-local, but not checked against a real KJRH-120F screen
    _f(1, "remote_on", "Дозвіл від зовнішнього вимикача", "", "Стан", 1, bit(1, 0x80)),
    _f(1, "cap_heat", "Уміє гріти", "", "Можливості", 2, bit(2, 0x01)),
    _f(1, "cap_cool", "Уміє охолоджувати", "", "Можливості", 2, bit(2, 0x02)),
    _f(1, "cap_dhw", "Уміє гріти воду в бойлері", "", "Можливості", 2, bit(2, 0x04)),
    _f(1, "cap_zone2", "Є другий контур", "", "Можливості", 2, bit(2, 0x08)),
    _f(1, "zone1_by_water", "Контур 1 керується за водою", "", "Можливості", 2, bit(2, 0x10)),
    _f(1, "zone2_by_water", "Контур 2 керується за водою", "", "Можливості", 2, bit(2, 0x20)),
    _f(1, "cap_thermostat", "Підтримує кімнатний термостат", "", "Можливості", 2, bit(2, 0x40)),
    _f(1, "thermostat_on", "Термостат просить тепла", "", "Можливості", 2, bit(2, 0x80)),
    _f(1, "timer_on", "Таймер увімкнено", "", "Розклади", 3, bit(3, 0x01)),
    _f(1, "z1_heat_max", "Вода, контур 1: тепло, найбільше", "°C", "Межі", 10, u8(10)),
    _f(1, "z1_heat_min", "Вода, контур 1: тепло, найменше", "°C", "Межі", 11, u8(11)),
    _f(1, "z1_cool_max", "Вода, контур 1: холод, найбільше", "°C", "Межі", 12, u8(12)),
    _f(1, "z1_cool_min", "Вода, контур 1: холод, найменше", "°C", "Межі", 13, u8(13)),
    _f(1, "z2_heat_max", "Вода, контур 2: тепло, найбільше", "°C", "Межі", 14, u8(14)),
    _f(1, "z2_heat_min", "Вода, контур 2: тепло, найменше", "°C", "Межі", 15, u8(15)),
    _f(1, "z2_cool_max", "Вода, контур 2: холод, найбільше", "°C", "Межі", 16, u8(16)),
    _f(1, "z2_cool_min", "Вода, контур 2: холод, найменше", "°C", "Межі", 17, u8(17)),
    _f(1, "room_max", "Кімната, найбільше", "°C", "Межі", 18, u8(18, 0.5)),
    _f(1, "room_min", "Кімната, найменше", "°C", "Межі", 19, u8(19, 0.5)),
    _f(1, "dhw_max", "Гаряча вода, найбільше", "°C", "Межі", 20, u8(20)),
    _f(1, "dhw_min", "Гаряча вода, найменше", "°C", "Межі", 21, u8(21)),
    _f(1, "cap_tbh", "Може керувати теном бойлера", "", "Можливості", 24, bit(24, 0x80)),
    _f(1, "energy_stats_hmi", "Облік енергії в пульті", "", "Можливості", 24, bit(24, 0x40)),
    _f(1, "energy_stats_unit", "Облік енергії в блоці", "", "Можливості", 24, bit(24, 0x20)),
    _f(4, "run_z1_target", "Робоче завдання, контур 1", "°C", "Завдання", 11, u8(11)),
    _f(4, "run_z2_target", "Робоче завдання, контур 2", "°C", "Завдання", 12, u8(12)),
    _f(4, "run_dhw_target", "Робоче завдання, бойлер (T5S)", "°C", "Завдання", 13, u8(13)),
    _f(4, "run_room_target", "Робоче завдання, кімната (TAS)", "°C", "Завдання", 14, u8(14)),
    _f(5, "silent_timer1", "Тихий режим, таймер 1", "", "Розклади", 1, bit(1, 0x02)),
    _f(5, "silent_timer2", "Тихий режим, таймер 2", "", "Розклади", 1, bit(1, 0x04)),
    _f(5, "silent1_from", "Тиша 1, початок", "год", "Розклади", 3, hhmm(2)),
    _f(5, "silent1_to", "Тиша 1, кінець", "год", "Розклади", 5, hhmm(4)),
    _f(5, "silent2_from", "Тиша 2, початок", "год", "Розклади", 7, hhmm(6)),
    _f(5, "silent2_to", "Тиша 2, кінець", "год", "Розклади", 9, hhmm(8)),
    _f(7, "eco_on", "ECO працює", "", "Стан", 1, bit(1, 0x01)),
    _f(7, "eco_from", "ECO, початок", "год", "Розклади", 3, hhmm(2)),
    _f(7, "eco_to", "ECO, кінець", "год", "Розклади", 5, hhmm(4)),
    _f(9, "disinfect_day", "Дезінфекція, дні тижня (код)", "", "Розклади", 2, u8(2)),
    _f(9, "disinfect_at", "Дезінфекція, година", "год", "Розклади", 4, hhmm(3)),
    _f(0x10, "unit_mode", "Режим зовнішнього блока (код)", "", "Стан", 2, u8(2)),
    _f(0x10, "pump_outdoor", "Зовнішній насос працює", "", "Робота", 33, bit(33, 0x40)),
    _f(0x10, "unit_fault_raw", "Код стану зовнішнього блока (сире значення)", "", "Стан", 24, u8(24)),
    _f(0x10, "volt_limit_raw", "Обмеження напруги (сире значення)", "", "Електрика", 57, u8(57)),
    _f(0x10, "ahs_volts_raw", "Керування додатковим джерелом тепла (сире значення)", "", "Електрика", 60, u8(60)),
    _f(0x10, "heat_energy_in", "Спожито на опалення, лічильник", "кВт·год", "Лічильники", 78, u32(75)),
    _f(0x10, "heat_energy_out", "Тепла на опалення, лічильник", "кВт·год", "Лічильники", 82, u32(79)),
    _f(0x10, "hydrobox_type", "Тип внутрішнього блока (код)", "", "Паспорт", 13, u8(13)),
    _f(0x10, "usb_connected", "USB у пульті", "", "Паспорт", 14, u8(14)),
    _f(0x10, "outdoor_model", "Модель зовнішнього блока (код)", "", "Паспорт", 22, u8(22)),
    _f(0x10, "units_online", "Блоків на звʼязку", "", "Паспорт", 23, u8(23)),
    _f(0x10, "hydrobox_size", "Потужність внутрішнього блока (код)", "", "Паспорт", 42, u8(42)),
    _f(0x10, "machine_type", "Тип машини (код)", "", "Паспорт", 48, u8(48)),
    _f(0x10, "t4a_version", "Версія T4a (код)", "", "Паспорт", 61, u8(61)),
    # computed or measured by the Raspberry itself
    _f(0, "heat_kw", "Дає тепла (або холоду) зараз", "кВт", "Потужність", 0, None),
    _f(0, "heat_flow_kw", "Тепло за протоком і різницею температур", "кВт", "Потужність", 0, None),
    _f(0, "cop", "COP зараз", "", "Потужність", 0, None),
    _f(0, "room_temp", "Біля контролера", "°C", "Приміщення", 0, None),
    _f(0, "room_rh", "Вологість біля контролера", "%", "Приміщення", 0, None),
    # weather service, see weather.py
    _f(0, "wx_temp", "Температура надворі", "°C", "Погода", 0, None),
    _f(0, "wx_feels", "Відчувається як", "°C", "Погода", 0, None),
    _f(0, "wx_rh", "Вологість надворі", "%", "Погода", 0, None),
    _f(0, "wx_dew", "Точка роси", "°C", "Погода", 0, None),
    _f(0, "wx_wind", "Вітер", "м/с", "Погода", 0, None),
    _f(0, "wx_gust", "Пориви вітру", "м/с", "Погода", 0, None),
    _f(0, "wx_wind_dir", "Звідки вітер", "°", "Погода", 0, None),
    _f(0, "wx_sun", "Сонце", "Вт/м²", "Погода", 0, None),
    _f(0, "wx_clouds", "Хмари", "%", "Погода", 0, None),
    _f(0, "wx_precip", "Опади за 15 хвилин", "мм", "Погода", 0, None),
    _f(0, "wx_snow", "Сніг за 15 хвилин", "см", "Погода", 0, None),
    _f(0, "wx_pressure", "Тиск", "гПа", "Погода", 0, None),
    _f(0, "wx_code", "Код погоди (WMO)", "", "Погода", 0, None),
]
BY_KEY = {f.key: f for f in FIELDS}
FRAMES = {1: "стан", 2: "датчики", 4: "робота", 5: "тиша", 7: "eco", 8: "монтажні", 9: "дезінфекція",
          0x0A: "таймери", 0x10: "контур"}
SERIAL_AT = 96  # 0x10 carries the unit serial from this byte on


def clean(body: bytes) -> bytes:
    """Drop the unit serial number before a frame is stored anywhere."""
    return body[:SERIAL_AT] if body[0] == 0x10 else body


def decode(body: bytes) -> dict:
    """Decode one C3 body (first byte = type) into {key: value}."""
    out = {f.key: f.get(body) for f in FIELDS if f.frame == body[0] and f.last < len(body)}
    if body[0] == 4 and len(body) > 10:  # counters also arrive here; used if 0x10 is refused
        out["energy_in"], out["energy_out"], out["outdoor_temp"] = u32(2)(body), u32(6)(body), s8(10)(body)
    return out


def derive(r: dict) -> dict:
    """Add heat output and COP."""
    flow, t_in, t_out = r.get("flow"), r.get("water_in"), r.get("water_out")
    if None not in (flow, t_in, t_out):
        r["heat_flow_kw"] = round(abs(t_out - t_in) * flow * 1.163, 2)    # rough: temperatures are whole degrees
    p, renew = r.get("power_in"), r.get("power_renew")
    heat = r.get("heat_flow_kw") if p is None or renew is None else round(p + renew, 2) if r.get("comp_hz") else 0
    if heat is not None:
        r["heat_kw"] = heat
    # Below 0.2 kW only pumps and electronics run, so COP has no meaning.
    r["cop"] = round((p + renew) / p, 2) if p and renew is not None and p >= 0.2 and r.get("comp_hz") else None
    return r
