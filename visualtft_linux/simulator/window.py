"""PyQt6 interactive Virtual Serial Screen Simulator & PTY Protocol Debugger."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from PIL import Image
from PyQt6.QtCore import Qt, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QImage, QMouseEvent, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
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

from visualtft_linux import ASSETS_DIR
from visualtft_linux.core.compiler import VisualTFTCompiler
from visualtft_linux.core.hmi_protocol import (
    cmd_handshake,
    cmd_set_icon_frame,
    cmd_set_text,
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


_REGISTERED_FONT_FAMILY: str | None = None


def _resolve_cjk_font_family() -> str:
    global _REGISTERED_FONT_FAMILY
    if _REGISTERED_FONT_FAMILY is not None:
        return _REGISTERED_FONT_FAMILY

    ttf_cand = ASSETS_DIR / "font" / "truefont" / "wqymicrohei.ttf"
    if ttf_cand.exists():
        fid = QFontDatabase.addApplicationFont(str(ttf_cand))
        if fid >= 0:
            fams = QFontDatabase.applicationFontFamilies(fid)
            if fams:
                _REGISTERED_FONT_FAMILY = fams[0]
                return _REGISTERED_FONT_FAMILY

    preferred = (
        "WenQuanYi Micro Hei",
        "WenQuanYi Zen Hei",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Microsoft YaHei",
        "DejaVu Sans",
    )
    available = set(QFontDatabase.families())
    for fam in preferred:
        if fam in available:
            _REGISTERED_FONT_FAMILY = fam
            return fam
    _REGISTERED_FONT_FAMILY = "Sans Serif"
    return _REGISTERED_FONT_FAMILY


def _encode_v6_line(payload: str) -> bytes:
    body = payload.strip()
    if body.startswith("$"):
        body = body[1:]
    if "*" in body:
        body = body.rpartition("*")[0]
    ck = sum(body.encode("ascii", errors="replace")) % 256
    return f"${body}*{ck:02X}\n".encode("ascii", errors="replace")


class VirtualScreenCanvas(QWidget):
    """Interactive touchscreen viewport rendering the active VisualTFT page."""

    def __init__(self, engine: SimulatorEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.project = engine.project
        self._pixmap_cache: dict[tuple[str, int, int], list[QPixmap]] = {}
        self._pressed_btn: tuple[int, WidgetItem] | None = None
        self._font_family: str | None = None
        dev = self.project.device
        self.setFixedSize(dev.width, dev.height)
        self.setMouseTracking(True)

    def clear_cache(self) -> None:
        self._pixmap_cache.clear()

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
        if self._font_family is None:
            self._font_family = _resolve_cjk_font_family()
        f = self.project.font_config.get_font(font_id)
        px = f.height if f else 18
        qf = QFont(self._font_family)
        qf.setPixelSize(max(8, px))
        return qf

    def _is_editable_rtc(self, it: WidgetItem) -> bool:
        return it.widget_type == "rtc" and (it.control_id != 91 or "Edit" in it.name)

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
                pressed = bool(st and st.button_pressed and st.enabled)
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
                    flags = self._qt_align(it)
                    if it.get_int("text_align_v", 1) == 0 or it.height >= qf.pixelSize() * 2:
                        flags |= Qt.TextFlag.TextWordWrap
                    painter.drawText(rect, flags, txt)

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

    def _hit_interactive(self, pt) -> WidgetItem | None:
        page_id = self.engine.current_page_id
        page = self.project.pages[page_id]
        for it in reversed(page.items):
            st = self.engine.get_control_state(page_id, it.control_id)
            if st is not None and (not st.visible or not st.enabled):
                continue
            r = QRect(it.x, it.y, it.width, it.height)
            if not r.contains(pt):
                continue
            if it.widget_type == "button":
                return it
            if it.widget_type == "text_display" and it.get_int("input_mode", 0) != 0:
                return it
            if self._is_editable_rtc(it):
                return it
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pt = event.position().toPoint()
        if self.engine.active_popup_menu or self._hit_interactive(pt) is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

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

        # Hit-test visible & enabled interactive widgets in reverse Z-order
        it = self._hit_interactive(pt)
        if it is None:
            return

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

        if self._is_editable_rtc(it):
            cur_str = self.engine.now_rtc().strftime("%Y-%m-%d %H:%M:%S")
            new_str, ok = QInputDialog.getText(
                self,
                f"设置 RTC 时间 ({it.name})",
                "格式 YYYY-MM-DD HH:MM:SS:",
                text=cur_str,
            )
            if ok:
                try:
                    dt = datetime.strptime(new_str.strip(), "%Y-%m-%d %H:%M:%S")
                    self.engine.set_rtc_datetime(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
                except ValueError:
                    QMessageBox.warning(self, "格式错误", "请按 YYYY-MM-DD HH:MM:SS 输入。")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pressed_btn is not None:
            sid, it = self._pressed_btn
            self._pressed_btn = None
            self.engine.trigger_button(sid, it, pressed=False)


class SimulatorWindow(QMainWindow):
    """Standalone or IDE-launched Virtual Serial Screen Simulator with Lua 5.1 & PTY."""

    _rx_signal = pyqtSignal(bytes)
    _log_signal = pyqtSignal(str, bytes)
    _lua_err_signal = pyqtSignal(str)
    _state_signal = pyqtSignal()

    def __init__(
        self,
        project: VisualTFTProject,
        parent: QWidget | None = None,
        *,
        pty_link: str | Path | None = "/tmp/visualtft_vcom0",
        enable_pty: bool = True,
        compiled_private_dir: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self._pty_link = pty_link
        self._compiled_private_dir = compiled_private_dir
        self._ascii_buf: dict[str, str] = {"RX": "", "TX": ""}

        self.setWindowTitle(f"虚拟串口屏模拟器 - {project.name} ({project.device.type_name})")
        self.resize(1440, 780)

        self._pty = VirtualPtyPort(on_rx=self._on_transport_rx, symlink_path=pty_link)
        self._uart = PhysicalSerialBridge(on_rx=self._on_transport_rx)

        lua_bytes = self._load_lua_bytes()
        self.engine = SimulatorEngine(
            project,
            on_tx=self._send_to_transport,
            on_state_changed=lambda: self._state_signal.emit(),
            on_log=lambda d, f: self._log_signal.emit(d, f),
            lua_source_bytes=lua_bytes,
            auto_init=False,
            on_lua_error=lambda msg: self._lua_err_signal.emit(msg),
        )

        self._rx_signal.connect(self._handle_rx_ui)
        self._log_signal.connect(self._append_log)
        self._lua_err_signal.connect(self._append_lua_error)
        self._state_signal.connect(self._refresh_ui)

        self._build_ui()

        if enable_pty:
            try:
                self._pty.start()
                self._pty_label.setText(self._pty.display_path)
                self._pty_toggle_btn.setText("停止虚拟串口")
            except Exception as e:
                self._pty_label.setText(f"启动失败: {e}")
        else:
            self._pty_label.setText("(未启用)")

        # Boot Lua 5.1 VM & invoke on_init() AFTER signals and PTY are wired
        self.engine.start()
        self._update_mode_badge()

        # 50 Hz tick gives smooth 80 ms Lua water-level animations
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(20)

    def _load_lua_bytes(self) -> bytes | None:
        if self._compiled_private_dir is not None:
            cand = self._compiled_private_dir / "main.lua"
            if cand.exists():
                return cand.read_bytes()
        cand = resolve_project_path(self.project.project_dir, "main.lua")
        if cand and cand.exists():
            return cand.read_bytes()
        return None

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
            lambda idx: self.engine.switch_page(idx, notify_host=True, trigger_lua=True)
            if idx != self.engine.current_page_id
            else None
        )
        top_bar.addWidget(self._page_combo, 1)

        self._mode_badge = QLabel("初始化中...")
        self._mode_badge.setStyleSheet(
            "padding: 3px 8px; border-radius: 4px; background: #0f172a; color: #38bdf8; font-weight: bold;"
        )
        top_bar.addWidget(self._mode_badge)

        rebuild_btn = QPushButton("编译重烧")
        rebuild_btn.clicked.connect(self._rebuild_and_reload)
        top_bar.addWidget(rebuild_btn)

        reset_btn = QPushButton("软复位")
        reset_btn.clicked.connect(self._soft_reset)
        top_bar.addWidget(reset_btn)

        snap_btn = QPushButton("截图 PNG")
        snap_btn.clicked.connect(self._save_screenshot)
        top_bar.addWidget(snap_btn)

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
        copy_btn.clicked.connect(self._copy_pty_path)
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
        for b in [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000]:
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

        self._v6_edit = QLineEdit("V6,PING")
        send_v6_btn = QPushButton("发送 V6 帧")
        send_v6_btn.clicked.connect(self._inject_v6_line)
        send_ascii_btn = QPushButton("发文本")
        send_ascii_btn.clicked.connect(self._inject_raw_ascii)
        row_v6 = QHBoxLayout()
        row_v6.addWidget(self._v6_edit, 1)
        row_v6.addWidget(send_v6_btn)
        row_v6.addWidget(send_ascii_btn)
        cmd_form.addRow("自由协议:", row_v6)

        self._cmd_ctrl_id = QSpinBox()
        self._cmd_ctrl_id.setRange(0, 65535)
        self._cmd_ctrl_id.setValue(2)
        self._cmd_text_val = QLineEdit("25.6")
        send_txt_btn = QPushButton("SetText")
        send_txt_btn.clicked.connect(self._inject_set_text)
        row_t = QHBoxLayout()
        row_t.addWidget(self._cmd_ctrl_id)
        row_t.addWidget(self._cmd_text_val, 1)
        row_t.addWidget(send_txt_btn)
        cmd_form.addRow("控件/文本:", row_t)

        self._cmd_frame_idx = QSpinBox()
        self._cmd_frame_idx.setRange(0, 255)
        send_fr_btn = QPushButton("SetIconFrame")
        send_fr_btn.clicked.connect(self._inject_icon_frame)
        row_f = QHBoxLayout()
        row_f.addWidget(self._cmd_frame_idx)
        row_f.addWidget(send_fr_btn)
        hs_btn = QPushButton("握手 EE 04")
        hs_btn.clicked.connect(lambda: self.engine.feed_rx(cmd_handshake()))
        row_f.addWidget(hs_btn)
        cmd_form.addRow("图标帧/握手:", row_f)

        self._raw_hex_edit = QLineEdit("EE B1 00 00 01 FF FC FF FF")
        send_raw_btn = QPushButton("发 HEX")
        send_raw_btn.clicked.connect(self._inject_raw_hex)
        row_r = QHBoxLayout()
        row_r.addWidget(self._raw_hex_edit, 1)
        row_r.addWidget(send_raw_btn)
        cmd_form.addRow("原始帧:", row_r)
        rlay.addWidget(cmd_grp)

        # 4. Protocol Monitor Log
        log_grp = QGroupBox("串口与 Lua 监视器 (V6 ASCII / EE HEX)")
        log_lay = QVBoxLayout(log_grp)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(600)
        self._log_view.setFont(QFont("Monospace", 9))
        log_lay.addWidget(self._log_view, 1)
        clr_btn = QPushButton("清空日志")
        clr_btn.clicked.connect(self._log_view.clear)
        log_lay.addWidget(clr_btn)
        rlay.addWidget(log_grp, 1)

        splitter.addWidget(right)
        splitter.setSizes([1028, 412])

    def _update_mode_badge(self) -> None:
        if self.engine.lua_runtime is not None and self.engine.uart_free_protocol:
            mode = "Lua 5.1 · 自由协议"
            bg = "#064e3b"
            fg = "#6ee7b7"
        elif self.engine.lua_runtime is not None:
            mode = "Lua 5.1 · 标准 EE 协议"
            bg = "#0f172a"
            fg = "#38bdf8"
        else:
            mode = "无 Lua VM · 标准 EE"
            bg = "#334155"
            fg = "#e2e8f0"
        errs = len(self.engine.lua_errors)
        if errs:
            mode += f" · {errs} 错误"
            bg = "#7f1d1d"
            fg = "#fecaca"
        self._mode_badge.setText(mode)
        self._mode_badge.setStyleSheet(
            f"padding: 3px 8px; border-radius: 4px; background: {bg}; color: {fg}; font-weight: bold;"
        )

    def _copy_pty_path(self) -> None:
        target = ""
        if self._pty_link:
            lp = Path(self._pty_link)
            if lp.is_symlink():
                target = str(lp)
        if not target:
            target = self._pty.slave_name or self._pty_label.text()
        QApplication.clipboard().setText(target)

    def _rebuild_and_reload(self) -> None:
        self._log_view.appendPlainText("[BUILD] 正在重新编译工程并烧录到虚拟屏...")
        res = VisualTFTCompiler(self.project).compile()
        for w in res.warnings:
            self._log_view.appendPlainText(f"[WARN] {w}")
        if not res.success:
            for e in res.errors:
                self._log_view.appendPlainText(f"[ERR ] {e}")
            QMessageBox.critical(self, "编译失败", "\n".join(res.errors))
            return
        self._compiled_private_dir = res.dciot_dir / "private"
        self.engine.set_lua_source(self._load_lua_bytes())
        self.canvas.clear_cache()
        self._ascii_buf = {"RX": "", "TX": ""}
        self.engine.reset()
        self._update_mode_badge()
        self._log_view.appendPlainText(
            f"[BUILD] 已重烧到虚拟屏: {res.page_count} 页 / {res.image_count} 图 / {res.control_count} 控件"
        )

    def _soft_reset(self) -> None:
        self._ascii_buf = {"RX": "", "TX": ""}
        self._log_view.appendPlainText("[SYS] 虚拟屏软复位")
        self.engine.reset()
        self._update_mode_badge()

    def _save_screenshot(self) -> None:
        default_name = f"vscreen_p{self.engine.current_page_id:02d}.png"
        fp, _ = QFileDialog.getSaveFileName(self, "保存虚拟屏截图", default_name, "PNG 图片 (*.png)")
        if fp:
            self.canvas.grab().save(fp, "PNG")
            self._log_view.appendPlainText(f"[SNAP] 已保存截图: {fp}")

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

    def _append_log(self, direction: str, data: bytes) -> None:
        if self.engine.uart_free_protocol:
            is_printable = all(b in (9, 10, 13) or 32 <= b <= 126 for b in data)
            if is_printable:
                buf = self._ascii_buf.get(direction, "") + data.decode("ascii", errors="replace")
                buf = buf.replace("\r\n", "\n").replace("\r", "\n")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    if line:
                        self._log_view.appendPlainText(f"[{direction}] {line}")
                self._ascii_buf[direction] = buf[-512:]
                return
        desc = describe_frame(data)
        self._log_view.appendPlainText(f"[{direction}] {desc}\n     HEX: {data.hex(' ').upper()}")

    def _append_lua_error(self, msg: str) -> None:
        self._log_view.appendPlainText(f"[LUA ERR] {msg}")
        self._update_mode_badge()

    def _refresh_ui(self) -> None:
        if self._page_combo.currentIndex() != self.engine.current_page_id:
            self._page_combo.blockSignals(True)
            self._page_combo.setCurrentIndex(self.engine.current_page_id)
            self._page_combo.blockSignals(False)
        self.canvas.update()

    def _on_tick(self) -> None:
        if self.engine.tick(20):
            self.canvas.update()

    def _inject_v6_line(self) -> None:
        raw = _encode_v6_line(self._v6_edit.text())
        self.engine.feed_rx(raw)

    def _inject_raw_ascii(self) -> None:
        text = self._v6_edit.text()
        if not text.endswith("\n"):
            text += "\n"
        self.engine.feed_rx(text.encode("gbk", errors="replace"))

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
        self.engine.close()
        self._pty.stop()
        self._uart.close()
        super().closeEvent(event)
