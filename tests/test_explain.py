from test_app import STATE

from heatpump import explain, ui, weather
from heatpump.alarms import SHORT, STORY

R = {**STATE["r"], "t3_coil": -18, "run_dhw": 0}


def test_states():
    say = lambda **kw: explain.state({**R, **kw})  # noqa: E731
    assert say() == "heating" and say(run_dhw=1) == "dhw" and say(comp_hz=0) == "idle"
    assert say(t3_coil=14) == "defrost" and say(mode_run=2, t3_coil=45, outdoor_temp=30) == "cooling"
    assert say(error_code=69) == "error" and explain.state({"room_temp": 20}) == "offline"
    assert explain.state({"mode_run": 3, "run_heating": 1}) == "heating"      # unit that hides 0x10


def test_every_text_fits_and_has_letters_in_the_font():
    texts = [explain.story({**R, **x}) for x in ({}, {"run_dhw": 1}, {"comp_hz": 0}, {"t3_coil": 14}, {"mode_run": 2})]
    texts += [explain.story({}), *STORY.values(), *weather.WORDS.values(),
              *(label for _, items in ui.MENUS.values() for label, _ in items)]
    for code in [*explain.CODES, 250]:
        r = {**R, "error_code": int(code)}
        texts.append(explain.story(r))
        assert len(explain.headline(r)) <= 15                                 # leaves room for the clock
    for t in texts:
        assert not {c for c in t.replace("ʼ", "'") if c not in ui.SMALL.glyphs}, t
        assert max(map(len, ui.wrap(t))) <= ui.COLS, t
    assert all(len(t) <= ui.COLS for t in SHORT.values())
    assert all(len(t) <= 15 for t in explain.HEAD.values())


def test_new_alarm_opens_the_explanation():
    u = ui.Ui(lambda i: "")
    u.draw(STATE)
    assert u.page == 0
    u.draw({**STATE, "alarms": ["backup_heater"]})
    assert u.page == 1
    u.press("up")
    u.draw({**STATE, "alarms": ["backup_heater"]})
    assert u.page == 0                                                        # does not jump back again
