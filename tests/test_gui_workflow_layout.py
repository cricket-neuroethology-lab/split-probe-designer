from __future__ import annotations

import unittest
from pathlib import Path
import tempfile

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import QApplication, QLabel

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.design_system import CollapsibleCard, apply_theme


class GuiWorkflowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.window = MainWindow()
        self.addCleanup(self.window.close)

    def test_research_workflow_navigation_preserves_every_product_tab(self) -> None:
        labels = [self.window._tab_widget.tabText(index) for index in range(3)]
        self.assertEqual(
            labels,
            [
                "1  Inputs & References",
                "2  Design & Run",
                "3  Results, Export & History",
            ],
        )
        self.assertIs(self.window._tab_widget.currentWidget(), self.window._run_setup_tab)

    def test_run_and_results_workspaces_respond_without_losing_widgets(self) -> None:
        run = self.window._run_setup_tab
        results = self.window._results_tab
        self.window.show()
        self.window.resize(1400, 900)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.orientation(), Qt.Orientation.Horizontal)
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Horizontal)
        self.window.resize(960, 700)
        self.window._tab_widget.setCurrentWidget(run)
        self.app.processEvents()
        self.assertEqual(run.main_splitter.orientation(), Qt.Orientation.Vertical)
        self.window._tab_widget.setCurrentWidget(results)
        self.app.processEvents()
        self.assertEqual(results._workspace_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertIsNotNone(run.run_config_panel)
        self.assertIsNotNone(results._table)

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

    def test_run_setup_cards_preserve_values_across_collapse_and_theme(self) -> None:
        run = self.window._run_setup_tab
        selected = run.adaptor_pair_combo.currentIndex()
        run.design_configuration_card.set_expanded(False)
        self.assertFalse(run.design_configuration_card.is_expanded())
        self.assertEqual(run.adaptor_pair_combo.currentIndex(), selected)
        apply_theme(self.app, "dark")
        self.assertFalse(run.design_configuration_card.is_expanded())
        self.assertEqual(run.adaptor_pair_combo.currentIndex(), selected)
        run.design_configuration_card.set_expanded(True)
        self.assertTrue(run.design_configuration_card.is_expanded())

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

    def test_collapsible_card_persists_only_presentation_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "ui.ini"), QSettings.Format.IniFormat)
            first = CollapsibleCard("Advanced", settings=settings, settings_key="cards/advanced")
            first.content_layout.addWidget(QLabel("Scientific controls"))
            first.set_expanded(False)
            self.assertFalse(first.is_expanded())
            first.close()
            second = CollapsibleCard("Advanced", settings=settings, settings_key="cards/advanced")
            self.addCleanup(second.close)
            self.assertFalse(second.is_expanded())


if __name__ == "__main__":
    unittest.main()
