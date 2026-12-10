"""Native Linux libusb-1.0 USB Loader driver for Dacai screens (VID=0x1514, PID=0x5534).

Endpoints verified against VisualTFT Downloader.exe:
- VID = 0x1514, PID = 0x5534
- Configuration = 1, Interface = 0
- Bulk OUT (Command) = 0x03, followed by 100ms delay & Bulk IN 0x81 expecting 0xCC
- Bulk OUT (Data)    = 0x02, followed by Bulk IN 0x81 expecting 0xCC
"""

from __future__ import annotations

import ctypes
import ctypes.util
from pathlib import Path
import struct
import time
from typing import Callable

from visualtft_linux.core.crc32_dacai import crc16_modbus
from visualtft_linux.core.hmi_protocol import build_frame
from visualtft_linux.downloader.serial_dl import DownloadProgress

DACAI_USB_VID = 0x1514
DACAI_USB_PID = 0x5534
EP_CMD_OUT = 0x03
EP_DATA_OUT = 0x02
EP_ACK_IN = 0x81
USB_ACK = 0xCC
USB_TIMEOUT_MS = 5000

UDEV_RULE_CONTENT = (
    '# Dacai VisualTFT USB Loader (VID 1514, PID 5534)\n'
    'SUBSYSTEM=="usb", ATTR{idVendor}=="1514", ATTR{idProduct}=="5534", MODE="0666", GROUP="plugdev"\n'
)


class _LibUsb1:
    """Minimal ctypes wrapper around system libusb-1.0.so.0 (zero external pip deps)."""

    def __init__(self) -> None:
        lib_name = ctypes.util.find_library("usb-1.0")
        if not lib_name:
            raise RuntimeError("系统未找到 libusb-1.0 共享库")
        self.lib = ctypes.CDLL(lib_name)

        self.lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self.lib.libusb_init.restype = ctypes.c_int

        self.lib.libusb_exit.argtypes = [ctypes.c_void_p]
        self.lib.libusb_exit.restype = None

        self.lib.libusb_open_device_with_vid_pid.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint16,
            ctypes.c_uint16,
        ]
        self.lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p

        self.lib.libusb_close.argtypes = [ctypes.c_void_p]
        self.lib.libusb_close.restype = None

        self.lib.libusb_set_configuration.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_set_configuration.restype = ctypes.c_int

        self.lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_claim_interface.restype = ctypes.c_int

        self.lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_release_interface.restype = ctypes.c_int

        self.lib.libusb_bulk_transfer.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint8,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_uint,
        ]
        self.lib.libusb_bulk_transfer.restype = ctypes.c_int


def detect_dacai_usb_device() -> tuple[bool, str]:
    """Check whether a Dacai VisualTFT USB Loader (1514:5534) is connected."""
    # Fast sysfs scan first (works even without root/udev rules so we can report permission issues)
    usb_sys = Path("/sys/bus/usb/devices")
    if usb_sys.exists():
        for dev in usb_sys.iterdir():
            vid_f = dev / "idVendor"
            pid_f = dev / "idProduct"
            if vid_f.exists() and pid_f.exists():
                try:
                    vid = vid_f.read_text().strip().lower()
                    pid = pid_f.read_text().strip().lower()
                    if vid == "1514" and pid == "5534":
                        return True, f"检测到 VisualTFT USB Loader (1514:5534, {dev.name})"
                except OSError:
                    continue
    return False, "未检测到 VisualTFT USB Loader (VID_1514&PID_5534)"


