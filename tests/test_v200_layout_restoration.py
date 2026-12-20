from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.design_system import apply_theme


class V200LayoutRestorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name).resolve()
        self._environment = patch.dict(
            os.environ,
            {
                "SPLIT_PROBE_DESIGNER_ISOLATION": "1",
                "SPLIT_PROBE_DESIGNER_DATA_ROOT": str(root),
            },
        )
        self._environment.start()
        self.window = MainWindow()
        self.window.resize(1280, 900)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self._environment.stop()
        self._tmp.cleanup()

    def _assert_visible_button_labels_fit(self) -> None:
        failures = []
        for button in self.window.findChildren(QPushButton):
            if not button.isVisible() or not button.text():
                continue
            required = button.fontMetrics().horizontalAdvance(button.text()) + 16
            if button.width() < required:
                failures.append((button.text(), button.width(), required))
        self.assertEqual(failures, [], f"clipped button labels: {failures}")

    def _assert_tab_labels_fit(self) -> None:
        tab_bar = self.window._tab_widget.tabBar()
        failures = []
        for index in range(tab_bar.count()):
            text = tab_bar.tabText(index)
            required = tab_bar.fontMetrics().horizontalAdvance(text) + 20
            if tab_bar.tabRect(index).width() < required:
                failures.append((text, tab_bar.tabRect(index).width(), required))
        self.assertEqual(failures, [], f"clipped tab labels: {failures}")

    def test_light_and_dark_preserve_v200_geometry_without_clipped_controls(self) -> None:
        expected_tabs = ["Run Setup", "Results / Viewer", "Assets / Settings"]
        for theme in ("light", "dark"):
            apply_theme(self.app, theme)
            self.app.processEvents()
            self.assertEqual(
                [self.window._tab_widget.tabText(i) for i in range(3)], expected_tabs
            )
            self._assert_tab_labels_fit()
            for tab in (
                self.window._run_setup_tab,
                self.window._results_tab,
                self.window._assets_tab,
            ):
                self.window._tab_widget.setCurrentWidget(tab)
                self.app.processEvents()
                self._assert_visible_button_labels_fit()

    def test_results_and_graphical_viewer_restore_vertical_visibility(self) -> None:
        results = self.window._results_tab
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertGreater(results._table.viewport().width(), 1000)
        self.assertGreater(results._table.viewport().height(), 140)
        self.assertGreater(results._base_viewer_widget.width(), 1000)
        self.assertGreaterEqual(results._base_viewer_widget.height(), 276)

    def test_run_setup_restores_v200_panel_hierarchy_and_proportions(self) -> None:
        run = self.window._run_setup_tab
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertFalse(hasattr(run, "design_configuration_card"))
        self.assertFalse(hasattr(run, "validation_card"))
        self.assertGreater(run.target_table.viewport().width(), 1000)
        self.assertGreater(run.validation_group.width(), run.run_config_panel.width())


if __name__ == "__main__":
    unittest.main()
