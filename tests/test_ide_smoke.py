"""Offscreen PyQt6 smoke tests for MainWindow IDE, Canvas, Dialogs, and Simulator."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from tests._fixtures import build_minimal_project
from visualtft_linux.downloader.dialog import DownloadDialog
from visualtft_linux.ide.font_dialog import FontConfigDialog
from visualtft_linux.ide.lua_editor import LuaEditorDialog
from visualtft_linux.ide.main_window import MainWindow
from visualtft_linux.ide.project_settings import ProjectSettingsDialog
from visualtft_linux.simulator.window import SimulatorWindow


def _golden_project() -> Path | None:
    raw = os.environ.get("VISUALTFT_GOLDEN_PROJECT", "").strip()
    return Path(raw) if raw else None


GOLDEN_PROJECT = _golden_project()


class TestIdeSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _run_ide_smoke(self, project_path: Path, expected_pages: int | None = None) -> None:
        win = MainWindow(initial_project=project_path)
        try:
            self.assertIsNotNone(win.project)
            assert win.project is not None
            if expected_pages is not None:
                self.assertEqual(len(win.project.pages), expected_pages)
            self.assertGreater(len(win.project.pages), 0)

            target_page = 1 if len(win.project.pages) > 1 else 0
            win.switch_to_page(target_page)
            orig_count = len(win.project.pages[target_page].items)
            win.add_widget("button")
            self.assertEqual(len(win.project.pages[target_page].items), orig_count + 1)
            win.duplicate_selected_widget()
            self.assertEqual(len(win.project.pages[target_page].items), orig_count + 2)

            # Render canvas to pixmap to verify QGraphicsView painting
            pix = win.canvas.grab()
            self.assertFalse(pix.isNull())
            self.assertGreater(pix.width(), 0)
            self.assertGreater(pix.height(), 0)

            # Instantiate all tool dialogs without errors
            for dlg_cls in (FontConfigDialog, LuaEditorDialog, ProjectSettingsDialog, DownloadDialog):
                dlg = dlg_cls(win.project, win)
                dlg.close()

            # Instantiate and render virtual serial screen simulator
            sim = SimulatorWindow(win.project)
            try:
                sim_pix = sim.canvas.grab()
                self.assertFalse(sim_pix.isNull())
                self.assertGreater(sim_pix.width(), 0)
                self.assertGreater(sim_pix.height(), 0)
            finally:
                sim.close()
        finally:
            win.close()

    def test_ide_and_simulator_self_contained(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prj, _ = build_minimal_project(Path(td) / "project")
            self._run_ide_smoke(prj.project_file, expected_pages=2)

    @unittest.skipUnless(
        GOLDEN_PROJECT is not None and GOLDEN_PROJECT.exists(),
        "Set VISUALTFT_GOLDEN_PROJECT to run golden IDE smoke test",
    )
    def test_ide_and_simulator_golden_project(self) -> None:
        assert GOLDEN_PROJECT is not None
        self._run_ide_smoke(GOLDEN_PROJECT)


if __name__ == "__main__":
    unittest.main()
