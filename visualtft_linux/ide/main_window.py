"""Main IDE window for VisualTFT Linux."""

from __future__ import annotations

import copy
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QFont, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QStatusBar,
    QToolBar,
)

from visualtft_linux import ASSETS_DIR, __version__
from visualtft_linux.core.compiler import VisualTFTCompiler
from visualtft_linux.core.project import DrawPage, VisualTFTProject, WidgetItem
from visualtft_linux.downloader.dialog import DownloadDialog
from visualtft_linux.ide.canvas import PageCanvasView
from visualtft_linux.ide.font_dialog import FontConfigDialog
from visualtft_linux.ide.lua_editor import LuaEditorDialog
from visualtft_linux.ide.project_settings import ProjectSettingsDialog
from visualtft_linux.ide.project_tree import ProjectTreeWidget
from visualtft_linux.ide.property_editor import PropertyEditorWidget
from visualtft_linux.simulator.window import SimulatorWindow


class MainWindow(QMainWindow):
    def __init__(self, initial_project: Path | None = None) -> None:
        super().__init__()
        self.project: VisualTFTProject | None = None
        self.current_page_index: int = 0
        self._dirty: bool = False
        self._sim_window: SimulatorWindow | None = None

        self.setWindowTitle(f"VisualTFT Linux IDE v{__version__}")
        icon_path = ASSETS_DIR / "icons" / "visualtft-linux.svg"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1520, 920)

        self._build_docks_and_canvas()
        self._build_menus_and_toolbars()
        self.setStatusBar(QStatusBar(self))
        self._update_title()

        if initial_project and initial_project.exists():
            self.open_project(initial_project)

    def _build_docks_and_canvas(self) -> None:
        self.canvas = PageCanvasView(self)
        self.canvas.widget_selected.connect(self._on_widget_selected)
        self.canvas.project_modified.connect(self._mark_dirty)
        self.setCentralWidget(self.canvas)

        # Left Dock: Project Explorer
        self.tree_dock = QDockWidget("工程管理器", self)
        self.project_tree = ProjectTreeWidget(self)
        self.project_tree.page_activated.connect(self.switch_to_page)
        self.project_tree.open_fonts_requested.connect(self.open_font_dialog)
        self.project_tree.open_lua_requested.connect(self.open_lua_editor)
        self.project_tree.open_settings_requested.connect(self.open_project_settings)
        self.tree_dock.setWidget(self.project_tree)
        self.tree_dock.setMinimumWidth(240)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.tree_dock)

        # Right Dock: Property Inspector
        self.prop_dock = QDockWidget("属性检查器", self)
        self.prop_editor = PropertyEditorWidget(self)
        self.prop_editor.property_changed.connect(self._on_property_edited)
        self.prop_dock.setWidget(self.prop_editor)
        self.prop_dock.setMinimumWidth(310)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.prop_dock)

        # Bottom Dock: Build / Console Output
        self.console_dock = QDockWidget("编译与输出日志", self)
        self.console = QPlainTextEdit(self)
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Monospace", 9))
        self.console_dock.setWidget(self.console)
        self.console_dock.setMaximumHeight(190)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.console_dock)

    def _build_menus_and_toolbars(self) -> None:
        mb = self.menuBar()

        # File menu
        m_file = mb.addMenu("文件(&F)")
        act_new = QAction("新建工程...", self)
        act_new.setShortcut(QKeySequence.StandardKey.New)
        act_new.triggered.connect(self.new_project_dialog)
        m_file.addAction(act_new)

        act_open = QAction("打开工程 (.tftprj)...", self)
        act_open.setShortcut(QKeySequence.StandardKey.Open)
        act_open.triggered.connect(self.open_project_dialog)
        m_file.addAction(act_open)

        act_save = QAction("保存工程", self)
        act_save.setShortcut(QKeySequence.StandardKey.Save)
        act_save.triggered.connect(self.save_project)
        m_file.addAction(act_save)

        m_file.addSeparator()
        act_quit = QAction("退出", self)
        act_quit.setShortcut(QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

        # Page menu
        m_page = mb.addMenu("画面(&P)")
        act_add_page = QAction("新建画面...", self)
        act_add_page.triggered.connect(self.add_page)
        m_page.addAction(act_add_page)

        act_del_page = QAction("删除当前画面", self)
        act_del_page.triggered.connect(self.delete_current_page)
        m_page.addAction(act_del_page)

        act_set_startup = QAction("将当前画面设为开机画面", self)
        act_set_startup.triggered.connect(self.set_current_as_startup)
        m_page.addAction(act_set_startup)

        # Widget menu
        m_widget = mb.addMenu("控件(&W)")
        widget_specs = [
            ("button", "添加按钮 (Button)"),
            ("text_display", "添加文本显示/输入 (Text_Display)"),
            ("text", "添加静态文本 (Text)"),
            ("image", "添加静态图片 (Image)"),
            ("animation", "添加多帧图标/动画 (Icon/GIF)"),
            ("rtc", "添加 RTC 时钟 (RTC)"),
            ("menu", "添加弹出菜单 (Menu)"),
        ]
        widget_actions: list[QAction] = []
        for wtype, label in widget_specs:
            act = QAction(label, self)
            act.triggered.connect(lambda _c=False, wt=wtype: self.add_widget(wt))
            m_widget.addAction(act)
            widget_actions.append(act)

        m_widget.addSeparator()
        act_dup = QAction("复制选中控件", self)
        act_dup.setShortcut("Ctrl+D")
        act_dup.triggered.connect(self.duplicate_selected_widget)
        m_widget.addAction(act_dup)

        # Project / Build / Debug menu
        m_proj = mb.addMenu("工程与编译(&B)")
        act_fonts = QAction("字库配置 (Font/fonts.xml)...", self)
        act_fonts.triggered.connect(self.open_font_dialog)
        m_proj.addAction(act_fonts)

        act_lua = QAction("Lua 脚本编辑器 (main.lua)...", self)
        act_lua.triggered.connect(self.open_lua_editor)
        m_proj.addAction(act_lua)

        act_cfg = QAction("工程与设备设置...", self)
        act_cfg.triggered.connect(self.open_project_settings)
        m_proj.addAction(act_cfg)

        m_proj.addSeparator()
        act_compile = QAction("编译工程 (生成 dciot_build)", self)
        act_compile.setShortcut("F7")
        act_compile.triggered.connect(self.compile_project)
        m_proj.addAction(act_compile)

        act_sim = QAction("虚拟串口屏联调模拟", self)
        act_sim.setShortcut("F5")
        act_sim.triggered.connect(self.launch_simulator)
        m_proj.addAction(act_sim)

        act_vscreen = QAction("编译并烧录到虚拟屏", self)
        act_vscreen.setShortcut("F6")
        act_vscreen.triggered.connect(self.compile_and_launch_vscreen)
        m_proj.addAction(act_vscreen)

        act_dl = QAction("下载 / 烧录到串口屏...", self)
        act_dl.setShortcut("F8")
        act_dl.triggered.connect(self.open_downloader)
        m_proj.addAction(act_dl)

        # View menu
        m_view = mb.addMenu("视图(&V)")
        self._act_overlay = QAction("显示控件辅助框", self)
        self._act_overlay.setCheckable(True)
        self._act_overlay.setChecked(True)
        self._act_overlay.toggled.connect(self.canvas.set_show_overlays)
        m_view.addAction(self._act_overlay)
        m_view.addSeparator()
        for pct in (50, 75, 100, 125, 150):
            zact = QAction(f"缩放 {pct}%", self)
            zact.triggered.connect(lambda _c=False, f=pct / 100.0: self.canvas.set_zoom(f))
            m_view.addAction(zact)
        act_fit = QAction("适应窗口大小", self)
        act_fit.setShortcut("Ctrl+0")
        act_fit.triggered.connect(self.canvas.fit_page)
        m_view.addAction(act_fit)

        # Main Toolbar
        tb = QToolBar("主工具栏", self)
        tb.setMovable(False)
        self.addToolBar(tb)
        for act in (act_open, act_save, act_compile, act_vscreen, act_sim, act_dl):
            tb.addAction(act)
        tb.addSeparator()
        tb.addAction(self._act_overlay)
        tb.addAction(act_fit)

        # Widget Palette Toolbar
        wtb = QToolBar("控件工具栏", self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, wtb)
        short_names = ["+按钮", "+文本显示", "+静态文本", "+图片", "+图标/GIF", "+RTC", "+菜单"]
        for act, sname in zip(widget_actions, short_names):
            tact = QAction(sname, self)
            tact.setToolTip(act.text())
            tact.triggered.connect(act.trigger)
            wtb.addAction(tact)

    # ------------------------------------------------------------------
    # Project lifecycle
    # ------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        self.console.appendPlainText(msg)

    def _mark_dirty(self) -> None:
        self._dirty = True
        self._update_title()

    def _update_title(self) -> None:
        if not self.project:
            self.setWindowTitle(f"VisualTFT Linux IDE v{__version__}")
            return
        star = "*" if self._dirty else ""
        self.setWindowTitle(
            f"{star}{self.project.name} ({self.project.device.type_name}) - VisualTFT Linux IDE"
        )

    def new_project_dialog(self) -> None:
        target = QFileDialog.getExistingDirectory(self, "选择新建工程所在目录")
        if not target:
            return
        name, ok = QInputDialog.getText(self, "新建工程", "工程名称:", text="MyScreen")
        if not ok or not name.strip():
            return
        prj_dir = Path(target) / name.strip()
        prj = VisualTFTProject.create_new(prj_dir, name.strip())
        self.open_project(prj.project_file)
        self._log(f"已创建新工程: {prj.project_file}")

    def open_project_dialog(self) -> None:
        start = str(self.project.project_dir.parent) if self.project else str(Path.home())
        fp, _ = QFileDialog.getOpenFileName(self, "打开 VisualTFT 工程", start, "VisualTFT Project (*.tftprj)")
        if fp:
            self.open_project(Path(fp))

    def open_project(self, tftprj_path: Path) -> None:
        try:
            prj = VisualTFTProject.load(tftprj_path)
        except Exception as e:
            QMessageBox.critical(self, "打开工程失败", str(e))
            return
        self.project = prj
        self._dirty = False
        self.canvas.clear_cache()
        self.project_tree.load_project(prj)
        self.switch_to_page(prj.startup_page_index)
        self._update_title()
        self._log(
            f"已加载工程: {prj.project_file} | 型号: {prj.device.type_name} "
            f"({prj.device.width}x{prj.device.height}) | 共 {len(prj.pages)} 页"
        )
        self.statusBar().showMessage(f"已打开 {prj.project_file}", 5000)

    def save_project(self) -> bool:
        if not self.project:
            return False
        try:
            self.project.save()
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))
            return False
        self._dirty = False
        self._update_title()
        self._log(f"工程已保存: {self.project.project_file}")
        self.statusBar().showMessage("工程已保存", 3000)
        return True

    # ------------------------------------------------------------------
    # Page & Widget editing
    # ------------------------------------------------------------------
    def switch_to_page(self, index: int) -> None:
        if not self.project or not (0 <= index < len(self.project.pages)):
            return
        self.current_page_index = index
        page = self.project.pages[index]
        self.canvas.load_page(self.project, page)
        self.prop_editor.inspect_page(self.project, page)
        self.statusBar().showMessage(
            f"画面 [{index:02d}] {page.name} ({page.width}x{page.height}, {len(page.items)} 个控件)"
        )

    def add_page(self) -> None:
        if not self.project:
            return
        idx = len(self.project.pages)
        name, ok = QInputDialog.getText(self, "新建画面", "画面名称:", text=f"P{idx:02d}-新画面")
        if not ok or not name.strip():
            return
        clean = name.strip()
        dev = self.project.device
        page = DrawPage(
            relative_path=f"{clean}.tft",
            attrs={
                "name": clean,
                "bk_transparent": "0",
                "bk_color": "15;23;42",
                "bk_image": "",
                "size_option": "0",
                "width": str(dev.width),
                "height": str(dev.height),
            },
            items=[],
        )
        self.project.pages.append(page)
        self.project_tree.load_project(self.project)
        self.switch_to_page(len(self.project.pages) - 1)
        self._mark_dirty()

    def delete_current_page(self) -> None:
        if not self.project or len(self.project.pages) <= 1:
            return
        page = self.project.pages[self.current_page_index]
        ans = QMessageBox.question(self, "确认删除", f"确定删除画面 '{page.name}'？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        del self.project.pages[self.current_page_index]
        self.project_tree.load_project(self.project)
        self.switch_to_page(max(0, self.current_page_index - 1))
        self._mark_dirty()

    def set_current_as_startup(self) -> None:
        if not self.project or not self.project.pages:
            return
        page = self.project.pages[self.current_page_index]
        self.project.attrs["StartupPage"] = page.name
        self.project_tree.load_project(self.project)
        self._mark_dirty()
        self._log(f"开机画面已设置为: {page.name}")

    def add_widget(self, widget_type: str) -> None:
        if not self.project or not self.project.pages:
            return
        page = self.project.pages[self.current_page_index]
        cid = page.next_control_id()
        it = WidgetItem.create_default(widget_type, cid, x=80, y=80)
        page.items.append(it)
        self.canvas.rebuild_scene(keep_selected_id=id(it))
        self.prop_editor.inspect_widget(self.project, it)
        self._mark_dirty()

    def duplicate_selected_widget(self) -> None:
        if not self.project or not self.project.pages:
            return
        sel = self.canvas.selected_widget()
        if sel is None:
            return
        page = self.project.pages[self.current_page_index]
        new_attrs = copy.deepcopy(sel.attrs)
        new_id = page.next_control_id()
        new_attrs["id"] = str(new_id)
        new_attrs["name"] = f"{sel.name}_copy"
        new_attrs["xOffset"] = str(sel.x + 20)
        new_attrs["yOffset"] = str(sel.y + 20)
        new_it = WidgetItem(new_attrs)
        page.items.append(new_it)
        self.canvas.rebuild_scene(keep_selected_id=id(new_it))
        self.prop_editor.inspect_widget(self.project, new_it)
        self._mark_dirty()

    def _on_widget_selected(self, widget: WidgetItem | None) -> None:
        if not self.project:
            return
        if widget is None:
            self.prop_editor.inspect_page(self.project, self.project.pages[self.current_page_index])
        else:
            self.prop_editor.inspect_widget(self.project, widget)

    def _on_property_edited(self) -> None:
        if not self.project:
            return
        sel = self.canvas.selected_widget()
        self.canvas.clear_cache()
        self.canvas.rebuild_scene(keep_selected_id=id(sel) if sel else None)
        self.project_tree.load_project(self.project)
        self._mark_dirty()

    # ------------------------------------------------------------------
    # Tool dialogs, Compile, Simulate, Download
    # ------------------------------------------------------------------
    def open_font_dialog(self) -> None:
        if not self.project:
            return
        if FontConfigDialog(self.project, self).exec():
            self.project_tree.load_project(self.project)
            self.canvas.rebuild_scene()
            self._mark_dirty()

    def open_lua_editor(self) -> None:
        if not self.project:
            return
        if LuaEditorDialog(self.project, self).exec():
            self._mark_dirty()

    def open_project_settings(self) -> None:
        if not self.project:
            return
        if ProjectSettingsDialog(self.project, self).exec():
            self.project_tree.load_project(self.project)
            self.canvas.rebuild_scene()
            self._mark_dirty()

    def compile_project(self) -> None:
        if not self.project:
            return
        if self._dirty:
            self.save_project()
        self._log("=" * 60)
        res = VisualTFTCompiler(self.project).compile()
        for line in res.logs:
            self._log(line)
        for w in res.warnings:
            self._log(f"[WARN] {w}")
        for e in res.errors:
            self._log(f"[ERR ] {e}")
        if res.success:
            self.statusBar().showMessage(
                f"编译成功: {res.page_count} 页 / {res.image_count} 图 / {res.control_count} 控件", 6000
            )
        else:
            QMessageBox.critical(self, "编译失败", "\n".join(res.errors))

    def launch_simulator(self, compiled_private_dir: Path | None = None) -> None:
        if not self.project:
            return
        if self._sim_window is not None:
            self._sim_window.close()
        self._sim_window = SimulatorWindow(
            self.project,
            self,
            compiled_private_dir=compiled_private_dir,
        )
        self._sim_window.show()
        self._log("已启动虚拟串口屏模拟器 (Linux PTY: /tmp/visualtft_vcom0)")

    def compile_and_launch_vscreen(self) -> None:
        if not self.project:
            return
        if self._dirty:
            self.save_project()
        self._log("=" * 60)
        self._log("正在编译并烧录到虚拟屏...")
        res = VisualTFTCompiler(self.project).compile()
        for line in res.logs:
            self._log(line)
        for w in res.warnings:
            self._log(f"[WARN] {w}")
        for e in res.errors:
            self._log(f"[ERR ] {e}")
        if not res.success:
            QMessageBox.critical(self, "编译失败", "\n".join(res.errors))
            return
        private_dir = res.dciot_dir / "private"
        self.statusBar().showMessage(
            f"已烧录到虚拟屏: {res.page_count} 页 / {res.image_count} 图 / {res.control_count} 控件", 6000
        )
        self.launch_simulator(compiled_private_dir=private_dir)

    def open_downloader(self) -> None:
        if not self.project:
            return
        if self._dirty:
            self.save_project()
        DownloadDialog(self.project, self).exec()
