"""Keeps the Raspberry reachable. Runs as root, separately from the logger.

Known Wi-Fi is joined by NetworkManager. If there is none, this service opens
its own network "HeatPump"; the web page there asks which Wi-Fi to use.
Requests come from the web page as a small JSON file.
"""
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger("net")
AP, AP_SSID, AP_IP, DEV = "heatpump-ap", "HeatPump", "10.42.0.1", "wlan0"
STATUS = Path("/run/heatpump-net/status.json")
REQUEST = Path("/run/heatpump/net.json")
CONFIG = Path("/var/lib/heatpump/config.json")
LOG_COPY = Path("/boot/firmware/heatpump-log.txt")     # readable on any PC if nothing else works
WAIT_NEW, WAIT_KNOWN = 20, 150      # seconds without Wi-Fi before our own network opens; a router boots slowly
RETRY = 300                         # how often known networks are tried again while nobody uses ours
GUEST = 900                         # a phone left in our network may delay that only this long


def sd_notify(text):
    if addr := os.environ.get("NOTIFY_SOCKET"):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(text.encode(), "\0" + addr[1:] if addr[0] == "@" else addr)


def read_status():
    try:
        return json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {"mode": "unknown", "networks": []}


def check(ssid, password):
    """Return a message for the user if the input cannot be right."""
    if not 1 <= len(ssid.encode()) <= 32:
        return "Вибери мережу."
    if password and not 8 <= len(password.encode()) <= 63:
        return "Пароль Wi-Fi має від 8 до 63 символів."
    return None


def run(*cmd, timeout=90):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, ""
    if r.returncode:
        log.info("%s: %s", " ".join(cmd[:5]), (r.stderr or r.stdout).strip()[-200:])     # no further: a password may follow
    return r.returncode == 0, r.stdout


def copy_log():
    """Save the log of this start on the FAT part of the card."""
    text = run("journalctl", "-b", "-o", "short", "--no-pager", "-n", "3000")[1]
    try:
        LOG_COPY.write_text(f"{json.dumps(read_status(), ensure_ascii=False)}\n{text}")
        os.sync()
    except OSError as e:
        log.warning("log copy: %s", e)


def fields(line):
    """Split one line of `nmcli -t`, where ':' inside a value is written as '\\:'."""
    return [re.sub(r"\\(.)", r"\1", x) for x in re.split(r"(?<!\\):", line)]


