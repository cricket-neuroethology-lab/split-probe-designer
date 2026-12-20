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


class LayoutSizingR2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._environment = patch.dict(
            os.environ,
            {
                "SPLIT_PROBE_DESIGNER_ISOLATION": "1",
                "SPLIT_PROBE_DESIGNER_DATA_ROOT": str(Path(self._tmp.name).resolve()),
            },
        )
        self._environment.start()
        apply_theme(self.app, "light")
        self.window = MainWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self._environment.stop()
        self._tmp.cleanup()

    def _visible_button_failures(self) -> list[tuple[str, int, int]]:
        failures = []
        for button in self.window.findChildren(QPushButton):
            if not button.isVisible() or not button.text():
                continue
            required = button.fontMetrics().horizontalAdvance(button.text()) + 16
            if button.width() < required:
                failures.append((button.text(), button.width(), required))
        return failures

    def test_run_setup_preserves_summary_log_and_preview_at_all_review_sizes(self) -> None:
        run = self.window._run_setup_tab
        self.window._tab_widget.setCurrentWidget(run)
        lower_heights = []
        upper_heights = []
        for width, height in ((1024, 768), (1280, 900), (1440, 1000)):
            self.window.resize(width, height)
            self.app.processEvents()
            upper, lower = run.main_splitter.sizes()
            upper_heights.append(upper)
            lower_heights.append(lower)
            self.assertGreaterEqual(lower, run.main_splitter.widget(1).minimumSizeHint().height())
            self.assertGreaterEqual(run.summary_label.height(), 88)
            self.assertGreaterEqual(run.validation_log.height(), 120)
            self.assertGreaterEqual(run.target_preview_label.height(), 96)
            self.assertGreater(run.target_table.viewport().height(), 90)
            self.assertEqual(self._visible_button_failures(), [])
        self.assertGreater(upper_heights[-1] - upper_heights[0], 100)
        self.assertLessEqual(max(lower_heights) - min(lower_heights), 2)

    def test_manual_splitters_cannot_collapse_required_lower_content(self) -> None:
        run = self.window._run_setup_tab
        self.window.resize(1280, 900)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        run.main_splitter.setSizes([10_000, 1])
        run.target_input_splitter.setSizes([10_000, 1])
        self.app.processEvents()
        self.assertGreaterEqual(
            run.main_splitter.sizes()[1],
            run.main_splitter.widget(1).minimumSizeHint().height(),
        )
        self.assertGreaterEqual(run.target_input_splitter.sizes()[1], 96)

        results = self.window._results_tab
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        results._workspace_splitter.setSizes([10_000, 1])
        results._viewer_splitter.setSizes([10_000, 1])
        self.app.processEvents()
        self.assertGreaterEqual(
            results._workspace_splitter.sizes()[1],
            results._workspace_splitter.widget(1).minimumSizeHint().height(),
        )
        self.assertGreaterEqual(results._minimap_widget.height(), 92)
        self.assertGreaterEqual(results._base_viewer_widget.height(), 276)

    def test_theme_and_tab_switches_preserve_user_splitter_positions(self) -> None:
        run = self.window._run_setup_tab
        results = self.window._results_tab
        self.window.resize(1280, 900)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        run.main_splitter.setSizes([430, 345])
        run_before = run.main_splitter.sizes()
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        results._workspace_splitter.setSizes([360, 457])
        results_before = results._workspace_splitter.sizes()

        for theme in ("dark", "light"):
            apply_theme(self.app, theme)
            self.app.processEvents()
            self.assertEqual(results._workspace_splitter.sizes(), results_before)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.sizes(), run_before)
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.sizes(), results_before)

    def test_results_remain_practical_at_reduced_default_and_expanded_sizes(self) -> None:
        results = self.window._results_tab
        self.window._tab_widget.setCurrentWidget(results)
        for width, height, minimum_base_height in (
            (1024, 768, 240),
            (1280, 900, 276),
            (1440, 1000, 276),
        ):
            self.window.resize(width, height)
            self.app.processEvents()
            self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Vertical)
            # Two compact result rows remain inspectable at the reduced size.
            self.assertGreaterEqual(results._table.viewport().height(), 75)
            self.assertGreaterEqual(results._minimap_widget.height(), 92)
            self.assertGreaterEqual(results._base_viewer_widget.height(), minimum_base_height)
            self.assertEqual(self._visible_button_failures(), [])


if __name__ == "__main__":
    unittest.main()
