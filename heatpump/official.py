"""Names every value with Midea's own protocol file for this pump model.

The file is a Lua script that the phone app uses too. It is downloaded once
while pairing and stays on the controller. It is code from the internet, so it
runs without access to files, processes or Python, and with a time and memory limit.
"""
import json
import re

from lupa import lua51

PREFIX = "x_"
SECRET = re.compile(r"(^|_)(sn\d*|serial.*|mac|ssid|token|id)($|_)", re.I)

SETUP = """
function(encode, decode, band, bor, bxor, lshift, rshift)
  local sethook = debug.sethook
  local mods = {
    cjson = {encode = encode, decode = decode},
    bit = {band = band, bor = bor, bxor = bxor, lshift = lshift, rshift = rshift,
           bnot = function(a) return -1 - a end},
  }
  mods["cjson.safe"] = mods.cjson
  require = function(name) return mods[name] or error("no module " .. name) end
  cjson, bit = mods.cjson, mods.bit
  os, io, debug, package, dofile, loadfile, load, loadstring, python, collectgarbage, newproxy =
    nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil
  return function(f, ...)
    sethook(function() error("protocol file runs too long") end, "", 3000000)
    local ok, res = pcall(f, ...)
    sethook()
    if not ok then error(res) end
    return res
  end
end"""


def _deny(obj, name, setting):
    raise AttributeError(name)


def _plain(v):
    if lua51.lua_type(v) == "table":
        return {str(k): _plain(x) for k, x in v.items()}
    return v


def _value(v):
    """Numbers arrive as text; other text is kept if it is short."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return round(v, 3)
    if isinstance(v, str) and len(v) <= 24:
        try:
            return round(float(v), 3) if "." in v else int(v)
        except ValueError:
            return v or None
    return None


class Official:
    def __init__(self, source):
        lua = lua51.LuaRuntime(register_eval=False, register_builtins=False, attribute_filter=_deny,
                               max_memory=32 * 2**20)
        self._run = lua.eval(SETUP)(
            lambda t: json.dumps(_plain(t)),
            lambda s: lua.table_from(json.loads(s), recursive=True),
            lambda a, b, *c: _fold(int.__and__, a, b, *c), lambda a, b, *c: _fold(int.__or__, a, b, *c),
            lambda a, b, *c: _fold(int.__xor__, a, b, *c),
            lambda a, n: int(a) << int(n) & 0xFFFFFFFF, lambda a, n: (int(a) & 0xFFFFFFFF) >> int(n))
        lua.execute(source)
        self._decode = lua.globals().dataToJson

    def decode(self, frame: bytes) -> dict:
        ask = json.dumps({"deviceinfo": {"deviceSubType": 0}, "msg": {"data": frame.hex()}})
        status = json.loads(self._run(self._decode, ask)).get("status") or {}
        out = {PREFIX + k: _value(v) for k, v in status.items() if not SECRET.search(k)}
        return {k: v for k, v in out.items() if v is not None}


def _fold(op, *xs):
    r = int(xs[0])
    for x in xs[1:]:
        r = op(r, int(x))
    return r
