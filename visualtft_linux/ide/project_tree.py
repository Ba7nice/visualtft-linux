"""Project Explorer tree widget (Pages, Images, Fonts, Lua, Settings)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from visualtft_linux.core.project import VisualTFTProject


class ProjectTreeWidget(QWidget):
    page_activated = pyqtSignal(int)  # page index
    open_fonts_requested = pyqtSignal()
    open_lua_requested = pyqtSignal()
    open_settings_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        lay.addWidget(self.tree)

    def load_project(self, project: VisualTFTProject) -> None:
        self.tree.clear()
        root = QTreeWidgetItem([f"{project.name} ({project.device.type_name})"])
        self.tree.addTopLevelItem(root)

        pages_node = QTreeWidgetItem([f"画面页面 ({len(project.pages)})"])
        root.addChild(pages_node)
        startup = project.startup_page_name
        for idx, page in enumerate(project.pages):
            mark = " ★" if page.name == startup else ""
            item = QTreeWidgetItem([f"[{idx:02d}] {page.name}{mark}"])
            item.setData(0, Qt.ItemDataRole.UserRole, ("page", idx))
            pages_node.addChild(item)

        imgs_dir = project.project_dir / "Images"
        img_files = sorted(imgs_dir.iterdir()) if imgs_dir.is_dir() else []
        imgs_node = QTreeWidgetItem([f"图片资源 ({len(img_files)})"])
        root.addChild(imgs_node)
        for f in img_files:
            if f.is_file():
                im_item = QTreeWidgetItem([f.name])
                im_item.setData(0, Qt.ItemDataRole.UserRole, ("image", str(f)))
                imgs_node.addChild(im_item)

        font_item = QTreeWidgetItem([f"字库配置 ({len(project.font_config.fonts)} 项)"])
        font_item.setData(0, Qt.ItemDataRole.UserRole, ("fonts", None))
        root.addChild(font_item)

        lua_item = QTreeWidgetItem(["Lua 脚本 (main.lua)"])
        lua_item.setData(0, Qt.ItemDataRole.UserRole, ("lua", None))
        root.addChild(lua_item)

        cfg_item = QTreeWidgetItem(["工程与设备设置"])
        cfg_item.setData(0, Qt.ItemDataRole.UserRole, ("settings", None))
        root.addChild(cfg_item)

        root.setExpanded(True)
        pages_node.setExpanded(True)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, payload = data
        if kind == "page":
            self.page_activated.emit(int(payload))

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, payload = data
        if kind == "page":
            self.page_activated.emit(int(payload))
        elif kind == "fonts":
            self.open_fonts_requested.emit()
        elif kind == "lua":
            self.open_lua_requested.emit()
        elif kind == "settings":
            self.open_settings_requested.emit()
