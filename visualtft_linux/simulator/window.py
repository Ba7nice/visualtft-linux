"""PyQt6 interactive Virtual Serial Screen Simulator & PTY Protocol Debugger."""

from __future__ import annotations

from pathlib import Path
import re

from PIL import Image
from PyQt6.QtCore import Qt, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from visualtft_linux.core.hmi_protocol import (
    cmd_handshake,
    cmd_set_icon_frame,
    cmd_set_text,
    cmd_switch_screen,
    describe_frame,
    parse_rgb_str,
)
from visualtft_linux.core.icon_codec import load_any_image_frames
from visualtft_linux.core.project import VisualTFTProject, WidgetItem, resolve_project_path
from visualtft_linux.simulator.engine import SimulatorEngine
from visualtft_linux.simulator.pty_serial import PhysicalSerialBridge, VirtualPtyPort, list_linux_serial_ports


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


class VirtualScreenCanvas(QWidget):
    """Interactive touchscreen viewport rendering the active VisualTFT page."""

    def __init__(self, engine: SimulatorEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.project = engine.project
        self._pixmap_cache: dict[tuple[str, int, int], list[QPixmap]] = {}
        self._pressed_btn: tuple[int, WidgetItem] | None = None
        dev = self.project.device
        self.setFixedSize(dev.width, dev.height)
        self.setMouseTracking(True)

    def _get_frames(self, rel_path: str, w: int, h: int) -> list[QPixmap]:
        key = (rel_path, w, h)
        if key in self._pixmap_cache:
            return self._pixmap_cache[key]
        p = resolve_project_path(self.project.project_dir, rel_path)
        if p is None or not p.exists():
            self._pixmap_cache[key] = []
            return []
        try:
            frames = load_any_image_frames(p)
            pixs = [
                pil_to_qpixmap(fr.resize((w, h), Image.Resampling.LANCZOS) if fr.size != (w, h) else fr)
                for fr in frames
            ]
        except Exception:
            pixs = []
        self._pixmap_cache[key] = pixs
        return pixs

    def _font_for(self, font_id: int) -> QFont:
        f = self.project.font_config.get_font(font_id)
        px = f.height if f else 18
        qf = QFont("WenQuanYi Micro Hei")
        qf.setPixelSize(max(8, px))
        return qf

    def _paint_page(self, painter: QPainter, page_id: int) -> None:
        page = self.project.pages[page_id]
        if not page.bk_transparent:
            if page.bk_image:
                pixs = self._get_frames(page.bk_image, page.width, page.height)
                if pixs:
                    painter.drawPixmap(0, 0, pixs[0])
                else:
                    r, g, b = parse_rgb_str(page.bk_color, (0, 0, 255))
                    painter.fillRect(0, 0, page.width, page.height, QColor(r, g, b))
            else:
                r, g, b = parse_rgb_str(page.bk_color, (0, 0, 255))
                painter.fillRect(0, 0, page.width, page.height, QColor(r, g, b))

        for it in page.items:
            st = self.engine.get_control_state(page_id, it.control_id)
            if st and not st.visible and it.widget_type != "menu":
                continue
            rect = QRect(it.x, it.y, it.width, it.height)
            t = it.widget_type

            if t == "image":
                pixs = self._get_frames(it.get_str("url"), it.width, it.height)
                if pixs:
                    painter.drawPixmap(it.x, it.y, pixs[0])

            elif t == "animation":
                pixs = self._get_frames(it.get_str("frame_list"), it.width, it.height)
                if pixs:
                    idx = st.frame_index % len(pixs) if st else 0
                    painter.drawPixmap(it.x, it.y, pixs[idx])

            elif t == "button":
                pressed = bool(st and st.button_pressed)
                url = it.get_str("url_down") if pressed else it.get_str("url_up")
                if url:
                    pixs = self._get_frames(url, it.width, it.height)
                    if pixs:
                        painter.drawPixmap(it.x, it.y, pixs[0])
                elif pressed:
                    painter.fillRect(rect, QColor(56, 189, 248, 70))
                    painter.setPen(QPen(QColor(56, 189, 248, 200), 2))
                    painter.drawRect(rect)

            elif t == "text":
                if it.get_int("show_bk", 0) == 1:
                    r, g, b = parse_rgb_str(it.get_str("bk_color"), (0, 0, 0))
                    painter.fillRect(rect, QColor(r, g, b))
                r, g, b = parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
                painter.setPen(QColor(r, g, b))
                painter.setFont(self._font_for(it.get_int("font", 10)))
                painter.drawText(rect, self._qt_align(it), it.get_str("text", ""))

            elif t == "text_display":
                if it.get_int("show_bkg_style", 0) == 1:
                    r, g, b = st.bkg_color if st else parse_rgb_str(it.get_str("bkg_color"), (0, 255, 0))
                    painter.fillRect(rect, QColor(r, g, b))
                r, g, b = st.fore_color if st else parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
                painter.setPen(QColor(r, g, b))
                qf = self._font_for(it.get_int("font", 10))
                painter.setFont(qf)
                txt = st.text if st else it.get_str("text", "")
                if it.get_int("password", 0) == 1 and txt:
                    txt = "*" * len(txt)
                if st and st.roll_speed > 0 and txt:
                    painter.save()
                    painter.setClipRect(rect)
                    fm = painter.fontMetrics()
                    tw = max(1, fm.horizontalAdvance(txt))
                    span = tw + rect.width()
                    x_pos = rect.right() - int(st.roll_offset % span)
                    painter.drawText(x_pos, rect.y() + (rect.height() + fm.ascent() - fm.descent()) // 2, txt)
                    painter.restore()
                else:
                    painter.drawText(rect, self._qt_align(it), txt)

            elif t == "rtc":
                r, g, b = parse_rgb_str(it.get_str("fore_color"), (255, 255, 255))
                painter.setPen(QColor(r, g, b))
                painter.setFont(self._font_for(it.get_int("font", 14)))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.engine.format_rtc(it))

        # Draw open popup menu on top of everything
        if self.engine.active_popup_menu and self.engine.active_popup_menu[0] == page_id:
            menu_cid = self.engine.active_popup_menu[1]
            for it in page.items:
                if it.widget_type == "menu" and it.control_id == menu_cid:
                    self._paint_menu(painter, page_id, it)

    def _paint_menu(self, painter: QPainter, page_id: int, it: WidgetItem) -> None:
        st = self.engine.get_control_state(page_id, it.control_id)
        if not st or not st.options:
            return
        rect = QRect(it.x, it.y, it.width, it.height)
        br, bg, bb = parse_rgb_str(it.get_str("bk_color"), (192, 192, 192))
        fr, fg, fb = parse_rgb_str(it.get_str("fore_color"), (0, 0, 255))
        painter.fillRect(rect, QColor(br, bg, bb, 245))
        painter.setPen(QPen(QColor(60, 60, 60), 1))
        painter.drawRect(rect)
        row_h = max(16, it.height // len(st.options))
        painter.setFont(self._font_for(it.get_int("font", 10)))
        for idx, opt in enumerate(st.options):
            r = QRect(it.x, it.y + idx * row_h, it.width, row_h)
            painter.setPen(QColor(fr, fg, fb))
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, opt)
            painter.setPen(QColor(150, 150, 150))
            painter.drawLine(r.left(), r.bottom(), r.right(), r.bottom())

    @staticmethod
    def _qt_align(it: WidgetItem) -> Qt.AlignmentFlag:
        ah = it.get_int("text_align", 0)
        av = it.get_int("text_align_v", 1)
        h_flag = {
            0: Qt.AlignmentFlag.AlignLeft,
            1: Qt.AlignmentFlag.AlignHCenter,
            2: Qt.AlignmentFlag.AlignRight,
        }.get(ah, Qt.AlignmentFlag.AlignLeft)
        v_flag = {
            0: Qt.AlignmentFlag.AlignTop,
            1: Qt.AlignmentFlag.AlignVCenter,
            2: Qt.AlignmentFlag.AlignBottom,
        }.get(av, Qt.AlignmentFlag.AlignVCenter)
        return h_flag | v_flag

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cur_id = self.engine.current_page_id
        cur_page = self.project.pages[cur_id]
        if cur_page.bk_transparent and self.engine.base_page_id != cur_id:
            self._paint_page(painter, self.engine.base_page_id)
        self._paint_page(painter, cur_id)
        if self.engine.backlight < 255:
            alpha = max(0, min(230, 255 - self.engine.backlight))
            painter.fillRect(self.rect(), QColor(0, 0, 0, alpha))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pt = event.position().toPoint()
        page_id = self.engine.current_page_id
        page = self.project.pages[page_id]

        # Check active popup menu first
        if self.engine.active_popup_menu and self.engine.active_popup_menu[0] == page_id:
            menu_cid = self.engine.active_popup_menu[1]
            for it in page.items:
                if it.widget_type == "menu" and it.control_id == menu_cid:
                    r = QRect(it.x, it.y, it.width, it.height)
                    st = self.engine.get_control_state(page_id, menu_cid)
                    if r.contains(pt) and st and st.options:
                        row_h = max(16, it.height // len(st.options))
                        idx = min(len(st.options) - 1, max(0, (pt.y() - it.y) // row_h))
                        self.engine.select_menu_item(page_id, menu_cid, idx)
                        return
            # Click outside closes menu
            mst = self.engine.get_control_state(page_id, menu_cid)
            if mst:
                mst.menu_open = False
                mst.visible = False
            self.engine.active_popup_menu = None
            self.update()
            return

        # Hit-test buttons & editable text_display in reverse Z-order
        for it in reversed(page.items):
            r = QRect(it.x, it.y, it.width, it.height)
            if not r.contains(pt):
                continue
            if it.widget_type == "button":
                if it.get_int("need_login", 0) == 1:
                    expected = it.get_str("login_password", "888888")
                    pwd, ok = QInputDialog.getText(
                        self,
                        "密码验证",
                        f"控件 {it.name} 需要输入密码:",
                        QLineEdit.EchoMode.Password,
                    )
                    if not ok or pwd != expected:
                        if ok:
                            QMessageBox.warning(self, "密码错误", "输入密码不正确。")
                        return
                self._pressed_btn = (page_id, it)
                self.engine.trigger_button(page_id, it, pressed=True)
                return
            if it.widget_type == "text_display" and it.get_int("input_mode", 0) != 0:
                st = self.engine.get_control_state(page_id, it.control_id)
                cur_val = st.text if st else ""
                new_val, ok = QInputDialog.getText(self, f"输入 ({it.name})", "请输入内容:", text=cur_val)
                if ok:
                    self.engine.commit_text_input(page_id, it.control_id, new_val)
                return

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pressed_btn is not None:
            sid, it = self._pressed_btn
            self._pressed_btn = None
            self.engine.trigger_button(sid, it, pressed=False)


class SimulatorWindow(QMainWindow):
    """Standalone or IDE-launched Virtual Serial Screen Simulator with PTY & Protocol Debugger."""

    _rx_signal = pyqtSignal(bytes)
    _log_signal = pyqtSignal(str, bytes)
    _state_signal = pyqtSignal()

    def __init__(self, project: VisualTFTProject, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(f"虚拟串口屏模拟器 - {project.name} ({project.device.type_name})")
        self.resize(1380, 760)

        self._pty = VirtualPtyPort(on_rx=self._on_transport_rx)
        self._uart = PhysicalSerialBridge(on_rx=self._on_transport_rx)

        self.engine = SimulatorEngine(
            project,
            on_tx=self._send_to_transport,
            on_state_changed=lambda: self._state_signal.emit(),
            on_log=lambda d, f: self._log_signal.emit(d, f),
        )

        self._rx_signal.connect(self._handle_rx_ui)
        self._log_signal.connect(self._append_log)
        self._state_signal.connect(self._refresh_ui)

        self._build_ui()

        # Start virtual PTY automatically so user can connect immediately
        try:
            self._pty.start()
            self._pty_label.setText(self._pty.display_path)
            self._pty_toggle_btn.setText("停止虚拟串口")
        except Exception as e:
            self._pty_label.setText(f"启动失败: {e}")

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(50)

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.setCentralWidget(splitter)

        # Left: Virtual screen viewport inside scroll area
        left = QWidget()
        left_lay = QVBoxLayout(left)
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("当前画面:"))
        self._page_combo = QComboBox()
        for idx, p in enumerate(self.project.pages):
            self._page_combo.addItem(f"[{idx}] {p.name}", idx)
        self._page_combo.setCurrentIndex(self.engine.current_page_id)
        self._page_combo.currentIndexChanged.connect(
            lambda idx: self.engine.switch_page(idx, notify_host=True) if idx != self.engine.current_page_id else None
        )
        top_bar.addWidget(self._page_combo, 1)
        left_lay.addLayout(top_bar)

        self.canvas = VirtualScreenCanvas(self.engine)
        scroll = QScrollArea()
        scroll.setWidget(self.canvas)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_lay.addWidget(scroll, 1)
        splitter.addWidget(left)

        # Right: Serial connection + Quick Command Builder + Protocol Log
        right = QWidget()
        rlay = QVBoxLayout(right)

        # 1. Virtual PTY group
        pty_grp = QGroupBox("Linux 虚拟串口 (PTY)")
        pty_lay = QVBoxLayout(pty_grp)
        self._pty_label = QLineEdit()
        self._pty_label.setReadOnly(True)
        pty_lay.addWidget(self._pty_label)
        pty_btns = QHBoxLayout()
        self._pty_toggle_btn = QPushButton("启动虚拟串口")
        self._pty_toggle_btn.clicked.connect(self._toggle_pty)
        copy_btn = QPushButton("复制路径")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText("/tmp/visualtft_vcom0"))
        pty_btns.addWidget(self._pty_toggle_btn)
        pty_btns.addWidget(copy_btn)
        pty_lay.addLayout(pty_btns)
        rlay.addWidget(pty_grp)

        # 2. Physical UART bridge group
        uart_grp = QGroupBox("物理串口直连 (/dev/ttyUSB*, /dev/ttyACM*)")
        uart_form = QFormLayout(uart_grp)
        self._port_combo = QComboBox()
        self._refresh_ports()
        uart_row = QHBoxLayout()
        uart_row.addWidget(self._port_combo, 1)
        ref_btn = QPushButton("刷新")
        ref_btn.clicked.connect(self._refresh_ports)
        uart_row.addWidget(ref_btn)
        uart_form.addRow("端口:", uart_row)

        self._baud_combo = QComboBox()
        for b in [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]:
            self._baud_combo.addItem(str(b), b)
        self._baud_combo.setCurrentText(str(self.project.baudrate))
        uart_form.addRow("波特率:", self._baud_combo)

        self._uart_btn = QPushButton("打开物理串口")
        self._uart_btn.clicked.connect(self._toggle_uart)
        uart_form.addRow(self._uart_btn)
        rlay.addWidget(uart_grp)

        # 3. Quick HMI Command Injection
        cmd_grp = QGroupBox("快捷指令注入 (模拟 MCU -> 串口屏)")
        cmd_form = QFormLayout(cmd_grp)
        self._cmd_ctrl_id = QSpinBox()
        self._cmd_ctrl_id.setRange(0, 65535)
        self._cmd_ctrl_id.setValue(2)
        self._cmd_text_val = QLineEdit("25.6")
        send_txt_btn = QPushButton("发送 SetText")
        send_txt_btn.clicked.connect(self._inject_set_text)
        row_t = QHBoxLayout()
        row_t.addWidget(self._cmd_ctrl_id)
        row_t.addWidget(self._cmd_text_val, 1)
        row_t.addWidget(send_txt_btn)
        cmd_form.addRow("控件ID/文本:", row_t)

        self._cmd_frame_idx = QSpinBox()
        self._cmd_frame_idx.setRange(0, 255)
        send_fr_btn = QPushButton("发送 SetIconFrame")
        send_fr_btn.clicked.connect(self._inject_icon_frame)
        row_f = QHBoxLayout()
        row_f.addWidget(self._cmd_frame_idx)
        row_f.addWidget(send_fr_btn)
        hs_btn = QPushButton("握手 EE 04")
        hs_btn.clicked.connect(lambda: self.engine.feed_rx(cmd_handshake()))
        row_f.addWidget(hs_btn)
        cmd_form.addRow("图标帧/握手:", row_f)

        self._raw_hex_edit = QLineEdit("EE B1 00 00 01 FF FC FF FF")
        send_raw_btn = QPushButton("发送 HEX")
        send_raw_btn.clicked.connect(self._inject_raw_hex)
        row_r = QHBoxLayout()
        row_r.addWidget(self._raw_hex_edit, 1)
        row_r.addWidget(send_raw_btn)
        cmd_form.addRow("原始帧:", row_r)
        rlay.addWidget(cmd_grp)

        # 4. Protocol Monitor Log
        log_grp = QGroupBox("串口指令监视器 (EE ... FF FC FF FF)")
        log_lay = QVBoxLayout(log_grp)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setFont(QFont("Monospace", 9))
        log_lay.addWidget(self._log_view, 1)
        clr_btn = QPushButton("清空日志")
        clr_btn.clicked.connect(self._log_view.clear)
        log_lay.addWidget(clr_btn)
        rlay.addWidget(log_grp, 1)

        splitter.addWidget(right)
        splitter.setSizes([960, 420])

    def _refresh_ports(self) -> None:
        self._port_combo.clear()
        for dev, label in list_linux_serial_ports():
            self._port_combo.addItem(label, dev)
        if self._port_combo.count() == 0:
            self._port_combo.addItem("(无可用物理串口)", "")

    def _toggle_pty(self) -> None:
        if self._pty.is_open:
            self._pty.stop()
            self._pty_label.setText("(已停止)")
            self._pty_toggle_btn.setText("启动虚拟串口")
        else:
            self._pty.start()
            self._pty_label.setText(self._pty.display_path)
            self._pty_toggle_btn.setText("停止虚拟串口")

    def _toggle_uart(self) -> None:
        if self._uart.is_open:
            self._uart.close()
            self._uart_btn.setText("打开物理串口")
            return
        port = self._port_combo.currentData()
        if not port:
            QMessageBox.information(self, "提示", "未检测到可用的物理串口设备。")
            return
        baud = int(self._baud_combo.currentData() or 9600)
        try:
            self._uart.open(port, baud)
            self._uart_btn.setText(f"关闭 ({port})")
        except Exception as e:
            QMessageBox.critical(self, "串口打开失败", str(e))

    def _on_transport_rx(self, data: bytes) -> None:
        self._rx_signal.emit(data)

    def _handle_rx_ui(self, data: bytes) -> None:
        self.engine.feed_rx(data)

    def _send_to_transport(self, frame: bytes) -> None:
        self._pty.write(frame)
        self._uart.write(frame)

    def _append_log(self, direction: str, frame: bytes) -> None:
        desc = describe_frame(frame)
        self._log_view.appendPlainText(f"[{direction}] {desc}\n     HEX: {frame.hex(' ').upper()}")

    def _refresh_ui(self) -> None:
        if self._page_combo.currentIndex() != self.engine.current_page_id:
            self._page_combo.blockSignals(True)
            self._page_combo.setCurrentIndex(self.engine.current_page_id)
            self._page_combo.blockSignals(False)
        self.canvas.update()

    def _on_tick(self) -> None:
        if self.engine.tick(50):
            self.canvas.update()

    def _inject_set_text(self) -> None:
        frame = cmd_set_text(self.engine.current_page_id, self._cmd_ctrl_id.value(), self._cmd_text_val.text())
        self.engine.feed_rx(frame)

    def _inject_icon_frame(self) -> None:
        frame = cmd_set_icon_frame(self.engine.current_page_id, self._cmd_ctrl_id.value(), self._cmd_frame_idx.value())
        self.engine.feed_rx(frame)

    def _inject_raw_hex(self) -> None:
        tokens = re.findall(r"[0-9A-Fa-f]{2}", self._raw_hex_edit.text())
        if tokens:
            self.engine.feed_rx(bytes(int(t, 16) for t in tokens))

    def closeEvent(self, event) -> None:
        self._timer.stop()
        self._pty.stop()
        self._uart.close()
        super().closeEvent(event)
