"""Dynamic Property Inspector for DrawPage and WidgetItem attributes."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from visualtft_linux.core.hmi_protocol import parse_rgb_str
from visualtft_linux.core.project import DrawPage, VisualTFTProject, WidgetItem

COLOR_KEYS = {"fore_color", "bkg_color", "bk_color", "font_color_up", "font_color_down", "clr_low"}
IMAGE_KEYS = {"bk_image", "url", "url_up", "url_down", "frame_list", "bkg_image_path"}
INT_KEYS = {"id", "xOffset", "yOffset", "width", "height", "text_len_max", "interval", "timer", "popup_menu_id", "input_text_id", "longpress_delay"}

ENUM_CHOICES: dict[str, list[tuple[str, str]]] = {
    "bk_transparent": [("0", "0 - 不透明 (独立画面)"), ("1", "1 - 透明叠加 (弹窗画面)")],
    "text_align": [("0", "0 - 左对齐"), ("1", "1 - 水平居中"), ("2", "2 - 右对齐")],
    "text_align_v": [("0", "0 - 顶部"), ("1", "1 - 垂直居中"), ("2", "2 - 底部")],
    "button_type": [("0", "0 - 普通按键/切换画面"), ("1", "1 - 自定义指令按键"), ("4", "4 - 弹出菜单按键")],
    "notify_disable": [("0", "0 - 按下/松开通知 MCU"), ("1", "1 - 禁止通知 MCU")],
    "input_mode": [("0", "0 - 仅显示 (不可输入)"), ("1", "1 - 允许弹窗键盘输入")],
    "show_bkg_style": [("0", "0 - 透明背景"), ("1", "1 - 纯色背景"), ("2", "2 - 图片背景")],
    "show_bk": [("0", "0 - 透明背景"), ("1", "1 - 显示背景色")],
    "need_login": [("0", "0 - 无需密码"), ("1", "1 - 需要密码验证")],
    "icon": [("0", "0 - GIF 动画"), ("1", "1 - ICON 多帧图标")],
    "auto_play": [("0", "0 - 手动切帧"), ("1", "1 - 自动播放")],
    "visible": [("1", "1 - 可见"), ("0", "0 - 隐藏")],
    "value_limit": [("0", "0 - 不限制范围"), ("1", "1 - 启用最小/最大值限制")],
}

KEY_LABELS: dict[str, str] = {
    "name": "名称 (name)",
    "id": "控件 ID (id)",
    "type": "控件类型 (type)",
    "xOffset": "X 坐标",
    "yOffset": "Y 坐标",
    "width": "宽度 (W)",
    "height": "高度 (H)",
    "bk_transparent": "背景透明 (弹窗)",
    "bk_color": "背景颜色",
    "bk_image": "背景图片",
    "text": "文本内容",
    "font": "字库编号",
    "fore_color": "前景色",
    "bkg_color": "背景色",
    "show_bkg_style": "背景模式",
    "show_bk": "显示背景",
    "text_align": "水平对齐",
    "text_align_v": "垂直对齐",
    "input_mode": "键盘输入模式",
    "text_len_max": "最大字符长度",
    "value_limit": "数值范围限制",
    "min_value": "最小值",
    "max_value": "最大值",
    "button_type": "按键类型",
    "switch": "切换目标画面",
    "notify_disable": "禁用串口通知",
    "need_login": "密码保护",
    "login_password": "验证密码",
    "popup_menu_id": "关联菜单 ID",
    "input_text_id": "回填文本 ID",
    "custom_data_down": "按下自定义指令",
    "url": "图片路径",
    "url_up": "抬起图片",
    "url_down": "按下图片",
    "frame_list": "ICON/GIF 资源",
    "icon": "图标/动画模式",
    "auto_play": "自动播放",
    "interval": "帧间隔 (ms)",
    "visible": "初始可见",
    "format_string": "时间格式",
    "options": "菜单选项 (分号分隔)",
}

PRIMARY_KEYS_BY_TYPE: dict[str, list[str]] = {
    "page": ["name", "width", "height", "bk_transparent", "bk_color", "bk_image"],
    "button": [
        "name", "id", "xOffset", "yOffset", "width", "height",
        "button_type", "switch", "notify_disable", "popup_menu_id", "input_text_id",
        "need_login", "login_password", "custom_data_down", "url_up", "url_down",
    ],
    "text_display": [
        "name", "id", "xOffset", "yOffset", "width", "height",
        "text", "font", "fore_color", "show_bkg_style", "bkg_color",
        "text_align", "text_align_v", "input_mode", "text_len_max", "value_limit", "min_value", "max_value",
    ],
    "text": [
        "name", "id", "xOffset", "yOffset", "width", "height",
        "text", "font", "fore_color", "show_bk", "bk_color", "text_align", "text_align_v",
    ],
    "image": ["name", "id", "xOffset", "yOffset", "width", "height", "url"],
    "animation": [
        "name", "id", "xOffset", "yOffset", "width", "height",
        "frame_list", "icon", "auto_play", "interval", "visible",
    ],
    "rtc": ["name", "id", "xOffset", "yOffset", "width", "height", "format_string", "font", "fore_color", "input", "timer"],
    "menu": ["name", "id", "xOffset", "yOffset", "width", "height", "options", "font", "fore_color", "bk_color", "count"],
}


class PropertyEditorWidget(QWidget):
    property_changed = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project: VisualTFTProject | None = None
        self._target_attrs: dict[str, str] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        self._title = QLabel("未选中对象")
        self._title.setStyleSheet("font-weight: bold; padding: 4px;")
        outer.addWidget(self._title)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        outer.addWidget(self._scroll, 1)

        self._container = QWidget()
        self._form = QFormLayout(self._container)
        self._scroll.setWidget(self._container)

    def inspect_page(self, project: VisualTFTProject, page: DrawPage) -> None:
        self._project = project
        self._target_attrs = page.attrs
        self._title.setText(f"画面属性: {page.name}")
        self._populate(page.attrs, PRIMARY_KEYS_BY_TYPE["page"])

    def inspect_widget(self, project: VisualTFTProject, widget: WidgetItem) -> None:
        self._project = project
        self._target_attrs = widget.attrs
        self._title.setText(f"控件属性: {widget.name} ({widget.widget_type} #{widget.control_id})")
        order = PRIMARY_KEYS_BY_TYPE.get(widget.widget_type, ["name", "id", "xOffset", "yOffset", "width", "height"])
        self._populate(widget.attrs, order)

    def _populate(self, attrs: dict[str, str], primary_keys: list[str]) -> None:
        # Rebuild clean container
        self._container = QWidget()
        self._form = QFormLayout(self._container)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        ordered = [k for k in primary_keys if k in attrs]
        for k in sorted(attrs.keys()):
            if k not in ordered and k != "type":
                ordered.append(k)

        for key in ordered:
            val = attrs.get(key, "")
            label = KEY_LABELS.get(key, key)
            editor = self._make_editor(key, val)
            self._form.addRow(label + ":", editor)

        self._scroll.setWidget(self._container)

    def _set_attr(self, key: str, value: str) -> None:
        if self._target_attrs is None:
            return
        if self._target_attrs.get(key) != value:
            self._target_attrs[key] = value
            self.property_changed.emit()

    def _make_editor(self, key: str, val: str) -> QWidget:
        if key in ENUM_CHOICES:
            cb = QComboBox()
            for code, text in ENUM_CHOICES[key]:
                cb.addItem(text, code)
            idx = cb.findData(val)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            cb.currentIndexChanged.connect(lambda _i, k=key, c=cb: self._set_attr(k, str(c.currentData())))
            return cb

        if key == "switch" and self._project is not None:
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItem("")
            for p in self._project.pages:
                cb.addItem(p.name)
            cb.setCurrentText(val)
            cb.currentTextChanged.connect(lambda txt, k=key: self._set_attr(k, txt))
            return cb

        if key == "font" and self._project is not None:
            cb = QComboBox()
            for f in self._project.font_config.fonts:
                cb.addItem(f"{f.font_id} - {f.name} ({f.height}px)", str(f.font_id))
            idx = cb.findData(val)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            cb.currentIndexChanged.connect(lambda _i, k=key, c=cb: self._set_attr(k, str(c.currentData())))
            return cb

        if key in COLOR_KEYS:
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(val)
            btn = QPushButton()
            btn.setFixedWidth(36)
            r, g, b = parse_rgb_str(val, (255, 255, 255))
            btn.setStyleSheet(f"background-color: rgb({r},{g},{b}); border: 1px solid #64748b;")

            def pick_color(k=key, e=edit, bbtn=btn):
                cr, cg, cb = parse_rgb_str(e.text(), (255, 255, 255))
                col = QColorDialog.getColor(QColor(cr, cg, cb), self, "选择颜色")
                if col.isValid():
                    s = f"{col.red()};{col.green()};{col.blue()}"
                    e.setText(s)
                    bbtn.setStyleSheet(f"background-color: rgb({col.red()},{col.green()},{col.blue()}); border: 1px solid #64748b;")
                    self._set_attr(k, s)

            btn.clicked.connect(pick_color)
            edit.editingFinished.connect(lambda k=key, e=edit: self._set_attr(k, e.text()))
            hl.addWidget(edit, 1)
            hl.addWidget(btn)
            return row

        if key in IMAGE_KEYS:
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(val)
            btn = QPushButton("...")
            btn.setFixedWidth(30)

            def pick_img(k=key, e=edit):
                if not self._project:
                    return
                start_dir = str(self._project.project_dir / "Images")
                fp, _ = QFileDialog.getOpenFileName(
                    self,
                    "选择图片/图标/GIF",
                    start_dir,
                    "Images (*.png *.jpg *.jpeg *.bmp *.gif *.icon);;All Files (*)",
                )
                if fp:
                    rel = self._project.import_image(fp)
                    e.setText(rel)
                    self._set_attr(k, rel)

            btn.clicked.connect(pick_img)
            edit.editingFinished.connect(lambda k=key, e=edit: self._set_attr(k, e.text()))
            hl.addWidget(edit, 1)
            hl.addWidget(btn)
            return row

        if key in INT_KEYS:
            sb = QSpinBox()
            sb.setRange(-4096, 65535)
            try:
                sb.setValue(int(float(val)))
            except ValueError:
                sb.setValue(0)
            sb.valueChanged.connect(lambda v, k=key: self._set_attr(k, str(v)))
            return sb

        edit = QLineEdit(val)
        edit.editingFinished.connect(lambda k=key, e=edit: self._set_attr(k, e.text()))
        return edit
