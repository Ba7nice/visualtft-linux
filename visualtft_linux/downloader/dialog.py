"""PyQt6 Hardware Download Dialog (SD/U-disk, Serial UART, USB Loader)."""

from __future__ import annotations

from pathlib import Path
import threading

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from visualtft_linux.core.compiler import VisualTFTCompiler
from visualtft_linux.core.project import VisualTFTProject
from visualtft_linux.downloader.sd_export import detect_removable_mounts, export_to_sdcard
from visualtft_linux.downloader.serial_dl import DownloadProgress, SerialDownloader
from visualtft_linux.downloader.usb_dl import UDEV_RULE_CONTENT, UsbDownloader, detect_dacai_usb_device
from visualtft_linux.simulator.pty_serial import list_linux_serial_ports


class DownloadDialog(QDialog):
    _log_sig = pyqtSignal(str)
    _prog_sig = pyqtSignal(int, int, str)
    _done_sig = pyqtSignal(bool, str)

    def __init__(self, project: VisualTFTProject, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(f"下载与烧录 - {project.name} ({project.device.type_name})")
        self.resize(640, 480)
        self._active_dl: SerialDownloader | UsbDownloader | None = None

        self._log_sig.connect(self._append_log)
        self._prog_sig.connect(self._update_progress)
        self._done_sig.connect(self._on_finished)

        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)

        self._auto_compile = QCheckBox("下载前自动重新编译工程 (生成 dciot_build/private)")
        self._auto_compile.setChecked(True)
        lay.addWidget(self._auto_compile)

        tabs = QTabWidget()
        tabs.addTab(self._build_vscreen_tab(), "烧录到虚拟屏 (PC 模拟)")
        tabs.addTab(self._build_sd_tab(), "SD卡 / U盘导出")
        tabs.addTab(self._build_serial_tab(), "物理串口下载")
        tabs.addTab(self._build_usb_tab(), "USB 高速下载")
        lay.addWidget(tabs)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        lay.addWidget(self._progress)

        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        lay.addWidget(self._log_view, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

    def _build_vscreen_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel(
            "编译工程生成 dciot_build/private（含 main.lua），并在 PC 上启动内置 Lua 5.1 VM 的\n"
            "虚拟串口屏模拟器，同时暴露 Linux PTY 虚拟串口（默认 /tmp/visualtft_vcom0）。"
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        self._vscreen_pty_edit = QLineEdit("/tmp/visualtft_vcom0")
        form = QFormLayout()
        form.addRow("虚拟串口软链:", self._vscreen_pty_edit)
        lay.addLayout(form)
        btn = QPushButton("编译并烧录到虚拟屏")
        btn.clicked.connect(self._do_vscreen_flash)
        lay.addWidget(btn)
        lay.addStretch(1)
        return w

    def _build_sd_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)

        self._mount_combo = QComboBox()
        self._sd_path = QLineEdit()
        self._refresh_mounts()
        mrow = QHBoxLayout()
        mrow.addWidget(self._mount_combo, 1)
        rbtn = QPushButton("刷新磁盘")
        rbtn.clicked.connect(self._refresh_mounts)
        mrow.addWidget(rbtn)
        form.addRow("检测到的移动存储:", mrow)

        brow = QHBoxLayout()
        brow.addWidget(self._sd_path, 1)
        bbtn = QPushButton("选择目录...")
        bbtn.clicked.connect(self._browse_sd)
        brow.addWidget(bbtn)
        form.addRow("目标根目录:", brow)

        exp_btn = QPushButton("导出 dciot_build/private 到存储卡")
        exp_btn.clicked.connect(self._do_sd_export)
        form.addRow(exp_btn)
        return w

    def _build_serial_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)

        self._ser_combo = QComboBox()
        self._refresh_serial()
        srow = QHBoxLayout()
        srow.addWidget(self._ser_combo, 1)
        rbtn = QPushButton("刷新串口")
        rbtn.clicked.connect(self._refresh_serial)
        srow.addWidget(rbtn)
        form.addRow("Linux 串口设备:", srow)

        self._baud_combo = QComboBox()
        for b in [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]:
            self._baud_combo.addItem(str(b), b)
        self._baud_combo.setCurrentText(str(self.project.baudrate))
        form.addRow("当前通信波特率:", self._baud_combo)

        self._dl_baud_combo = QComboBox()
        for b, lbl in [
            (460800, "460800 bps (推荐高速)"),
            (115200, "115200 bps (稳健)"),
            (230400, "230400 bps"),
            (921600, "921600 bps (极速)"),
            (0, "保持当前波特率 (不切速)"),
        ]:
            self._dl_baud_combo.addItem(lbl, b)
        form.addRow("下载加速波特率:", self._dl_baud_combo)

        self._enter_boot = QCheckBox("下载前格式化分区 (EE AB BA AA BB 36 3F，普通更新无需勾选)")
        self._enter_boot.setChecked(False)
        form.addRow(self._enter_boot)

        arow = QHBoxLayout()
        hs_btn = QPushButton("测试握手 (EE 04)")
        hs_btn.clicked.connect(self._do_serial_handshake)
        dl_btn = QPushButton("开始串口下载")
        dl_btn.clicked.connect(self._do_serial_download)
        arow.addWidget(hs_btn)
        arow.addWidget(dl_btn)
        form.addRow(arow)
        return w

    def _build_usb_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self._usb_status = QLabel()
        self._refresh_usb()
        lay.addWidget(self._usb_status)

        row = QHBoxLayout()
        det_btn = QPushButton("检测 USB 设备 (1514:5534)")
        det_btn.clicked.connect(self._refresh_usb)
        dl_btn = QPushButton("开始 USB 下载")
        dl_btn.clicked.connect(self._do_usb_download)
        udev_btn = QPushButton("查看 udev 权限规则")
        udev_btn.clicked.connect(self._show_udev_rule)
        row.addWidget(det_btn)
        row.addWidget(dl_btn)
        row.addWidget(udev_btn)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _refresh_mounts(self) -> None:
        self._mount_combo.clear()
        mounts = detect_removable_mounts()
        for m in mounts:
            self._mount_combo.addItem(str(m), str(m))
        if mounts:
            self._sd_path.setText(str(mounts[0]))
        else:
            self._mount_combo.addItem("(未检测到已挂载 SD 卡/U盘，可手动选择目录)", "")

    def _browse_sd(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择 SD 卡 / U 盘根目录")
        if d:
            self._sd_path.setText(d)

    def _refresh_serial(self) -> None:
        self._ser_combo.clear()
        ports = list_linux_serial_ports()
        for dev, label in ports:
            self._ser_combo.addItem(label, dev)
        if not ports:
            self._ser_combo.addItem("(未检测到 /dev/ttyUSB* 或 /dev/ttyACM*)", "")

    def _refresh_usb(self) -> None:
        _, msg = detect_dacai_usb_device()
        self._usb_status.setText(msg)

    def _show_udev_rule(self) -> None:
        QMessageBox.information(
            self,
            "Linux USB Loader udev 规则",
            "将以下规则写入 /etc/udev/rules.d/99-visualtft-loader.rules 并执行\n"
            "sudo udevadm control --reload-rules && sudo udevadm trigger：\n\n"
            + UDEV_RULE_CONTENT,
        )

    def _ensure_compiled(self) -> Path | None:
        if self._auto_compile.isChecked():
            self._append_log("正在编译工程...")
            res = VisualTFTCompiler(self.project).compile()
            for line in res.logs:
                self._append_log(line)
            if not res.success:
                QMessageBox.critical(self, "编译失败", "\n".join(res.errors))
                return None
            return res.dciot_dir
        dciot = self.project.project_dir / "dciot_build"
        if not (dciot / "private").exists():
            QMessageBox.warning(self, "提示", "尚未找到 dciot_build/private，请勾选自动编译或先编译工程。")
            return None
        return dciot

    def _do_vscreen_flash(self) -> None:
        from visualtft_linux.simulator.window import SimulatorWindow

        dciot = self._ensure_compiled()
        if not dciot:
            return
        pty_link = self._vscreen_pty_edit.text().strip() or None
        win = SimulatorWindow(
            self.project,
            parent=self.parentWidget(),
            pty_link=pty_link,
            compiled_private_dir=dciot / "private",
        )
        win.show()
        self._vscreen_window = win
        self._progress.setValue(100)
        self._append_log(f"已烧录并启动虚拟屏: {dciot / 'private'} (PTY: {pty_link or '动态'})")

    def _do_sd_export(self) -> None:
        target = self._sd_path.text().strip() or (self._mount_combo.currentData() or "")
        if not target:
            QMessageBox.warning(self, "提示", "请先选择目标目录。")
            return
        dciot = self._ensure_compiled()
        if not dciot:
            return
        res = export_to_sdcard(dciot, Path(target))
        self._append_log(res.message)
        if res.success:
            self._progress.setValue(100)
            QMessageBox.information(self, "导出成功", res.message)
        else:
            QMessageBox.critical(self, "导出失败", res.message)

    def _do_serial_handshake(self) -> None:
        port = self._ser_combo.currentData()
        if not port:
            QMessageBox.warning(self, "提示", "没有可用的串口设备。")
            return
        baud = int(self._baud_combo.currentData() or 115200)
        ok, msg = SerialDownloader(port, baud).handshake()
        self._append_log(msg)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "握手测试", msg)

    def _do_serial_download(self) -> None:
        port = self._ser_combo.currentData()
        if not port:
            QMessageBox.warning(self, "提示", "没有可用的串口设备。")
            return
        dciot = self._ensure_compiled()
        if not dciot:
            return
        baud = int(self._baud_combo.currentData() or 9600)
        dl_baud = int(self._dl_baud_combo.currentData() or 0)
        dl = SerialDownloader(port, baud)
        self._active_dl = dl

        def worker() -> None:
            ok, msg = dl.download_directory(
                dciot / "private",
                block_size=self.project.device.block_size,
                enter_bootloader=self._enter_boot.isChecked(),
                dl_baudrate=dl_baud,
                on_progress=lambda p: self._prog_sig.emit(p.bytes_sent, p.total_bytes, p.current_file),
                on_log=lambda m: self._log_sig.emit(m),
            )
            self._done_sig.emit(ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _do_usb_download(self) -> None:
        dciot = self._ensure_compiled()
        if not dciot:
            return
        dl = UsbDownloader()
        self._active_dl = dl

        def worker() -> None:
            ok, msg = dl.download_directory(
                dciot / "private",
                on_progress=lambda p: self._prog_sig.emit(p.bytes_sent, p.total_bytes, p.current_file),
                on_log=lambda m: self._log_sig.emit(m),
            )
            self._done_sig.emit(ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _append_log(self, msg: str) -> None:
        self._log_view.appendPlainText(msg)

    def _update_progress(self, sent: int, total: int, cur_file: str) -> None:
        pct = int(sent * 100 / max(1, total))
        self._progress.setValue(pct)
        self._progress.setFormat(f"{pct}% - {cur_file}")

    def _on_finished(self, ok: bool, msg: str) -> None:
        self._active_dl = None
        self._append_log(msg)
        if ok:
            self._progress.setValue(100)
            QMessageBox.information(self, "下载完成", msg)
        else:
            QMessageBox.warning(self, "下载未完成", msg)