class UsbDownloader:
    """Direct libusb-1.0 bulk downloader for Dacai USB Loader."""

    def __init__(self) -> None:
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def download_directory(
        self,
        private_dir: Path,
        block_size: int = 4096,
        on_progress: Callable[[DownloadProgress], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> tuple[bool, str]:
        self._cancel = False
        files = sorted(p for p in private_dir.rglob("*") if p.is_file())
        if not files:
            return False, f"目录为空: {private_dir}"
        total_bytes = sum(f.stat().st_size for f in files)
        sent_bytes = 0

        def log(msg: str) -> None:
            if on_log:
                on_log(msg)

        try:
            usb = _LibUsb1()
        except Exception as e:
            return False, str(e)

        ctx = ctypes.c_void_p()
        if usb.lib.libusb_init(ctypes.byref(ctx)) != 0:
            return False, "libusb_init 失败"

        handle = None
        try:
            handle = usb.lib.libusb_open_device_with_vid_pid(ctx, DACAI_USB_VID, DACAI_USB_PID)
            if not handle:
                found, _ = detect_dacai_usb_device()
                if found:
                    return False, "检测到 USB 设备 (1514:5534) 但无访问权限，请先安装 udev 规则"
                return False, "未检测到 VisualTFT USB Loader (VID_1514&PID_5534)"

            usb.lib.libusb_set_configuration(handle, 1)
            if usb.lib.libusb_claim_interface(handle, 0) != 0:
                return False, "无法独占 USB 接口 0 (claim_interface 失败)"

            log("已连接 VisualTFT USB Loader (1514:5534)")

            for fpath in files:
                if self._cancel:
                    return False, "用户已取消下载"
                rel = fpath.relative_to(private_dir).as_posix()
                data = fpath.read_bytes()
                log(f"USB 传输 {rel} ({len(data)} 字节)...")

                file_crc = crc16_modbus(data)
                hdr = build_frame(
                    bytes([0xFB])
                    + rel.encode("ascii", errors="ignore")
                    + b"\x00"
                    + struct.pack(">IH", len(data), file_crc)
                )
                if not self._send_cmd(usb, handle, hdr):
                    return False, f"USB 命令发送失败 (EP 0x03 未收到 0xCC): {rel}"

                for off in range(0, len(data), block_size):
                    if self._cancel:
                        return False, "用户已取消下载"
                    chunk = data[off : off + block_size]
                    if not self._send_data(usb, handle, chunk):
                        return False, f"USB 数据发送失败 (EP 0x02 未收到 0xCC): {rel} @ 0x{off:x}"
                    sent_bytes += len(chunk)
                    if on_progress:
                        on_progress(DownloadProgress("usb_downloading", rel, sent_bytes, total_bytes))

            return True, f"USB 下载完成: 共 {len(files)} 个文件 ({total_bytes} 字节)"
        finally:
            if handle:
                usb.lib.libusb_release_interface(handle, 0)
                usb.lib.libusb_close(handle)
            usb.lib.libusb_exit(ctx)

    def _send_cmd(self, usb: _LibUsb1, handle: ctypes.c_void_p, data: bytes) -> bool:
        transferred = ctypes.c_int(0)
        rc = usb.lib.libusb_bulk_transfer(
            handle, EP_CMD_OUT, data, len(data), ctypes.byref(transferred), USB_TIMEOUT_MS
        )
        if rc != 0 or transferred.value <= 0:
            return False
        time.sleep(0.1)
        return self._read_ack(usb, handle)

    def _send_data(self, usb: _LibUsb1, handle: ctypes.c_void_p, data: bytes) -> bool:
        transferred = ctypes.c_int(0)
        rc = usb.lib.libusb_bulk_transfer(
            handle, EP_DATA_OUT, data, len(data), ctypes.byref(transferred), USB_TIMEOUT_MS
        )
        if rc != 0 or transferred.value <= 0:
            return False
        return self._read_ack(usb, handle)

    def _read_ack(self, usb: _LibUsb1, handle: ctypes.c_void_p) -> bool:
        buf = ctypes.create_string_buffer(1)
        transferred = ctypes.c_int(0)
        rc = usb.lib.libusb_bulk_transfer(
            handle, EP_ACK_IN, buf, 1, ctypes.byref(transferred), USB_TIMEOUT_MS
        )
        return rc == 0 and transferred.value == 1 and ord(buf.raw[0:1]) == USB_ACK
