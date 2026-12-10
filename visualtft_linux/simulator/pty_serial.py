"""Native Linux PTY virtual serial port & physical serial transport for simulator."""

from __future__ import annotations

import os
from pathlib import Path
import pty
import select
import termios
import threading
import tty
from typing import Callable

import serial
from serial.tools import list_ports


def list_linux_serial_ports() -> list[tuple[str, str]]:
    """Return list of (device_path, description) for real connected serial ports."""
    ports: list[tuple[str, str]] = []
    for p in list_ports.comports():
        # Filter out 32 non-existent onboard /dev/ttyS* stubs with hwid == 'n/a'
        if p.device.startswith("/dev/ttyS") and (p.hwid in ("n/a", "", None)):
            continue
        ports.append((p.device, f"{p.device} - {p.description}"))
    ports.sort(key=lambda x: (0 if "ttyUSB" in x[0] else 1, x[0]))
    return ports


class VirtualPtyPort:
    """Creates a Linux PTY pair (no root / no com0com needed) with an optional stable symlink."""

    def __init__(
        self,
        on_rx: Callable[[bytes], None],
        symlink_path: str | Path | None = "/tmp/visualtft_vcom0",
    ) -> None:
        self._on_rx = on_rx
        self._symlink_path = Path(symlink_path) if symlink_path else None
        self._master_fd: int | None = None
        self._slave_fd: int | None = None
        self.slave_name: str = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_open(self) -> bool:
        return self._master_fd is not None

    @property
    def display_path(self) -> str:
        if self._symlink_path and self._symlink_path.is_symlink():
            return f"{self._symlink_path} -> {self.slave_name}"
        return self.slave_name

    def start(self) -> str:
        if self._master_fd is not None:
            return self.slave_name
        master_fd, slave_fd = pty.openpty()
        tty.setraw(master_fd, termios.TCSANOW)
        tty.setraw(slave_fd, termios.TCSANOW)
        slave_name = os.ttyname(slave_fd)
        os.chmod(slave_name, 0o666)

        if self._symlink_path:
            try:
                if self._symlink_path.exists() or self._symlink_path.is_symlink():
                    self._symlink_path.unlink()
                self._symlink_path.symlink_to(slave_name)
            except OSError:
                pass

        self._master_fd = master_fd
        self._slave_fd = slave_fd
        self.slave_name = slave_name
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, daemon=True, name="VisualTFT-PTY")
        self._thread.start()
        return slave_name

    def write(self, data: bytes) -> None:
        if self._master_fd is None or not data:
            return
        try:
            os.write(self._master_fd, data)
        except OSError:
            pass

    def _read_loop(self) -> None:
        while not self._stop.is_set() and self._master_fd is not None:
            try:
                rlist, _, _ = select.select([self._master_fd], [], [], 0.1)
                if rlist:
                    chunk = os.read(self._master_fd, 4096)
                    if chunk:
                        self._on_rx(chunk)
            except OSError:
                break

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        for fd in (self._master_fd, self._slave_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._master_fd = None
        self._slave_fd = None
        if self._symlink_path and self._symlink_path.is_symlink():
            try:
                self._symlink_path.unlink()
            except OSError:
                pass
        self.slave_name = ""


class PhysicalSerialBridge:
    """Connects simulator directly to a real Linux UART (/dev/ttyUSB*, /dev/ttyACM*)."""

    def __init__(self, on_rx: Callable[[bytes], None]) -> None:
        self._on_rx = on_rx
        self._ser: serial.Serial | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def open(self, port: str, baudrate: int = 9600) -> None:
        self.close()
        self._ser = serial.Serial(port=port, baudrate=baudrate, timeout=0.1)
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, daemon=True, name="VisualTFT-UART")
        self._thread.start()

    def write(self, data: bytes) -> None:
        if self._ser and self._ser.is_open and data:
            try:
                self._ser.write(data)
            except serial.SerialException:
                pass

    def _read_loop(self) -> None:
        while not self._stop.is_set() and self._ser and self._ser.is_open:
            try:
                n = self._ser.in_waiting
                chunk = self._ser.read(max(1, n))
                if chunk:
                    self._on_rx(chunk)
            except (serial.SerialException, OSError):
                break

    def close(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        if self._ser:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None
