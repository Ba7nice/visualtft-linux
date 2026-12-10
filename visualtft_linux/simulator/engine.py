"""Dacai HMI runtime simulation engine (state machine + EE protocol dispatcher)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import re
import struct
from typing import Callable

from visualtft_linux.core.hmi_protocol import (
    B1_ANIM_FRAME,
    B1_ANIM_NEXT,
    B1_ANIM_PAUSE,
    B1_ANIM_PREV,
    B1_ANIM_START,
    B1_ANIM_STOP,
    B1_GET_SCREEN,
    B1_GET_VALUE,
    B1_SET_BACK_COLOR,
    B1_SET_BATCH,
    B1_SET_ENABLE,
    B1_SET_FORE_COLOR,
    B1_SET_TEXT,
    B1_SET_TEXT_ROLL,
    B1_SET_VISIBLE,
    B1_SWITCH_SCREEN,
    CMD_CONTROL_OP,
    CMD_HANDSHAKE,
    CMD_READ_RTC,
    CMD_SET_BACKLIGHT,
    CMD_SET_RTC,
    CTRL_ANIMATION,
    CTRL_BUTTON,
    CTRL_MENU,
    CTRL_TEXT,
    FRAME_HEAD,
    FRAME_TAIL,
    FrameStreamParser,
    build_frame,
    cmd_button_notify,
    cmd_handshake_ack,
    cmd_menu_notify,
    cmd_rtc_reply,
    cmd_screen_notify,
    cmd_text_notify,
    decode_gbk,
    parse_rgb_str,
    rgb565_to_rgb888,
)
from visualtft_linux.core.icon_codec import load_any_image_frames
from visualtft_linux.core.project import VisualTFTProject, WidgetItem, resolve_project_path


@dataclass
class ControlRuntimeState:
    screen_id: int
    control_id: int
    widget_type: str
    visible: bool = True
    enabled: bool = True
    text: str = ""
    fore_color: tuple[int, int, int] = (255, 255, 255)
    bkg_color: tuple[int, int, int] = (0, 255, 0)
    frame_index: int = 0
    frame_count: int = 1
    playing: bool = False
    interval_ms: int = 1000
    roll_speed: int = 0
    roll_offset: float = 0.0
    button_pressed: bool = False
    menu_open: bool = False
    menu_target_text_id: int = 0
    options: list[str] = field(default_factory=list)


class SimulatorEngine:
    """Headless Dacai HMI screen runtime engine for simulator UI and automated tests."""

    def __init__(
        self,
        project: VisualTFTProject,
        on_tx: Callable[[bytes], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
        on_log: Callable[[str, bytes], None] | None = None,
    ) -> None:
        self.project = project
        self._on_tx = on_tx
        self._on_state_changed = on_state_changed
        self._on_log = on_log
        self._parser = FrameStreamParser()

        self.current_page_id: int = project.startup_page_index
        self.base_page_id: int = self.current_page_id  # Underlying opaque page when popup is shown
        self.backlight: int = int(project.attrs.get("DeviceBacklightOn", "255"))
        self.rtc_offset: timedelta = timedelta(0)
        self.controls: dict[tuple[int, int], ControlRuntimeState] = {}
        self.active_popup_menu: tuple[int, int] | None = None  # (screen_id, menu_ctrl_id)

        self._init_controls()
        self._run_lua_init()

    def _init_controls(self) -> None:
        for sid, page in enumerate(self.project.pages):
            for it in page.items:
                st = ControlRuntimeState(
                    screen_id=sid,
                    control_id=it.control_id,
                    widget_type=it.widget_type,
                    visible=it.get_int("visible", 1) != 0,
                    text=it.get_str("text", ""),
                    fore_color=parse_rgb_str(it.get_str("fore_color"), (255, 255, 255)),
                    bkg_color=parse_rgb_str(it.get_str("bkg_color", it.get_str("bk_color")), (0, 255, 0)),
                )
                if it.widget_type == "animation":
                    p = resolve_project_path(self.project.project_dir, it.get_str("frame_list"))
                    if p and p.exists():
                        try:
                            st.frame_count = max(1, len(load_any_image_frames(p)))
                        except Exception:
                            st.frame_count = 1
                    is_icon = it.get_int("icon", 0) == 1
                    st.playing = (not is_icon) and (it.get_int("auto_play", 1) == 1)
                    st.interval_ms = max(40, it.get_int("interval", 100) * (10 if not is_icon else 1))
                elif it.widget_type == "menu":
                    st.options = [o for o in it.get_str("options", "").split(";") if o]
                    st.visible = False
                self.controls[(sid, it.control_id)] = st

    def _run_lua_init(self) -> None:
        """Interpret common VisualTFT Lua on_init() calls (e.g. set_text_roll, set_visiable)."""
        lua = self.project.lua_script or ""
        for m in re.finditer(r"set_text_roll\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", lua):
            sid, cid, speed = int(m.group(1)), int(m.group(2)), int(m.group(3))
            st = self.controls.get((sid, cid))
            if st:
                st.roll_speed = speed
        for m in re.finditer(r"set_visiable\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", lua):
            sid, cid, vis = int(m.group(1)), int(m.group(2)), int(m.group(3))
            st = self.controls.get((sid, cid))
            if st:
                st.visible = vis != 0

    def now_rtc(self) -> datetime:
        return datetime.now() + self.rtc_offset

    def format_rtc(self, it: WidgetItem) -> str:
        dt = self.now_rtc()
        fmt = it.get_str("format_string", "%y-%n-%d %h:%m:%s")
        repl = {
            "%y": f"{dt.year:04d}",
            "%Y": f"{dt.year:04d}",
            "%n": f"{dt.month:02d}",
            "%M": f"{dt.month:02d}",
            "%d": f"{dt.day:02d}",
            "%h": f"{dt.hour:02d}",
            "%H": f"{dt.hour:02d}",
            "%m": f"{dt.minute:02d}",
            "%s": f"{dt.second:02d}",
            "%S": f"{dt.second:02d}",
        }
        out = fmt
        for k, v in repl.items():
            out = out.replace(k, v)
        return out

    def get_control_state(self, screen_id: int, control_id: int) -> ControlRuntimeState | None:
        return self.controls.get((screen_id, control_id))

    def _emit_tx(self, frame: bytes) -> None:
        if self._on_log:
            self._on_log("TX", frame)
        if self._on_tx:
            self._on_tx(frame)

    def _notify_changed(self) -> None:
        if self._on_state_changed:
            self._on_state_changed()

    def switch_page(self, page_id: int, notify_host: bool = True) -> None:
        if not (0 <= page_id < len(self.project.pages)):
            return
        self.active_popup_menu = None
        target_page = self.project.pages[page_id]
        if not target_page.bk_transparent:
            self.base_page_id = page_id
        self.current_page_id = page_id
        if notify_host and self.project.attrs.get("DeviceScreenNotify", "1") == "1":
            self._emit_tx(cmd_screen_notify(page_id))
        self._notify_changed()

    def tick(self, elapsed_ms: int) -> bool:
        """Advance rolling text and playing animations. Returns True if repaint needed."""
        dirty = False
        page = self.project.pages[self.current_page_id]
        for it in page.items:
            st = self.controls.get((self.current_page_id, it.control_id))
            if not st or not st.visible:
                continue
            if st.widget_type == "text_display" and st.roll_speed > 0:
                st.roll_offset += (st.roll_speed * elapsed_ms) / 1000.0
                dirty = True
            elif st.widget_type == "animation" and st.playing and st.frame_count > 1:
                step = max(1, elapsed_ms // max(30, st.interval_ms))
                st.frame_index = (st.frame_index + step) % st.frame_count
                dirty = True
            elif st.widget_type == "rtc":
                dirty = True
        return dirty

    # ------------------------------------------------------------------
    # User interactions on the virtual touchscreen
    # ------------------------------------------------------------------
    def trigger_button(self, screen_id: int, it: WidgetItem, pressed: bool) -> None:
        st = self.controls.get((screen_id, it.control_id))
        if st:
            st.button_pressed = pressed
        notify_disable = it.get_int("notify_disable", 0) == 1
        btn_type = it.get_int("button_type", 0)

        if not notify_disable:
            self._emit_tx(cmd_button_notify(screen_id, it.control_id, 1 if pressed else 0, btn_type))

        if not pressed:
            # Handle button release actions
            if btn_type == 1:
                custom = it.get_str("custom_data_down", "")
                if custom:
                    raw = bytes(int(h, 16) for h in re.findall(r"[0-9A-Fa-f]{2}", custom))
                    if raw:
                        self.feed_rx(raw)
            elif btn_type == 4:
                menu_id = it.get_int("popup_menu_id", 0)
                text_id = it.get_int("input_text_id", 0)
                mst = self.controls.get((screen_id, menu_id))
                if mst:
                    mst.menu_open = not mst.menu_open
                    mst.visible = mst.menu_open
                    mst.menu_target_text_id = text_id
                    self.active_popup_menu = (screen_id, menu_id) if mst.menu_open else None
            sw = it.get_str("switch", "")
            if sw:
                target = self.project.page_index_by_name(sw)
                if target is not None:
                    self.switch_page(target, notify_host=True)
        self._notify_changed()

    def select_menu_item(self, screen_id: int, menu_ctrl_id: int, item_index: int) -> None:
        mst = self.controls.get((screen_id, menu_ctrl_id))
        if not mst or not (0 <= item_index < len(mst.options)):
            return
        selected_text = mst.options[item_index]
        mst.menu_open = False
        mst.visible = False
        self.active_popup_menu = None
        if mst.menu_target_text_id > 0:
            tst = self.controls.get((screen_id, mst.menu_target_text_id))
            if tst:
                tst.text = selected_text
        self._emit_tx(cmd_menu_notify(screen_id, menu_ctrl_id, item_index))
        self._notify_changed()

    def commit_text_input(self, screen_id: int, control_id: int, new_text: str) -> None:
        st = self.controls.get((screen_id, control_id))
        if not st:
            return
        st.text = new_text
        self._emit_tx(cmd_text_notify(screen_id, control_id, new_text))
        self._notify_changed()

    # ------------------------------------------------------------------
    # Incoming serial / PTY byte stream handler
    # ------------------------------------------------------------------
    def feed_rx(self, data: bytes) -> list[bytes]:
        frames = self._parser.feed(data)
        for f in frames:
            if self._on_log:
                self._on_log("RX", f)
            self.handle_frame(f)
        return frames

    def handle_frame(self, frame: bytes) -> None:
        if len(frame) < 6 or frame[0] != FRAME_HEAD or not frame.endswith(FRAME_TAIL):
            return
        payload = frame[1:-4]
        cmd = payload[0]

        if cmd == CMD_HANDSHAKE:
            self._emit_tx(cmd_handshake_ack())
            return

        if cmd == CMD_SET_BACKLIGHT and len(payload) >= 2:
            self.backlight = payload[1]
            self._notify_changed()
            return

        if cmd == CMD_READ_RTC:
            dt = self.now_rtc()
            self._emit_tx(cmd_rtc_reply(dt.year, dt.month, dt.isoweekday() % 7, dt.day, dt.hour, dt.minute, dt.second))
            return

        if cmd == CMD_SET_RTC and len(payload) >= 8:
            def unbcd(v: int) -> int:
                return ((v >> 4) & 0xF) * 10 + (v & 0xF)
            try:
                y = 2000 + unbcd(payload[1])
                mo = unbcd(payload[2])
                d = unbcd(payload[4])
                h = unbcd(payload[5])
                mi = unbcd(payload[6])
                s = unbcd(payload[7])
                target = datetime(y, mo, d, h, mi, s)
                self.rtc_offset = target - datetime.now()
                self._notify_changed()
            except ValueError:
                pass
            return

        if cmd != CMD_CONTROL_OP or len(payload) < 2:
            return

        sub = payload[1]
        if sub == B1_SWITCH_SCREEN and len(payload) >= 4:
            sid = struct.unpack_from(">H", payload, 2)[0]
            self.switch_page(sid, notify_host=False)
            return

        if sub == B1_GET_SCREEN:
            self._emit_tx(cmd_screen_notify(self.current_page_id))
            return

        if sub == B1_SET_BATCH and len(payload) >= 4:
            # Batch control update: EE B1 12 <sid:u16> (<cid:u16> <len:u16> <data>)... FF FC FF FF
            sid = struct.unpack_from(">H", payload, 2)[0]
            pos = 4
            while pos + 4 <= len(payload):
                cid, dlen = struct.unpack_from(">HH", payload, pos)
                pos += 4
                chunk = payload[pos : pos + dlen]
                pos += dlen
                st = self.controls.get((sid, cid))
                if st:
                    if st.widget_type == "text_display":
                        st.text = decode_gbk(chunk.rstrip(b"\x00"))
                    elif st.widget_type == "animation" and len(chunk) >= 1:
                        st.frame_index = chunk[0] % max(1, st.frame_count)
            self._notify_changed()
            return

        if len(payload) < 6:
            return
        sid, cid = struct.unpack_from(">HH", payload, 2)
        st = self.controls.get((sid, cid))
        if not st:
            return

        if sub == B1_SET_VISIBLE and len(payload) >= 7:
            st.visible = payload[6] != 0
        elif sub == B1_SET_ENABLE and len(payload) >= 7:
            st.enabled = payload[6] != 0
        elif sub == B1_SET_TEXT:
            st.text = decode_gbk(payload[6:].rstrip(b"\x00"))
        elif sub == B1_GET_VALUE:
            if st.widget_type == "text_display":
                self._emit_tx(cmd_text_notify(sid, cid, st.text))
            elif st.widget_type == "button":
                self._emit_tx(cmd_button_notify(sid, cid, 1 if st.button_pressed else 0))
            elif st.widget_type == "animation":
                self._emit_tx(
                    build_frame(struct.pack(">BBHHBB", CMD_CONTROL_OP, B1_GET_VALUE, sid, cid, CTRL_ANIMATION, st.frame_index))
                )
        elif sub == B1_SET_TEXT_ROLL and len(payload) >= 8:
            st.roll_speed = struct.unpack_from(">H", payload, 6)[0]
        elif sub == B1_SET_FORE_COLOR and len(payload) >= 8:
            st.fore_color = rgb565_to_rgb888(struct.unpack_from(">H", payload, 6)[0])
        elif sub == B1_SET_BACK_COLOR and len(payload) >= 8:
            st.bkg_color = rgb565_to_rgb888(struct.unpack_from(">H", payload, 6)[0])
        elif sub == B1_ANIM_START:
            st.playing = True
        elif sub == B1_ANIM_STOP:
            st.playing = False
            st.frame_index = 0
        elif sub == B1_ANIM_PAUSE:
            st.playing = False
        elif sub == B1_ANIM_FRAME and len(payload) >= 7:
            st.frame_index = payload[6] % max(1, st.frame_count)
        elif sub == B1_ANIM_PREV:
            st.frame_index = (st.frame_index - 1) % max(1, st.frame_count)
        elif sub == B1_ANIM_NEXT:
            st.frame_index = (st.frame_index + 1) % max(1, st.frame_count)

        self._notify_changed()
