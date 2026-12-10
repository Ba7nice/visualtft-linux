"""Dacai HMI serial protocol (EE <cmd> ... FF FC FF FF) encoder/decoder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

from visualtft_linux import ASSETS_DIR
from visualtft_linux.core.crc32_dacai import crc16_modbus

FRAME_HEAD = 0xEE
FRAME_TAIL = b"\xFF\xFC\xFF\xFF"

# Core HMI command IDs
CMD_HANDSHAKE = 0x04
CMD_HANDSHAKE_ACK = 0x55
CMD_CLEAR_SCREEN = 0x01
CMD_DIS_TEXT = 0x20
CMD_DIS_FULL_IMAGE = 0x31
CMD_DIS_AREA_IMAGE = 0x32
CMD_DIS_CUT_IMAGE = 0x33
CMD_SET_FCOLOR_BCOLOR = 0x40
CMD_SET_FCOLOR = 0x41
CMD_SET_BCOLOR = 0x42
CMD_SET_TEXT_SPACE = 0x43
CMD_DIS_TEXT_REGION = 0x45
CMD_SET_BACKLIGHT = 0x60
CMD_BUZZER = 0x61
CMD_SET_RTC = 0x81
CMD_READ_RTC = 0x82
CMD_CONTROL_CREATE = 0xB0
CMD_CONTROL_OP = 0xB1

# Sub-commands for 0xB1 (HMI <-> MCU control messages)
B1_SWITCH_SCREEN = 0x00
B1_GET_SCREEN = 0x01
B1_SET_VISIBLE = 0x03
B1_SET_ENABLE = 0x04
B1_SET_TEXT = 0x10
B1_GET_VALUE = 0x11
B1_SET_BATCH = 0x12
B1_SET_PROGRESS = 0x10
B1_ANIM_START = 0x20
B1_ANIM_STOP = 0x21
B1_ANIM_PAUSE = 0x22
B1_ANIM_FRAME = 0x23
B1_ANIM_PREV = 0x24
B1_ANIM_NEXT = 0x25
B1_SET_FORE_COLOR = 0x19
B1_SET_BACK_COLOR = 0x18
B1_SET_BLINK = 0x15
B1_SET_TEXT_ROLL = 0x16

# Control types in 0xB0 and 0xB1 notifications
CTRL_BUTTON = 0x10
CTRL_TEXT = 0x11
CTRL_PROGRESS = 0x12
CTRL_SLIDER = 0x13
CTRL_METER = 0x14
CTRL_DROPDOWN = 0x15
CTRL_ANIMATION = 0x16
CTRL_RTC = 0x17
CTRL_GRAPH = 0x18
CTRL_MENU = 0x1A
CTRL_SELECTOR = 0x1B
CTRL_RECORD = 0x1D
CTRL_QR = 0x1E


def parse_rgb_str(color_str: str, default: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    if not color_str:
        return default
    parts = [p.strip() for p in color_str.split(";")]
    if len(parts) != 3:
        return default
    try:
        return (int(parts[0]) & 0xFF, int(parts[1]) & 0xFF, int(parts[2]) & 0xFF)
    except ValueError:
        return default


def rgb888_to_rgb565(r: int, g: int, b: int) -> int:
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | ((b & 0xF8) >> 3)


def rgb565_to_rgb888(val: int) -> tuple[int, int, int]:
    r = ((val >> 11) & 0x1F) * 255 // 31
    g = ((val >> 5) & 0x3F) * 255 // 63
    b = (val & 0x1F) * 255 // 31
    return (r, g, b)


def encode_gbk(text: str) -> bytes:
    return text.encode("gbk", errors="replace")


def decode_gbk(data: bytes) -> str:
    return data.decode("gbk", errors="replace")


def build_frame(payload: bytes, enable_crc: bool = False) -> bytes:
    """Wrap command payload (starting after 0xEE) into EE <payload> [CRC16] FF FC FF FF."""
    if enable_crc:
        crc = crc16_modbus(payload)
        return bytes([FRAME_HEAD]) + payload + struct.pack(">H", crc) + FRAME_TAIL
    return bytes([FRAME_HEAD]) + payload + FRAME_TAIL


def cmd_handshake() -> bytes:
    return build_frame(bytes([CMD_HANDSHAKE]))


def cmd_handshake_ack() -> bytes:
    return build_frame(bytes([CMD_HANDSHAKE_ACK]))


def cmd_switch_screen(screen_id: int) -> bytes:
    return build_frame(struct.pack(">BBH", CMD_CONTROL_OP, B1_SWITCH_SCREEN, screen_id))


def cmd_get_screen() -> bytes:
    return build_frame(bytes([CMD_CONTROL_OP, B1_GET_SCREEN]))


def cmd_screen_notify(screen_id: int) -> bytes:
    return build_frame(struct.pack(">BBH", CMD_CONTROL_OP, B1_GET_SCREEN, screen_id))


def cmd_set_text(screen_id: int, control_id: int, text: str) -> bytes:
    return build_frame(struct.pack(">BBHH", CMD_CONTROL_OP, B1_SET_TEXT, screen_id, control_id) + encode_gbk(text))


def cmd_set_icon_frame(screen_id: int, control_id: int, frame_idx: int) -> bytes:
    return build_frame(struct.pack(">BBHHB", CMD_CONTROL_OP, B1_ANIM_FRAME, screen_id, control_id, frame_idx))


def cmd_set_visible(screen_id: int, control_id: int, visible: bool) -> bytes:
    return build_frame(struct.pack(">BBHHB", CMD_CONTROL_OP, B1_SET_VISIBLE, screen_id, control_id, 1 if visible else 0))


def cmd_button_notify(screen_id: int, control_id: int, state: int, button_type: int = 0) -> bytes:
    """Notification sent from HMI screen to MCU when a button is pressed/released."""
    return build_frame(
        struct.pack(">BBHHBBB", CMD_CONTROL_OP, B1_GET_VALUE, screen_id, control_id, CTRL_BUTTON, button_type, state)
    )


def cmd_text_notify(screen_id: int, control_id: int, text: str) -> bytes:
    """Notification sent from HMI screen to MCU when a text input control finishes editing."""
    return build_frame(
        struct.pack(">BBHHB", CMD_CONTROL_OP, B1_GET_VALUE, screen_id, control_id, CTRL_TEXT)
        + encode_gbk(text)
        + b"\x00"
    )


def cmd_menu_notify(screen_id: int, control_id: int, item_index: int) -> bytes:
    """Notification sent from HMI screen to MCU when a menu option is selected."""
    return build_frame(
        struct.pack(">BBHHBB", CMD_CONTROL_OP, B1_GET_VALUE, screen_id, control_id, CTRL_MENU, item_index)
    )


def cmd_rtc_reply(year: int, month: int, weekday: int, day: int, hour: int, minute: int, second: int) -> bytes:
    """Reply to ReadRTC (0x82) using BCD encoding per Dacai spec."""
    def bcd(v: int) -> int:
        return ((v // 10) << 4) | (v % 10)

    return build_frame(
        bytes([
            0xF7,
            bcd(year % 100),
            bcd(month),
            bcd(weekday),
            bcd(day),
            bcd(hour),
            bcd(minute),
            bcd(second),
        ])
    )


class FrameStreamParser:
    """Incremental parser for EE ... FF FC FF FF frames from serial/PTY byte streams."""

    def __init__(self, max_frame_size: int = 8192) -> None:
        self._buf = bytearray()
        self._max_frame_size = max_frame_size

    def feed(self, data: bytes) -> list[bytes]:
        self._buf.extend(data)
        frames: list[bytes] = []
        while True:
            head_idx = self._buf.find(FRAME_HEAD)
            if head_idx < 0:
                self._buf.clear()
                break
            if head_idx > 0:
                del self._buf[:head_idx]
            tail_idx = self._buf.find(FRAME_TAIL, 1)
            if tail_idx < 0:
                if len(self._buf) > self._max_frame_size:
                    self._buf.clear()
                break
            frame = bytes(self._buf[: tail_idx + 4])
            del self._buf[: tail_idx + 4]
            frames.append(frame)
        return frames


@dataclass
class InstructSpec:
    cmd_id: int
    sub_id: int
    comment: str


def describe_frame(frame: bytes) -> str:
    """Return a concise human-readable description of a Dacai HMI frame."""
    if len(frame) < 6 or frame[0] != FRAME_HEAD or not frame.endswith(FRAME_TAIL):
        return f"RAW({len(frame)}B): {frame.hex(' ')}"
    payload = frame[1:-4]
    cmd = payload[0]
    if cmd == CMD_HANDSHAKE:
        return "Handshake (0x04)"
    if cmd == CMD_HANDSHAKE_ACK:
        return "HandshakeACK (0x55)"
    if cmd == CMD_CLEAR_SCREEN:
        return "GUI_CleanScreen (0x01)"
    if cmd == CMD_READ_RTC:
        return "ReadRTC (0x82)"
    if cmd == 0xF7 and len(payload) >= 8:
        return f"RTC_Reply ({payload[1:8].hex(' ')})"
    if cmd == CMD_DIS_FULL_IMAGE and len(payload) >= 4:
        img_id = struct.unpack_from(">H", payload, 1)[0]
        return f"DisFull_Image(id={img_id}, mask={payload[3]})"
    if cmd == CMD_DIS_AREA_IMAGE and len(payload) >= 8:
        x, y, img_id = struct.unpack_from(">HHH", payload, 1)
        return f"DisArea_Image(x={x}, y={y}, id={img_id}, mask={payload[7]})"
    if cmd == CMD_CONTROL_OP and len(payload) >= 2:
        sub = payload[1]
        if sub == B1_SWITCH_SCREEN and len(payload) >= 4:
            sid = struct.unpack_from(">H", payload, 2)[0]
            return f"SetScreen(screen={sid})"
        if sub == B1_GET_SCREEN:
            if len(payload) >= 4:
                sid = struct.unpack_from(">H", payload, 2)[0]
                return f"ScreenNotify(screen={sid})"
            return "GetScreen()"
        if sub == B1_SET_TEXT and len(payload) >= 6:
            sid, cid = struct.unpack_from(">HH", payload, 2)
            txt = decode_gbk(payload[6:].rstrip(b"\x00"))
            return f"SetText(screen={sid}, ctrl={cid}, text={txt!r})"
        if sub == B1_GET_VALUE and len(payload) >= 7:
            sid, cid, ctype = struct.unpack_from(">HHB", payload, 2)
            extra = payload[7:]
            if ctype == CTRL_TEXT:
                return f"NotifyText(screen={sid}, ctrl={cid}, text={decode_gbk(extra.rstrip(b'\\x00'))!r})"
            if ctype == CTRL_BUTTON and len(extra) >= 2:
                return f"NotifyButton(screen={sid}, ctrl={cid}, state={extra[1]})"
            if ctype == CTRL_MENU and len(extra) >= 1:
                return f"NotifyMenu(screen={sid}, ctrl={cid}, item={extra[0]})"
            return f"NotifyCtrl(screen={sid}, ctrl={cid}, type=0x{ctype:02x}, data={extra.hex()})"
        if sub == B1_ANIM_FRAME and len(payload) >= 7:
            sid, cid, fr = struct.unpack_from(">HHB", payload, 2)
            return f"SetAnimFrame(screen={sid}, ctrl={cid}, frame={fr})"
        if sub == B1_SET_VISIBLE and len(payload) >= 7:
            sid, cid, vis = struct.unpack_from(">HHB", payload, 2)
            return f"SetVisible(screen={sid}, ctrl={cid}, vis={vis})"
        if sub == B1_SET_TEXT_ROLL and len(payload) >= 8:
            sid, cid, spd = struct.unpack_from(">HHH", payload, 2)
            return f"SetTextRoll(screen={sid}, ctrl={cid}, speed={spd})"
        return f"CtrlOp(sub=0x{sub:02x}, data={payload[2:].hex()})"
    return f"Cmd(0x{cmd:02x}, data={payload[1:].hex()})"


def load_instruct_catalog(xml_path: Path | None = None) -> list[InstructSpec]:
    path = xml_path or (ASSETS_DIR / "InstructConfig.xml")
    if not path.exists():
        return []
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            root = ET.fromstring(raw.decode(enc))
            break
        except Exception:
            continue
    else:
        return []
    specs: list[InstructSpec] = []
    for elem in root.findall("Instruct"):
        try:
            specs.append(
                InstructSpec(
                    cmd_id=int(elem.attrib.get("ID", "0")),
                    sub_id=int(elem.attrib.get("SubInstruct", "0")),
                    comment=elem.attrib.get("Comment", ""),
                )
            )
        except ValueError:
            continue
    return specs
