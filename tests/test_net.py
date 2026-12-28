import json

import pytest
from test_app import STATE

from heatpump import hw, net, ui


def esc(s):
    return s.replace(":", "\\:")         # nmcli -t and -g write ':' this way


class World:
    """A pretend radio: which networks are around, what nmcli has saved, who is connected."""

    def __init__(self):
        self.air, self.saved, self.active, self.clients, self.now, self.calls = {}, {}, None, 0, 0, []

    def run(self, *cmd, timeout=0):
        if cmd[0] == "iw":
            return True, "Station aa:bb\n" * self.clients
        a = cmd[3:] if cmd[0] == "nmcli" else cmd
        self.calls.append(a)
        val = lambda k: a[a.index(k) + 1] if k in a else None  # noqa: E731
        if a[:3] == ("-t", "-f", "DEVICE,STATE,CONNECTION"):
            return True, f"lo:connected (externally):lo\nwlan0:{'connected' if self.active else 'disconnected'}:{esc(self.active or '')}\n"
        if a[:3] == ("-t", "-f", "NAME,TYPE"):
            return True, "lo:loopback\n" + "".join(f"{esc(n)}:802-11-wireless\n" for n in self.saved)
        if a[:3] == ("-t", "-f", "SSID,SIGNAL,SECURITY"):
            return True, "".join(f"{esc(s)}:{60 + i}:WPA2\n" for i, s in enumerate(self.air)) + ":30:WPA2\n"
        if a[0] == "-g":
            c = self.saved.get(a[4])
            return bool(c), esc((c or {}).get("ssid", "")) + "\n"
        verb, name = a[1], a[2]
        if verb == "add":
            self.saved[val("con-name")] = {"ssid": val("ssid"), "psk": val("802-11-wireless-security.psk") or ""}
        elif verb == "delete":
            self.saved.pop(name, None)
        elif verb == "modify":
            self.saved[val("connection.id")] = self.saved.pop(name)
            self.active = val("connection.id")
        elif verb == "down":
            self.active = None if self.active == name else self.active
        elif verb == "up":
            c = self.saved[name]
            self.active = name if name == net.AP or self.air.get(c["ssid"]) == c["psk"] else None
            return bool(self.active), ""
        return True, ""


@pytest.fixture
def w(tmp_path, monkeypatch):
    for name in ("STATUS", "REQUEST", "CONFIG"):
        monkeypatch.setattr(net, name, tmp_path / name)
    net.CONFIG.write_text('{"ap_password": "12345678"}')
    w = World()
    w.net = net.Net(w.run, lambda: w.now)

    def go(seconds):
        for _ in range(0, seconds, 4):
            w.now += 4
            w.net.step()
        return net.read_status()
    w.go = go
    w.ask = lambda **r: net.REQUEST.write_text(json.dumps(r))
    return w


def test_first_start_opens_own_network_and_joins_the_chosen_one(w):
    w.air = {"Дім: 2,4": "correct horse"}
    s = w.go(40)
    assert s["mode"] == "ap" and w.saved[net.AP]["psk"] == "12345678"
    assert s["networks"] == [{"ssid": "Дім: 2,4", "signal": 60, "locked": True}]        # ':' in a name survives
    w.ask(action="wifi", ssid="Дім: 2,4", password="wrong password")
    s = w.go(8)
    assert s["mode"] == "ap" and "Дім: 2,4" in s["error"] and set(w.saved) == {net.AP}
    w.ask(action="wifi", ssid="Дім: 2,4", password="correct horse")
    s = w.go(8)
    assert (s["mode"], s["ssid"], s["error"]) == ("wifi", "Дім: 2,4", "")
    assert not net.REQUEST.exists()


def test_router_that_starts_late_is_found_again(w):
    w.saved["home"], w.air = {"ssid": "Home", "psk": "password"}, {}
    assert w.go(120)["mode"] == "searching"         # a router needs time after a power cut
    assert w.go(60)["mode"] == "ap"
    w.air = {"Home": "password"}
    assert w.go(320)["mode"] == "wifi"


def test_forgotten_phone_does_not_keep_us_offline(w):
    w.saved["home"], w.clients = {"ssid": "Home", "psk": "password"}, 1
    assert w.go(200)["mode"] == "ap"
    w.air = {"Home": "password"}
    assert w.go(300)["mode"] == "ap"                # somebody may be typing
    assert w.go(1000)["mode"] == "wifi"


def test_wrong_new_password_returns_to_the_old_network(w):
    w.saved["home"], w.air, w.active = {"ssid": "Home", "psk": "password"}, {"Home": "password", "New": "newpassword"}, "home"
    w.go(4)
    w.ask(action="wifi", ssid="New", password="mistyped1")
    s = w.go(12)
    assert (s["mode"], s["ssid"]) == ("wifi", "Home") and "New" in s["error"]
    w.ask(action="wifi", ssid="Home", password="mistyped1")          # must not destroy the working settings
    s = w.go(12)
    assert (s["mode"], s["ssid"]) == ("wifi", "Home") and w.saved["home"]["psk"] == "password"


def test_bad_request_file_is_ignored(w):
    net.REQUEST.write_text("{broken")
    assert w.go(4)["mode"] == "searching" and not net.REQUEST.exists()


def test_missing_program_is_not_a_crash():
    assert net.run("no-such-program-here") == (False, "")


def test_setup_screens_fit_and_qr_is_whole():
    u, seen = ui.Ui(lambda item: "OK"), set()
    for n in ({"mode": "ap", "clients": 0}, {"mode": "ap", "clients": 1}, {"mode": "ap", "clients": 0, "error": "x"},
              {"mode": "joining", "ssid": "Дуже довга назва мережі сусіда"}):
        seen.add(tuple(u.draw({**STATE, "net": {"ssid": "", "clients": 0, "error": "", **n}}).cols))
    assert len(seen) == 4


def test_buzzer_is_silent_at_constant_high(tmp_path, monkeypatch):
    monkeypatch.setattr(hw, "BUZZER", tmp_path)
    get = lambda n: int((tmp_path / n).read_text())  # noqa: E731
    for f in ("period", "duty_cycle"):
        (tmp_path / f).write_text("500000")
    hw.tone(2500, True)
    assert (get("period"), get("duty_cycle")) == (400000, 200000)
    hw.tone(2500, False)
    assert get("duty_cycle") == get("period")
    hw.tone(0, True)
    assert get("duty_cycle") == 0                    # an active buzzer needs a steady low level
    hw.tone(0, False)
    assert get("duty_cycle") == get("period")
