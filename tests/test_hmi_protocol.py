"""Self-contained unit and Linux PTY loopback tests for HMI protocol and SimulatorEngine."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest

from tests._fixtures import build_minimal_project
from visualtft_linux.core.hmi_protocol import (
    FrameStreamParser,
    cmd_get_screen,
    cmd_handshake,
    cmd_handshake_ack,
    cmd_screen_notify,
    cmd_set_icon_frame,
    cmd_set_text,
    cmd_switch_screen,
    describe_frame,
)
from visualtft_linux.simulator.engine import SimulatorEngine
from visualtft_linux.simulator.pty_serial import VirtualPtyPort


class TestHmiProtocolAndSimulator(unittest.TestCase):
    def test_frame_parser_chunked(self) -> None:
        parser = FrameStreamParser()
        f1 = cmd_handshake()
        f2 = cmd_set_text(1, 3, "24.8℃")
        stream = b"\x00\x11" + f1 + f2
        got = parser.feed(stream[:5]) + parser.feed(stream[5:])
        self.assertEqual(got, [f1, f2])
        self.assertIn("SetText", describe_frame(f2))

    def test_simulator_engine_and_pty_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            prj, _ = build_minimal_project(td_p / "project")

            tx_frames: list[bytes] = []
            engine = SimulatorEngine(prj, on_tx=tx_frames.append)

            # Lua on_init() sets text roll on screen 0 ctrl 2
            st_roll = engine.get_control_state(0, 2)
            self.assertIsNotNone(st_roll)
            assert st_roll is not None
            self.assertEqual(st_roll.roll_speed, 40)
            self.assertTrue(engine.tick(100))
            self.assertGreater(st_roll.roll_offset, 0.0)

            # Handshake + screen switch + SetText + SetIconFrame
            engine.feed_rx(cmd_handshake())
            self.assertIn(cmd_handshake_ack(), tx_frames)

            engine.feed_rx(cmd_switch_screen(1))
            self.assertEqual(engine.current_page_id, 1)
            engine.feed_rx(cmd_get_screen())
            self.assertEqual(tx_frames[-1], cmd_screen_notify(1))

            engine.feed_rx(cmd_set_text(1, 3, "12.34"))
            st_txt = engine.get_control_state(1, 3)
            self.assertIsNotNone(st_txt)
            assert st_txt is not None
            self.assertEqual(st_txt.text, "12.34")

            engine.feed_rx(cmd_set_icon_frame(1, 2, 2))
            st_icon = engine.get_control_state(1, 2)
            self.assertIsNotNone(st_icon)
            assert st_icon is not None
            self.assertEqual(st_icon.frame_count, 3)
            self.assertEqual(st_icon.frame_index, 2)

            # Trigger popup menu button + select item -> updates bound text_display
            menu_btn = next(it for it in prj.pages[1].items if it.control_id == 4)
            engine.trigger_button(1, menu_btn, pressed=True)
            engine.trigger_button(1, menu_btn, pressed=False)
            self.assertEqual(engine.active_popup_menu, (1, 5))
            engine.select_menu_item(1, 5, 1)
            self.assertEqual(st_txt.text, "ModeB")

            # Button page switch on page 0 -> page 1
            engine.switch_page(0, notify_host=False)
            nav_btn = next(it for it in prj.pages[0].items if it.control_id == 3)
            engine.trigger_button(0, nav_btn, pressed=True)
            engine.trigger_button(0, nav_btn, pressed=False)
            self.assertEqual(engine.current_page_id, 1)

            # Real Linux PTY loopback test (no root required)
            link = td_p / "vcom_test"
            pty_port = VirtualPtyPort(on_rx=lambda data: engine.feed_rx(data), symlink_path=link)
            engine._on_tx = pty_port.write
            slave_path = pty_port.start()
            try:
                self.assertTrue(link.is_symlink())
                fd = os.open(slave_path, os.O_RDWR | os.O_NONBLOCK)
                try:
                    os.write(fd, cmd_handshake() + cmd_get_screen())
                    deadline = time.monotonic() + 1.0
                    reply = bytearray()
                    expected_ack = cmd_handshake_ack()
                    expected_scr = cmd_screen_notify(1)
                    while time.monotonic() < deadline:
                        try:
                            chunk = os.read(fd, 128)
                            if chunk:
                                reply.extend(chunk)
                        except BlockingIOError:
                            pass
                        if expected_ack in reply and expected_scr in reply:
                            break
                        time.sleep(0.02)
                    self.assertIn(expected_ack, bytes(reply))
                    self.assertIn(expected_scr, bytes(reply))
                finally:
                    os.close(fd)
            finally:
                pty_port.stop()


if __name__ == "__main__":
    unittest.main()
