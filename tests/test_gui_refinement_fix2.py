from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QComboBox, QSizePolicy

from split_probe_designer.db.asset_db import initialize_asset_db
from split_probe_designer.ui import external_tools_widget as external_tools
from split_probe_designer.ui.tabs.results_tab import ResultsTab
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel


class GuiRefinementFix2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _run_setup_tab(self) -> RunSetupTab:
        with (
            patch.object(RunConfigSelectorPanel, "refresh_from_asset_db", return_value=None),
            patch.object(RunSetupTab, "_reload_adaptor_pair_selector", return_value=None),
            patch.object(RunSetupTab, "refresh_validation_summary", return_value=None),
            patch.object(RunSetupTab, "_poll_run_status", return_value=None),
        ):
            tab = RunSetupTab()
        self.addCleanup(tab.close)
        return tab

    def _results_tab(self) -> ResultsTab:
        with patch.object(ResultsTab, "_apply_auto_context", return_value=None):
            tab = ResultsTab()
        self.addCleanup(tab.close)
        return tab

    def test_lower_panels_restore_historical_one_to_two_stretch(self) -> None:
        tab = self._run_setup_tab()
        tab.show()
        for width in (960, 1280, 1800):
            tab.resize(width, 800)
            self.app.processEvents()
            left = tab.run_config_panel.width()
            right = tab.validation_group.width()
            self.assertGreater(right, left, (width, left, right))
        layout = tab.main_splitter.widget(1).layout()
        self.assertEqual(layout.stretch(0), 1)
        self.assertEqual(layout.stretch(1), 2)

    def test_resource_labels_are_concise_unique_and_keep_identity(self) -> None:
        with patch.object(RunConfigSelectorPanel, "refresh_from_asset_db", return_value=None):
            panel = RunConfigSelectorPanel()
        self.addCleanup(panel.close)
        rows = [
            {
                "resource_id": "Dmel_GCF_000001215_4_full_genomic",
                "display_name": "Qualified Dmel reference / one 279nt QA target",
                "resource_ready_label": "ready",
                "source_path": "/long/source/genome.fa",
                "bt2_prefix": "/long/index/dmel",
                "blast_prefix": "/long/blast/dmel",
            },
            {
                "resource_id": "local_alpha",
                "display_name": "A local reference with an extremely long descriptive resource name",
                "resource_ready_label": "ready",
                "source_path": "/local/alpha.fa",
            },
            {
                "resource_id": "local_beta",
                "display_name": "A local reference with an extremely long descriptive resource name",
                "resource_ready_label": "ready",
                "source_path": "/local/beta.fa",
            },
        ]
        panel._populate_resource_combo(rows, selected_id="local_beta")
        self.assertEqual(panel.resource_combo.itemData(0), rows[0]["resource_id"])
        self.assertEqual(panel.resource_combo.currentData(), "local_beta")
        self.assertEqual(panel.resource_combo.itemText(0), "Dmel reference (GCF_000001215.4)")
        self.assertNotEqual(panel.resource_combo.itemText(1), panel.resource_combo.itemText(2))
        self.assertIn("Resource ID: local_beta", panel.resource_combo.itemData(2, Qt.ToolTipRole))
        self.assertEqual(
            panel.resource_combo.sizeAdjustPolicy(),
            QComboBox.AdjustToContentsOnFirstShow,
        )

    def test_results_restore_native_selection_style_and_keep_behavior_connections(self) -> None:
        tab = self._results_tab()
        self.assertNotIn("QTableWidget::item:selected", tab._table.styleSheet())
        self.assertEqual(tab._table.selectionBehavior(), tab._table.SelectRows)
        self.assertEqual(tab._table.selectionMode(), tab._table.SingleSelection)

    def test_history_expands_and_run_id_is_bounded_with_full_tooltips(self) -> None:
        tab = self._results_tab()
        history = "/a/complete/history/location/run_history.sqlite3"
        run_id = "RUN_20261018T054235295933Z"
        tab._set_history_db_path_display(history)
        tab._run_id_edit.setText(run_id)
        tab.resize(1600, 900)
        tab.show()
        self.app.processEvents()
        self.assertGreater(tab._history_db_path_edit.width(), tab._run_id_edit.width())
        self.assertEqual(tab._run_id_edit.width(), 288)
        self.assertEqual(tab._history_db_path_edit.toolTip(), history)
        self.assertEqual(tab._run_id_edit.toolTip(), run_id)

    def test_external_resolution_mode_is_compact_and_paths_expand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "assets.sqlite3"
            initialize_asset_db(db)
            with patch.object(external_tools.ExternalToolsWidget, "_resolve_asset_db_path", return_value=db):
                widget = external_tools.ExternalToolsWidget()
            self.addCleanup(widget.close)
            widget.resize(1400, 1000)
            widget.show()
            self.app.processEvents()
            self.assertEqual(
                widget.resolution_mode_combo.sizePolicy().horizontalPolicy(),
                QSizePolicy.Maximum,
            )
            self.assertLess(widget.resolution_mode_combo.width(), widget.conda_executable_edit.width())
            self.assertEqual(len(widget._tool_path_edits), 7)
            self.assertEqual(set(widget._rna_path_edits["rnastructure"]), {"Fold", "efn2", "bifold"})


if __name__ == "__main__":
    unittest.main()
