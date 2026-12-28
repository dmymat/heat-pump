"""Settings page for the home network and a read-only MCP server for AI clients."""
import base64
import hmac
import json
from datetime import datetime
from pathlib import Path

from aiohttp import web

from . import __doc__ as about
from .config import EDITABLE
from .fields import FRAMES
from .report import field_info
from .pump import pair

PANEL = Path(__file__).parent / "panel.html"


def _same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())


def _arg(desc, kind="string", **kw):
    return {"type": kind, "description": desc, **kw}


TOOLS = [
    ("get_status", "Newest values from the heat pump, active alarms and controller state.", {}, []),
    ("list_fields", "All value names with meaning (Ukrainian) and unit.", {}, []),
    ("get_days", "Daily summaries: kWh used and produced, COP, compressor starts, run times, outages.",
     {"last": _arg("How many finished days, newest last. Default 30.", "integer", minimum=1, maximum=400)}, []),
    ("get_history", "Time series between two local times, averaged into steps. At most 2000 steps per call.",
     {"start": _arg("ISO time, e.g. 2026-12-28T00:00"), "end": _arg("ISO time"),
      "fields": _arg("Field names from list_fields", "array", items={"type": "string"}),
      "step_min": _arg("Averaging step in minutes. Default 15.", "integer", minimum=1, maximum=1440)},
     ["start", "end", "fields"]),
    ("get_events", "Faults, outages (power, internet, pump) and other events.",
     {"days": _arg("How far back. Default 30.", "integer", minimum=1, maximum=400)}, []),
    ("get_raw_frames", "Newest undecoded protocol frames in hex, for reverse engineering.", {}, []),
]


class Web:
    def __init__(self, app):
        self.app = app
        self.site = web.Application(client_max_size=64 * 1024)
        self.site.add_routes([
            web.get("/", self.panel), web.get("/health", self.health), web.get("/api/state", self.state),
            web.post("/api/settings", self.settings), web.post("/api/pair", self.pair),
            web.post("/api/do", self.do), web.post("/mcp", self.mcp)])

    async def start(self, port):
        self.runner = web.AppRunner(self.site, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "0.0.0.0", port).start()

    # -- access ---------------------------------------------------------------
    def _login(self, req):
        kind, _, val = req.headers.get("Authorization", "").partition(" ")
        try:
            password = base64.b64decode(val).decode().partition(":")[2] if kind == "Basic" else ""
        except ValueError:
            password = ""
        if not _same(password, self.app.cfg["panel_password"]):
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": 'Basic realm="heat pump"'})

    async def _json(self, req):
        """Changes need a JSON body: another web site cannot send one from the user's browser."""
        self._login(req)
        if req.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        return await req.json()

    # -- panel ------------------------------------------------------------------
    async def health(self, _):
        ok = self.app.healthy()
        return web.json_response({"ok": ok, "version": self.app.version}, status=200 if ok else 503)

    async def panel(self, req):
        self._login(req)
        return web.Response(text=PANEL.read_text(), content_type="text/html")

    async def state(self, req):
        self._login(req)
        c = self.app.cfg
        return web.json_response({
            **self.app.status(), "fields": field_info(self.app.reading),
            "settings": {k: c[k] for k in EDITABLE}, "paired": bool(c["pump"]),
            "link": f"{c['page']}#k={c['data_key']}" if c["page"] else "", "mcp_token": c["mcp_token"]})

    async def settings(self, req):
        try:
            self.app.cfg.edit(await self._json(req))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        self.app.apply_settings()
        return web.json_response({"ok": True})

    async def pair(self, req):
        body = await self._json(req)
        try:
            cfg = await pair(str(body["account"]), str(body["password"]), self.app.dir)
        except (LookupError, PermissionError) as e:
            return web.json_response({"error": str(e)}, status=400)
        await self.app.use_pump(cfg)
        return web.json_response({"ok": True})

    async def do(self, req):
        return web.json_response({"note": self.app.act((await self._json(req)).get("action"))})

    # -- MCP (streamable HTTP, stateless) -----------------------------------------
    async def mcp(self, req):
        if not _same(req.headers.get("Authorization", ""), f"Bearer {self.app.cfg['mcp_token']}"):
            raise web.HTTPUnauthorized()
        try:
            m = await req.json()
            mid, method, params = m.get("id"), m["method"], m.get("params") or {}
        except (ValueError, KeyError, AttributeError):
            return web.json_response({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "bad request"}},
                                     status=400)
        if mid is None:
            return web.Response(status=202)
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                   "serverInfo": {"name": "heat-pump", "version": self.app.version}, "instructions": about.strip()}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [{"name": n, "description": d, "annotations": {"readOnlyHint": True},
                              "inputSchema": {"type": "object", "properties": p, "required": r}} for n, d, p, r in TOOLS]}
        elif method == "tools/call" and params.get("name") in {t[0] for t in TOOLS}:
            try:
                out, bad = getattr(self, "_" + params["name"])(**(params.get("arguments") or {})), False
            except (TypeError, ValueError) as e:
                out, bad = f"Wrong arguments: {e}", True
            res = {"content": [{"type": "text", "text": out if bad else json.dumps(out, ensure_ascii=False)}],
                   "isError": bad}
        else:
            return web.json_response({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "not found"}})
        return web.json_response({"jsonrpc": "2.0", "id": mid, "result": res})

    def _get_status(self):
        return self.app.status()

    def _list_fields(self):
        return field_info(self.app.reading)

    def _get_days(self, last=30):
        return self.app.store.get("summaries", [])[-int(last):] + [self.app.today()]

    def _get_events(self, days=30):
        now = self.app.clock.now() or 0
        return [self._stamp(e) for e in self.app.store.events(now - int(days) * 86400)]

    def _stamp(self, e):
        return {**e, **{k: e[k] and datetime.fromtimestamp(e[k], self.app.tz).isoformat() for k in ("start", "end")}}

    def _get_history(self, start, end, fields, step_min=15):
        a, b = (datetime.fromisoformat(x) for x in (start, end))
        a, b = ((x if x.tzinfo else x.replace(tzinfo=self.app.tz)).timestamp() for x in (a, b))
        step = int(step_min) * 60
        if step <= 0 or not 0 < b - a <= 2000 * step:
            raise ValueError("choose a shorter period or a larger step")
        if unknown := set(fields) - {f["key"] for f in field_info(self.app.reading)}:
            raise ValueError(f"unknown fields {sorted(unknown)}")
        bins = {}
        for t, d in self.app.store.between(a, b):
            row = bins.setdefault(int((t - a) // step), {f: [] for f in fields})
            for f in fields:
                if d.get(f) is not None:
                    row[f].append(d[f])
        return {"columns": ["time", *fields],
                "rows": [[datetime.fromtimestamp(a + i * step, self.app.tz).isoformat(timespec="minutes"),
                          *(round(sum(v) / len(v), 2) if v else None for v in row.values())]
                         for i, row in sorted(bins.items())]}

    def _get_raw_frames(self):
        return {f"0x{k:02x} {FRAMES.get(k, '')}": body.hex() for k, (_, body) in
                (self.app.pump.frames.items() if self.app.pump else ())}
