from __future__ import annotations

import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QHBoxLayout

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.design_system import apply_theme


class GuiWorkflowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.window = MainWindow()
        self.addCleanup(self.window.close)

    def test_v200_tab_order_and_labels_are_restored(self) -> None:
        labels = [self.window._tab_widget.tabText(index) for index in range(3)]
        self.assertEqual(
            labels,
            ["Run Setup", "Results / Viewer", "Assets / Settings"],
        )
        self.assertIs(self.window._tab_widget.currentWidget(), self.window._run_setup_tab)

    def test_v200_vertical_splitters_do_not_reorient_on_resize(self) -> None:
        run = self.window._run_setup_tab
        results = self.window._results_tab
        self.window.show()
        self.window.resize(1400, 900)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.orientation(), Qt.Orientation.Vertical)
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Vertical)
        self.window.resize(960, 700)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.orientation(), Qt.Orientation.Vertical)
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertIsNotNone(run.run_config_panel)
        self.assertIsNotNone(results._table)

    def test_v200_run_configuration_and_validation_are_direct_siblings(self) -> None:
        run = self.window._run_setup_tab
        lower_panel = run.main_splitter.widget(1)
        self.assertIsInstance(lower_panel.layout(), QHBoxLayout)
        self.assertIs(lower_panel.layout().itemAt(0).widget(), run.run_config_panel)
        self.assertIs(lower_panel.layout().itemAt(1).widget(), run.validation_group)
        self.assertFalse(hasattr(run, "design_configuration_card"))
        self.assertFalse(hasattr(run, "validation_card"))

    def test_theme_switch_preserves_navigation_and_splitter_geometry(self) -> None:
        self.window._tab_widget.setCurrentWidget(self.window._results_tab)
        splitter = self.window._results_tab._workspace_splitter
        splitter.setSizes([610, 390])
        before = splitter.sizes()
        apply_theme(self.app, "dark")
        self.assertIs(self.window._tab_widget.currentWidget(), self.window._results_tab)
        self.assertEqual(splitter.sizes(), before)
        apply_theme(self.app, "light")
        self.assertEqual(splitter.sizes(), before)

    def test_theme_switch_preserves_run_configuration_values(self) -> None:
        run = self.window._run_setup_tab
        selected = run.adaptor_pair_combo.currentIndex()
        apply_theme(self.app, "dark")
        self.assertEqual(run.adaptor_pair_combo.currentIndex(), selected)

    def test_theme_switch_preserves_active_worker_identity_without_rerun(self) -> None:
        run = self.window._run_setup_tab
        original_run_id = run._active_design_run_id
        original_process = run._design_run_process
        sentinel_run_id = "THEME-INVARIANCE-ACTIVE-WORKER"
        run._active_design_run_id = sentinel_run_id
        try:
            apply_theme(self.app, "dark")
            apply_theme(self.app, "light")
            self.assertEqual(run._active_design_run_id, sentinel_run_id)
            self.assertIs(run._design_run_process, original_process)
        finally:
            run._active_design_run_id = original_run_id

if __name__ == "__main__":
    unittest.main()
