"""Unit tests for embedded Lua 5.1 VM runtime in SimulatorEngine."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from tests._fixtures import build_minimal_project
from visualtft_linux.core.hmi_protocol import cmd_handshake
from visualtft_linux.simulator.engine import SimulatorEngine
from visualtft_linux.simulator.lua_runtime import find_lua51_library


@unittest.skipUnless(find_lua51_library() is not None, "liblua5.1.so.0 not installed")
class TestLuaSimulator(unittest.TestCase):
    def _make_engine(self, lua_src: bytes):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        prj, _ = build_minimal_project(Path(td.name) / "project")
        tx: list[bytes] = []
        errs: list[str] = []
        eng = SimulatorEngine(
            prj,
            on_tx=tx.append,
            lua_source_bytes=lua_src,
            on_lua_error=errs.append,
        )
        self.addCleanup(eng.close)
        return eng, tx, errs

    def test_free_protocol_uart_gbk_timers_and_systick(self) -> None:
        lua = (
            b"uart_free_protocol = 1\n"
            b"rx_base = -1\n"
            b"tick_n = 0\n"
            b"sys_n = 0\n"
            b"function send_bytes(s, zero_based)\n"
            b"  local t = {}\n"
            b"  local off = zero_based and -1 or 0\n"
            b"  for i = 1, string.len(s) do t[i + off] = string.byte(s, i) end\n"
            b"  uart_send_data(t)\n"
            b"end\n"
            b"function on_init()\n"
            b"  uart_set_timeout(50, 10)\n"
            b"  set_text(1, 3, '1' .. string.char(0xD0, 0xA1, 0xCA, 0xB1))\n"
            b"  set_value(1, 2, 2)\n"
            b"  set_visiable(1, 3, 1)\n"
            b"  set_enable(1, 4, 0)\n"
            b"  set_date_time(2026, 12, 21, 9, 15, 30)\n"
            b"  start_timer(1, 80, 0, 0)\n"
            b"  send_bytes('INIT0\\n', true)\n"
            b"  send_bytes('INIT1\\n', false)\n"
            b"end\n"
            b"function on_uart_recv_data(pkt)\n"
            b"  rx_base = (pkt[0] ~= nil) and 0 or 1\n"
            b"  local out = {}\n"
            b"  local i = rx_base\n"
            b"  while pkt[i] ~= nil do out[#out+1] = string.char(pkt[i]); i = i + 1 end\n"
            b"  local s = table.concat(out)\n"
            b"  if s == 'ECHO' then\n"
            b"    local y, mo, d, h, mn, sec = get_date_time()\n"
            b"    send_bytes(string.format('BASE=%d|%s|%04d-%02d-%02d', rx_base, get_text(1, 3), y, mo, d), true)\n"
            b"  elseif s == 'GO1' then\n"
            b"    change_screen(1)\n"
            b"  end\n"
            b"end\n"
            b"function on_screen_change(scr)\n"
            b"  send_bytes('SCR=' .. tostring(scr), true)\n"
            b"end\n"
            b"function on_timer(id)\n"
            b"  if id == 1 then\n"
            b"    tick_n = tick_n + 1\n"
            b"    if tick_n == 3 then send_bytes('T3', true); stop_timer(1) end\n"
            b"  end\n"
            b"end\n"
            b"function on_systick()\n"
            b"  sys_n = sys_n + 1\n"
            b"  if sys_n == 1 then send_bytes('SYS1', true) end\n"
            b"end\n"
            b"function on_control_notify(s, c, v)\n"
            b"  send_bytes(string.format('CTL=%d:%d:%d', s, c, v), true)\n"
            b"end\n"
        )
        eng, tx, errs = self._make_engine(lua)
        self.assertEqual(errs, [])
        self.assertTrue(eng.uart_free_protocol)
        self.assertEqual(tx, [b"INIT0\n", b"INIT1\n"])

        # GBK text decoded properly and round-trips through get_text()
        st_txt = eng.get_control_state(1, 3)
        assert st_txt is not None
        self.assertEqual(st_txt.text, "1小时")

        st_icon = eng.get_control_state(1, 2)
        assert st_icon is not None
        self.assertEqual(st_icon.frame_index, 2)

        # Standard EE frame must NOT trigger EE handshake ACK in free protocol mode
        tx.clear()
        eng.feed_rx(cmd_handshake())
        self.assertEqual(tx, [])

        # Raw bytes route to on_uart_recv_data with 0-based indexing
        eng.feed_rx(b"ECHO")
        self.assertEqual(len(tx), 1)
        expected_gbk = "1小时".encode("gbk")
        self.assertEqual(tx[0], b"BASE=0|" + expected_gbk + b"|2026-12-21")

        # change_screen() from Lua must NOT recursively trigger on_screen_change
        tx.clear()
        eng.feed_rx(b"GO1")
        self.assertEqual(eng.current_page_id, 1)
        self.assertEqual(tx, [])

        # Disabled button must ignore press
        btn4 = next(it for it in eng.project.pages[1].items if it.control_id == 4)
        eng.trigger_button(1, btn4, pressed=True)
        self.assertEqual(tx, [])

        # Timers (80 ms x 3 -> T3 then stopped) and 1 Hz systick (SYS1)
        eng.tick(80)
        eng.tick(80)
        eng.tick(80)
        self.assertIn(b"T3", tx)
        tx.clear()
        eng.tick(800)
        self.assertIn(b"SYS1", tx)
        self.assertNotIn(b"T3", tx)

        # External switch_page() DOES fire on_screen_change and does NOT send EE frame
        tx.clear()
        eng.switch_page(0, notify_host=True, trigger_lua=True)
        self.assertEqual(tx, [b"SCR=0"])

    def test_standard_mode_keeps_ee_protocol_with_lua(self) -> None:
        lua = (
            b"function on_init()\n"
            b"  set_text_roll(0, 2, 75)\n"
            b"end\n"
        )
        eng, tx, errs = self._make_engine(lua)
        self.assertEqual(errs, [])
        self.assertFalse(eng.uart_free_protocol)
        st = eng.get_control_state(0, 2)
        assert st is not None
        self.assertEqual(st.roll_speed, 75)
        eng.feed_rx(cmd_handshake())
        self.assertEqual(len(tx), 1)
        self.assertEqual(tx[0][:2], b"\xee\x55")


if __name__ == "__main__":
    unittest.main()
