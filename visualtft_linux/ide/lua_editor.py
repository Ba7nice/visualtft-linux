"""Lua script editor with syntax highlighting for VisualTFT main.lua."""

from __future__ import annotations

import re

from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout

from visualtft_linux.core.project import VisualTFTProject


class _LuaHighlighter(QSyntaxHighlighter):
    def __init__(self, doc) -> None:
        super().__init__(doc)
        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(QColor("#60a5fa"))
        kw_fmt.setFontWeight(QFont.Weight.Bold)

        api_fmt = QTextCharFormat()
        api_fmt.setForeground(QColor("#34d399"))

        str_fmt = QTextCharFormat()
        str_fmt.setForeground(QColor("#fbbf24"))

        cmt_fmt = QTextCharFormat()
        cmt_fmt.setForeground(QColor("#94a3b8"))

        keywords = [
            "function", "end", "if", "then", "else", "elseif", "for", "while",
            "do", "repeat", "until", "local", "return", "and", "or", "not", "true", "false", "nil",
        ]
        apis = [
            "on_init", "on_systick", "on_timer", "on_control_notify", "on_screen_change",
            "set_text", "get_text", "set_value", "get_value", "set_visiable", "set_enable",
            "set_text_roll", "change_screen", "get_current_screen", "start_timer", "stop_timer",
            "uart_send_data", "set_backlight",
        ]
        self._rules = [
            (re.compile(r"\b(" + "|".join(keywords) + r")\b"), kw_fmt),
            (re.compile(r"\b(" + "|".join(apis) + r")\b"), api_fmt),
            (re.compile(r'"[^"]*"|\'[^\']*\''), str_fmt),
            (re.compile(r"--[^\n]*"), cmt_fmt),
        ]

    def highlightBlock(self, text: str) -> None:
        for pat, fmt in self._rules:
            for m in pat.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


class LuaEditorDialog(QDialog):
    def __init__(self, project: VisualTFTProject, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(f"Lua 脚本编辑器 - {project.name}/main.lua")
        self.resize(760, 520)

        lay = QVBoxLayout(self)
        self._edit = QPlainTextEdit()
        self._edit.setFont(QFont("Monospace", 11))
        self._edit.setPlainText(project.lua_script or "function on_init()\nend\n")
        self._hl = _LuaHighlighter(self._edit.document())
        lay.addWidget(self._edit, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        ok_btn = QPushButton("保存脚本")
        ok_btn.clicked.connect(self._save)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(ok_btn)
        row.addWidget(cancel_btn)
        lay.addLayout(row)

    def _save(self) -> None:
        self.project.lua_script = self._edit.toPlainText()
        self.accept()
