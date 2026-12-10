"""Native Linux serial UART downloader for Dacai M/F-series TFT screens (/dev/ttyUSB*, /dev/ttyACM*).

Wire protocol verified against VisualTFT.exe FSerialDownloadFile (VA 0x00481860):
1. Optional enter-bootloader frame: EE AB BA AA BB 36 3F FF FC FF FF (+ wait)
2. File header frame:
   EE FB <pkt_len:u16be> <dl_baud/100:u16be> <file_size:u32be> <remote_path_ascii> 00 00 00 FF FF FC FF FF
   Device replies with frame containing [.., 0xFB, 0x01, ..]
3. Data packets (seq = 0, 1, 2, ... mod 256):
   [seq, ~seq, data_bytes (padded to chunk_size), ~sum16(packet[0..2+chunk_size]) as u16be]
   Device ACKs each packet with 2 bytes: [(seq+1)&0xFF, (~(seq+1))&0xFF]
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct
import time
from typing import Callable

import serial

from visualtft_linux.core.crc32_dacai import crc16_modbus
from visualtft_linux.core.hmi_protocol import (
    CMD_READ_RTC,
    FrameStreamParser,
    build_frame,
    cmd_get_screen,
    cmd_handshake,
    cmd_handshake_ack,
    describe_frame,
)

# Verified unlock, format/enter-download, and reset frames from VisualTFT.exe (0x48198f, 0x4819c3, 0x48126c)
UNLOCK_DOWNLOAD_MAGIC = b"axrcekgdyhtsunqwpjbvifomzl"
ENTER_BOOTLOADER_CMD = bytes([0xEE, 0xAB, 0xBA, 0xAA, 0xBB, 0x36, 0x3F, 0xFF, 0xFC, 0xFF, 0xFF])
RESET_DEVICE_CMD = bytes([0xEE, 0x07, 0x35, 0x5A, 0x53, 0xA5, 0xFF, 0xFC, 0xFF, 0xFF])

# Exact file order from FSerialDownloadPrivate (0x4806b0)
M_SERIES_ORDERED_FILES = [
    "bin/image.idx",
    "bin/image.bin",
    "bin/screen.bin",
    "main.lua",
    "bin/font.idx",
    "bin/pinyin.bin",
    "truefont/truefont.ini",
    "bin/system.bin",
]


@dataclass
class DownloadProgress:
    stage: str
    current_file: str
    bytes_sent: int
    total_bytes: int


def build_fserial_header(remote_path: str, file_size: int, chunk_size: int = 2048, dl_baudrate: int = 0) -> bytes:
    """Build exact Dacai F/M-series EE FB file-download header frame with CRC16-MODBUS."""
    pkt_len = chunk_size + 4
    baud_div100 = (dl_baudrate // 100) if dl_baudrate > 0 else 0
    payload = (
        struct.pack(">BHHI", 0xFB, pkt_len, baud_div100, file_size)
        + remote_path.encode("ascii", errors="ignore")
        + b"\x00\x00"
    )
    crc = crc16_modbus(payload)
    return b"\xEE" + payload + struct.pack(">H", crc) + b"\xFF\xFC\xFF\xFF"


def build_fserial_data_packet(seq: int, chunk: bytes, chunk_size: int) -> bytes:
    """Build exact Dacai F/M-series data packet: [seq, ~seq, data, ~sum16_be]."""
    seq_b = seq & 0xFF
    inv_b = (~seq_b) & 0xFF
    padded = chunk if len(chunk) == chunk_size else chunk.ljust(chunk_size, b"\x00")
    body = bytes((seq_b, inv_b)) + padded
    chk = (~sum(body)) & 0xFFFF
    return body + struct.pack(">H", chk)


class SerialDownloader:
    """Downloads compiled dciot_build/private files over a native Linux serial device."""

    def __init__(self, port: str, baudrate: int = 9600, timeout: float = 2.0) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def handshake(self) -> tuple[bool, str]:
        """Send EE 04 handshake, GetScreen (EE B1 01), and ReadRTC (EE 82) to probe hardware."""
        try:
            with serial.Serial(self.port, self.baudrate, timeout=0.5) as ser:
                ser.reset_input_buffer()
                ser.write(cmd_handshake())
                ser.flush()
                time.sleep(0.15)
                r1 = ser.read(64)

                ser.write(cmd_get_screen())
                ser.flush()
                time.sleep(0.15)
                r2 = ser.read(64)

                ser.write(build_frame(bytes([CMD_READ_RTC])))
                ser.flush()
                time.sleep(0.15)
                r3 = ser.read(64)

                all_rx = r1 + r2 + r3
                if cmd_handshake_ack() in all_rx:
                    frames = FrameStreamParser().feed(all_rx)
                    summary = " | ".join(describe_frame(f) for f in frames)
                    return True, f"连接成功 ({self.port} @ {self.baudrate} bps): {summary}"
                if all_rx:
                    return False, f"收到非预期响应: {all_rx.hex(' ').upper()}"
                return False, f"超时无响应 ({self.port} @ {self.baudrate} bps)，请确认波特率与 TX/RX 接线"
        except Exception as e:
            return False, f"打开串口失败: {e}"

    def download_single_file(
        self,
        ser: serial.Serial,
        local_path: Path,
        remote_rel: str,
        block_size: int = 2048,
        dl_baudrate: int = 115200,
        on_chunk: Callable[[int], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]:
        """Transfer one file over an open serial connection using exact FSerialDownloadFile protocol."""
        data = local_path.read_bytes()
        remote_win = "3:\\" + remote_rel.replace("/", "\\").lstrip("\\")
        chunk_sz = block_size
        if on_log:
            on_log(f"正在传输 {remote_win} ({len(data)} 字节, chunk={chunk_sz}, speed={dl_baudrate or ser.baudrate})...")

        hdr = build_fserial_header(remote_win, len(data), chunk_size=chunk_sz, dl_baudrate=dl_baudrate)
        reply = b""
        for _attempt in range(3):
            ser.reset_input_buffer()
            ser.write(hdr)
            ser.flush()
            reply = self._read_until_tail(ser, timeout=1.5)
            if len(reply) >= 3 and reply[1] == 0xFB and reply[2] == 0x01:
                break
            time.sleep(0.3)
        if len(reply) < 3 or reply[1] != 0xFB or reply[2] != 0x01:
            return False, f"文件头未收到设备就绪应答 (期望 EE FB 01, 实际={reply.hex(' ').upper()}): {remote_win}"

        orig_baud = ser.baudrate
        if dl_baudrate > 0 and dl_baudrate != orig_baud:
            ser.baudrate = dl_baudrate
            time.sleep(0.1)

        try:
            seq = 0
            for off in range(0, len(data), chunk_sz):
                if self._cancel:
                    return False, "用户已取消下载"
                chunk = data[off : off + chunk_sz]
                pkt = build_fserial_data_packet(seq, chunk, chunk_sz)
                next_seq = (seq + 1) & 0xFF
                next_inv = (~next_seq) & 0xFF
                if not self._send_packet_with_retry(ser, pkt, bytes((next_seq, next_inv))):
                    return False, f"数据块传输失败 ({remote_win} seq={seq} @ 0x{off:x})"
                seq = next_seq
                if on_chunk:
                    on_chunk(len(chunk))
            return True, f"完成 {remote_win} ({len(data)} 字节)"
        finally:
            # Match VisualTFT.exe 0x482194 & 0x4821b7: 500ms flush wait, restore baudrate, 500ms settle
            time.sleep(0.5)
            if ser.baudrate != orig_baud:
                ser.baudrate = orig_baud
            time.sleep(0.5)

    def download_directory(
        self,
        private_dir: Path,
        block_size: int = 2048,
        enter_bootloader: bool = False,
        dl_baudrate: int = 460800,
        reset_after: bool = True,
        on_progress: Callable[[DownloadProgress], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]:
        """Stream all compiled firmware files in dciot_build/private using Dacai M/F-series EE FB protocol."""
        self._cancel = False
        all_files = {p.relative_to(private_dir).as_posix(): p for p in private_dir.rglob("*") if p.is_file()}
        # Skip ctrlboard.ini(.crc) unless requested; follow official VisualTFT order
        ordered_rels: list[str] = []
        for rel in M_SERIES_ORDERED_FILES:
            if rel in all_files:
                ordered_rels.append(rel)
        for rel in sorted(all_files):
            if rel not in ordered_rels and not rel.startswith("ctrlboard.ini"):
                ordered_rels.append(rel)
        if not ordered_rels:
            return False, f"目录为空: {private_dir}"

        total_bytes = sum(all_files[r].stat().st_size for r in ordered_rels)
        sent_bytes = 0

        def log(msg: str) -> None:
            if on_log:
                on_log(msg)

        try:
            with serial.Serial(self.port, self.baudrate, timeout=self.timeout) as ser:
                ser.reset_input_buffer()
                log(f"发送解锁序列到 {self.port} ({self.baudrate} bps)...")
                ser.write(UNLOCK_DOWNLOAD_MAGIC)
                ser.flush()
                time.sleep(1.0)
                ser.reset_input_buffer()

                if enter_bootloader:
                    log("发送格式化/进入下载区指令 (EE AB BA AA BB 36 3F)...")
                    ser.write(ENTER_BOOTLOADER_CMD)
                    ser.flush()
                    time.sleep(3.0)
                    ser.reset_input_buffer()

                for rel in ordered_rels:
                    if self._cancel:
                        return False, "用户已取消下载"

                    def _on_chunk(n: int, r: str = rel) -> None:
                        nonlocal sent_bytes
                        sent_bytes += n
                        if on_progress:
                            on_progress(DownloadProgress("downloading", r, sent_bytes, total_bytes))

                    ok, msg = self.download_single_file(
                        ser,
                        all_files[rel],
                        rel,
                        block_size=block_size,
                        dl_baudrate=dl_baudrate,
                        on_chunk=_on_chunk,
                        on_log=log,
                    )
                    if not ok:
                        return False, msg

                if reset_after:
                    log("全部文件传输完成，发送设备复位指令 (EE 07 35 5A 53 A5)...")
                    ser.write(RESET_DEVICE_CMD)
                    ser.flush()
                    time.sleep(0.3)

                return True, f"串口下载完成: 共 {len(ordered_rels)} 个文件 ({total_bytes:,} 字节)"
        except Exception as e:
            return False, f"串口下载异常: {e}"

    @staticmethod
    def _read_until_tail(ser: serial.Serial, timeout: float = 1.5) -> bytes:
        buf = bytearray()
        deadline = time.monotonic() + timeout
        old_timeout = ser.timeout
        ser.timeout = 0.05
        try:
            while time.monotonic() < deadline:
                chunk = ser.read(max(1, ser.in_waiting))
                if chunk:
                    buf.extend(chunk)
                    if b"\xFF\xFC\xFF\xFF" in buf:
                        break
        finally:
            ser.timeout = old_timeout
        return bytes(buf)

    def _send_packet_with_retry(self, ser: serial.Serial, pkt: bytes, expected_ack: bytes, retries: int = 3) -> bool:
        for _ in range(retries):
            ser.reset_input_buffer()
            ser.write(pkt)
            ser.flush()
            ack = ser.read(2)
            if ack == expected_ack:
                return True
        return False
