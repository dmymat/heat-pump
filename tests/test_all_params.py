import asyncio
import time

import pytest
from test_core import FakeCloud, cfg, wait, warm_house

from emulator.pump import DEVICE_ID, KEY, TOKEN, Server
from heatpump import report
from heatpump.official import Official
from heatpump.pump import SCAN_TO, Pump, pair

# Same interface as Midea's files: dataToJson(text) -> text. Written for this test.
SCRIPT = """
local bit = require "bit"
local JSON = require "cjson"
local function byte(s, i) return tonumber(string.sub(s, i * 2 + 1, i * 2 + 2), 16) end
function dataToJson(text)
  local hex = JSON.decode(text).msg.data
  local out = {body_type = byte(hex, 10), sn = "0000SECRET", version = "V8.1"}
  if byte(hex, 10) == 0x10 then
    out.comp_run_freq = byte(hex, 11)
    out.pump_o = bit.rshift(bit.band(byte(hex, 43), 0x40), 6)
    out.water_flow = string.format("%.2f", bit.bor(bit.lshift(byte(hex, 65), 8), byte(hex, 66)) / 100)
  end
  return JSON.encode({status = out})
end
"""


def test_official_names_travel_from_pairing_to_the_published_file(tmp_path):
    class Cloud(FakeCloud):
        async def download_lua(self, path, device_type, sn, model):
            assert (device_type, sn, model) == (0xC3, "SN1", "171H120F")
            (tmp_path / "c3.lua").write_text(SCRIPT)
            return str(tmp_path / "c3.lua")

    async def go():
        h = warm_house()
        srv = Server(h)
        port = await srv.start(port=0)

        async def find(_):
            return {DEVICE_ID: {"ip_address": "127.0.0.1", "port": port, "protocol": 3, "sn": "SN1", "model": "171H120F"}}
        got = await pair("a", "b", tmp_path, find, lambda *a: Cloud({1: {"token": TOKEN.hex(), "key": KEY.hex()}}))
        p = Pump(got, poll_s=2)
        await p.start()
        await wait(lambda: 0x10 in p.frames)
        data, _ = p.read()
        assert data["x_comp_run_freq"] == data["comp_hz"] and data["x_water_flow"] == data["flow"]
        assert data["x_version"] == "V8.1" and "x_sn" not in data
        cols = report.columns([(1, data), (2, {})])
        assert cols["v"]["x_pump_o"] == [data["pump_outdoor"], None]
        assert {f["key"] for f in report.field_info(cols["v"])} >= set(cols["v"])
        await p.stop()
        await srv.stop()
    asyncio.run(go())


@pytest.mark.parametrize("code", ["os.execute('true')", "io.open('/etc/passwd')", "while true do end",
                                  "python.builtins.open('/etc/passwd')", "local t = {} while true do t[#t+1] = ('x'):rep(9e5) .. #t end",
                                  "return require('cjson').encode.__globals__"])
def test_protocol_file_is_locked_in(code):
    o = Official("function dataToJson(t) " + code + " end")
    t = time.monotonic()
    with pytest.raises(Exception):
        o.decode(b"\xaa")
    assert time.monotonic() - t < 5


def test_scan_finds_undocumented_frames_and_keeps_polling_them():
    async def go():
        srv = Server(warm_house())
        c = cfg(await srv.start(port=0))
        p = Pump(c, poll_s=2)
        await p.start()
        await wait(lambda: p.online)
        while p.scan_step():
            await asyncio.sleep(0.05)
        assert c["extra"] == [0x02, 0x0C] and c["scanned"] == SCAN_TO + 1
        p.frames.clear()
        await wait(lambda: 0x0C in p.frames)
        assert "0c" in p.read()[1]
        await p.stop()
        await srv.stop()
    asyncio.run(go())


def test_broken_protocol_file_does_not_stop_reading(tmp_path):
    f = tmp_path / "bad.lua"
    f.write_text("this is not lua")
    assert Pump({"lua": str(f)}).official is None
