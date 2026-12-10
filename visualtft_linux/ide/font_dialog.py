"""Font configuration dialog (Font/fonts.xml & TrueType font selection)."""

from __future__ import annotations

from pathlib import Path
import shutil

from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from visualtft_linux.core.project import FontEntry, VisualTFTProject


class FontConfigDialog(QDialog):
    def __init__(self, project: VisualTFTProject, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("字库配置 (Font/fonts.xml)")
        self.resize(620, 460)
        self._build_ui()
        self._refresh_table()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)

        ttf_row = QHBoxLayout()
        ttf_row.addWidget(QLabel("TrueType 矢量字体 (.ttf):"))
        self._ttf_edit = QLineEdit(self.project.font_config.ttf)
        ttf_row.addWidget(self._ttf_edit, 1)
        browse_btn = QPushButton("选择 TTF...")
        browse_btn.clicked.connect(self._pick_ttf)
        ttf_row.addWidget(browse_btn)
        lay.addLayout(ttf_row)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(["ID", "类型", "名称", "ASCII宽", "字高(px)"])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self._table, 1)

        add_row = QHBoxLayout()
        add_row.addWidget(QLabel("新增字号(px):"))
        self._new_size = QSpinBox()
        self._new_size.setRange(8, 240)
        self._new_size.setValue(28)
        add_row.addWidget(self._new_size)
        add_btn = QPushButton("添加字库项")
        add_btn.clicked.connect(self._add_font)
        del_btn = QPushButton("删除选中")
        del_btn.clicked.connect(self._del_font)
        add_row.addWidget(add_btn)
        add_row.addWidget(del_btn)
        add_row.addStretch(1)
        lay.addLayout(add_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        ok_btn = QPushButton("确定并保存")
        ok_btn.clicked.connect(self._save_and_accept)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(ok_btn)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

    def _refresh_table(self) -> None:
        fonts = sorted(self.project.font_config.fonts, key=lambda x: x.font_id)
        self._table.setRowCount(len(fonts))
        for r, f in enumerate(fonts):
            self._table.setItem(r, 0, QTableWidgetItem(str(f.font_id)))
            self._table.setItem(r, 1, QTableWidgetItem("TTF(2)" if f.font_type == 2 else str(f.font_type)))
            self._table.setItem(r, 2, QTableWidgetItem(f.name))
            self._table.setItem(r, 3, QTableWidgetItem(str(f.width)))
            self._table.setItem(r, 4, QTableWidgetItem(str(f.height)))

    def _pick_ttf(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "选择 TrueType 字体", "/usr/share/fonts", "TrueType Fonts (*.ttf *.otf)"
        )
        if fp:
            src = Path(fp)
            dst_dir = self.project.project_dir / "Font"
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / src.name
            if src.resolve() != dst.resolve():
                shutil.copy2(src, dst)
            self._ttf_edit.setText(src.name)

    def _add_font(self) -> None:
        h = self._new_size.value()
        used = {f.font_id for f in self.project.font_config.fonts}
        fid = 0
        while fid in used:
            fid += 1
        self.project.font_config.fonts.append(FontEntry(fid, 2, f"ASC_CHS_{h}", max(4, h // 2), h))
        self._refresh_table()

    def _del_font(self) -> None:
        row = self._table.currentRow()
        if row < 0:
            return
        fid = int(self._table.item(row, 0).text())
        self.project.font_config.fonts = [f for f in self.project.font_config.fonts if f.font_id != fid]
        self._refresh_table()

    def _save_and_accept(self) -> None:
        self.project.font_config.ttf = self._ttf_edit.text().strip() or "wqyMicroHei.ttf"
        self.accept()