class Net:
    def __init__(self, run=run, clock=time.monotonic):
        self.run, self.clock = run, clock
        self.state = {"mode": "starting", "ssid": "", "networks": [], "error": "", "clients": 0,
                      "remote": "", "remote_url": "", "remote_error": ""}
        self.lost_at, self.ap_at, self.ap_since = clock(), 0, 0
        self.remote_job = None

    def nm(self, *args, timeout=90):
        return self.run("nmcli", "-w", "45", *args, timeout=timeout)

    # -- what is going on ---------------------------------------------------------
    def active(self):
        for line in self.nm("-t", "-f", "DEVICE,STATE,CONNECTION", "device")[1].splitlines():
            dev, state, con = (fields(line) + ["", ""])[:3]
            if dev == DEV and state.startswith("connected"):
                return con
        return None

    def known(self):
        rows = [fields(x) for x in self.nm("-t", "-f", "NAME,TYPE", "connection", "show")[1].splitlines()]
        return [r[0] for r in rows if len(r) > 1 and r[1] == "802-11-wireless" and r[0] != AP]

    def ssid_of(self, name):
        return fields(self.nm("-g", "802-11-wireless.ssid", "connection", "show", name)[1].strip())[0]

    def scan(self):
        best = {}
        for line in self.nm("-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "ifname", DEV,
                            "--rescan", "yes")[1].splitlines():
            ssid, signal, security = (fields(line) + ["", "", ""])[:3]
            if ssid and ssid != AP_SSID and int(signal or 0) > best.get(ssid, (0,))[0]:
                best[ssid] = (int(signal or 0), security not in ("", "--"))
        self.state["networks"] = [{"ssid": s, "signal": v[0], "locked": v[1]}
                                  for s, v in sorted(best.items(), key=lambda x: -x[1][0])]

    # -- actions ----------------------------------------------------------------------
    def open_ap(self):
        self.nm("connection", "down", AP)
        self.scan()                 # the single radio cannot scan well while it is an access point
        password = json.loads(CONFIG.read_text())["ap_password"]
        if not self.nm("-g", "connection.id", "connection", "show", AP)[0]:
            self.nm("connection", "add", "type", "wifi", "con-name", AP, "ifname", DEV, "ssid", AP_SSID,
                    "autoconnect", "no", "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
                    "802-11-wireless.channel", "6", "ipv4.method", "shared", "ipv4.addresses", AP_IP + "/24",
                    "ipv6.method", "disabled", "802-11-wireless-security.key-mgmt", "wpa-psk",
                    "802-11-wireless-security.proto", "rsn", "802-11-wireless-security.pairwise", "ccmp",
                    "802-11-wireless-security.pmf", "1", "802-11-wireless-security.psk", password)
        self.nm("connection", "up", AP)
        self.ap_at = self.ap_since = self.clock()

    def join(self, ssid, password):
        """Try a new network. The old settings for it are replaced only if the new ones work."""
        error = check(ssid, password)
        if error:
            self.state["error"] = error
            return
        self.state.update(mode="joining", ssid=ssid, error="")
        self.save()
        visible = any(n["ssid"] == ssid for n in self.state["networks"])
        tmp = "heatpump-new"
        self.nm("connection", "delete", tmp)
        lock = ("802-11-wireless-security.key-mgmt", "wpa-psk", "802-11-wireless-security.psk", password)
        self.nm("connection", "add", "type", "wifi", "con-name", tmp, "ifname", DEV, "ssid", ssid,
                "autoconnect", "no", "802-11-wireless.hidden", "no" if visible else "yes", *(lock if password else ()))
        if self.nm("connection", "up", tmp)[0]:
            for name in self.known():
                if name != tmp and self.ssid_of(name) == ssid:
                    self.nm("connection", "delete", name)
            self.nm("connection", "modify", tmp, "connection.id", f"wifi {ssid}", "connection.autoconnect", "yes",
                    "connection.autoconnect-retries", "0")
            return
        self.nm("connection", "delete", tmp)
        self.state["error"] = f"Не вдалося підключитися до «{ssid}». Перевір пароль і чи мережа працює на 2,4 ГГц."
        if not self.join_known():
            self.open_ap()

    def join_known(self):
        return any(self.nm("connection", "up", name)[0] for name in self.known())

    def remote_access(self):
        """Tailscale: a private network, so the panel and MCP work from anywhere without open ports."""
        self.state.update(remote="installing", remote_url="", remote_error="")
        try:
            if not self.run("tailscale", "version")[0]:
                script = Path(__file__).parent.parent / "deploy/install_tailscale.sh"
                if not self.run("/bin/bash", str(script), timeout=1800)[0]:
                    raise OSError("не вдалося встановити")
            p = subprocess.Popen(["tailscale", "up", "--ssh", "--hostname=heatpump", "--timeout=15m"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in p.stdout:
                if m := re.search(r"https://login\.tailscale\.com/\S+", line):
                    self.state.update(remote="login", remote_url=m[0])
            if p.wait():
                raise OSError("вхід не підтверджено")
            self.state.update(remote=self.run("tailscale", "ip", "-4")[1].strip(), remote_url="")
        except (OSError, subprocess.SubprocessError) as e:
            self.state.update(remote="", remote_url="", remote_error=str(e))

    # -- loop -----------------------------------------------------------------------------
    def request(self):
        try:
            req = json.loads(REQUEST.read_text())
            REQUEST.unlink()
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("bad request: %s", e)
            REQUEST.unlink(missing_ok=True)
            return
        if req.get("action") == "wifi":
            self.join(str(req.get("ssid", "")), str(req.get("password", "")))
        elif req.get("action") == "scan" and self.state["mode"] == "wifi":
            self.scan()
        elif req.get("action") == "remote" and not (self.remote_job and self.remote_job.is_alive()):
            self.remote_job = threading.Thread(target=self.remote_access, daemon=True)
            self.remote_job.start()

    def step(self):
        self.request()
        con, now = self.active(), self.clock()
        if con and con != AP:
            self.state.update(mode="wifi", ssid=self.ssid_of(con), clients=0)
            self.lost_at = None
        elif con == AP:
            clients = self.run("iw", "dev", DEV, "station", "dump")[1].count("Station ")
            self.state.update(mode="ap", ssid=AP_SSID, clients=clients)
            if clients and (now - self.ap_since < GUEST or not self.known()):
                self.ap_at = now                    # somebody is choosing a network: do not disturb
            elif now - self.ap_at > RETRY:
                if self.join_known():
                    self.state["error"] = ""
                else:
                    self.open_ap()                  # also refreshes the list of networks
        else:
            if self.lost_at is None:
                self.lost_at = now
            self.state.update(mode="searching", ssid="", clients=0)
            if now - self.lost_at >= (WAIT_KNOWN if self.known() else WAIT_NEW):
                self.open_ap()
        self.save()

    def save(self):
        tmp = STATUS.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False))
        tmp.chmod(0o644)
        tmp.replace(STATUS)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run("rfkill", "unblock", "wifi")                # the system image keeps Wi-Fi blocked until told otherwise
    run("nmcli", "radio", "wifi", "on")
    net = Net()
    ok, ip = run("tailscale", "ip", "-4") if Path("/usr/bin/tailscale").exists() else (False, "")
    net.state["remote"] = ip.strip() if ok else ""
    copies = [30, 120, 600]                         # seconds after start; later copies would only wear the card
    began = time.monotonic()
    while True:
        try:
            net.step()
            if copies and time.monotonic() - began > copies[0]:
                copies.pop(0)
                copy_log()
        except Exception:                           # this service is the only way in, it must not die
            log.exception("step failed")
        sd_notify("READY=1\nWATCHDOG=1")
        time.sleep(4)


if __name__ == "__main__":
    main()
