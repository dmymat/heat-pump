"""Settings in one JSON file, readable only by the service."""
import json
import os
import secrets
from pathlib import Path

from . import box

DEFAULTS = {"poll_s": 60, "publish_min": 15, "buzzer": True, "buzzer_hz": 2700, "quiet_from": 22, "quiet_to": 8, "max_starts": 6,
            "screen_off_min": 0, "buttons": 0, "place": "",
            "tz": "Europe/Warsaw", "oled": "sh1106", "oled_addr": 60, "port": 8080, "remote": "", "page": "",
            "ssh_key": "", "pump": None}
# What the web panel may change: name -> (type, lowest, highest)
EDITABLE = {"poll_s": (int, 20, 600), "publish_min": (int, 10, 1440), "buzzer": (bool, 0, 1), "buzzer_hz": (int, 0, 5000),
            "quiet_from": (int, 0, 23), "quiet_to": (int, 0, 23), "max_starts": (int, 2, 30),
            "screen_off_min": (int, 0, 600), "buttons": (int, 0, 5), "place": (str, 0, 60)}       # text: shortest and longest


class Config(dict):
    def __init__(self, path):
        self.path = Path(path)
        saved = json.loads(self.path.read_text()) if self.path.exists() else {}
        super().__init__({**DEFAULTS, **saved})
        for k, make in (("data_key", box.new_key), ("mcp_token", lambda: secrets.token_urlsafe(24)),
                        ("panel_password", lambda: secrets.token_hex(4)),
                        ("ap_password", lambda: f"{secrets.randbelow(10**8):08}")):
            if not self.get(k):
                self[k] = make()
        self.save()

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.path)

    def edit(self, changes):
        clean = {}
        for k, v in changes.items():
            if k not in EDITABLE:
                raise ValueError(f"unknown setting {k}")
            kind, lo, hi = EDITABLE[k]
            if type(v) is not kind or not lo <= (len(v) if kind is str else v) <= hi:
                raise ValueError(f"{k}: дозволено від {lo} до {hi}")
            clean[k] = v.strip() if kind is str else v
        self.update(clean)
        self.save()
