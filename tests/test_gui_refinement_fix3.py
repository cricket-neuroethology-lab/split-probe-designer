from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import QApplication

from split_probe_designer.db.asset_db import initialize_asset_db
from split_probe_designer.ui import external_tools_widget as external_tools
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel


class GuiRefinementFix3Tests(unittest.TestCase):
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

    @staticmethod
    def _global_x(widget, root) -> int:
        return widget.mapTo(root, QPoint(0, 0)).x()

    def test_historical_tab1_layout_has_no_300_pixel_equal_width_contract(self) -> None:
        tab = self._run_setup_tab()
        tab.show()
        for width in (960, 1280, 1600):
            tab.resize(width, 900)
            self.app.processEvents()
            adaptor = tab.run_config_panel.adaptor_pair_combo
            resource = tab.run_config_panel.resource_combo
            self.assertEqual(adaptor.width(), resource.width())
            self.assertGreater(tab.validation_group.width(), tab.run_config_panel.width())
            self.assertLessEqual(adaptor.mapTo(tab.run_config_panel, QPoint()).x() + adaptor.width(), tab.run_config_panel.width())
            self.assertLessEqual(resource.mapTo(tab.run_config_panel, QPoint()).x() + resource.width(), tab.run_config_panel.width())
        self.assertEqual(tab.run_config_panel.adaptor_pair_combo.maximumWidth(), 16777215)
        self.assertEqual(tab.run_config_panel.resource_combo.maximumWidth(), 16777215)

    def test_resource_and_adaptor_identity_are_unchanged(self) -> None:
        panel = self._run_setup_tab().run_config_panel
        resource_id = "Dmel_GCF_000001215_4_full_genomic"
        panel._populate_resource_combo([{
            "resource_id": resource_id,
            "display_name": "Qualified Dmel reference / one 279nt QA target",
            "resource_ready_label": "ready",
            "source_path": "/genome.fa",
        }], selected_id=resource_id)
        panel.adaptor_pair_combo.blockSignals(True)
        panel.adaptor_pair_combo.addItem("ISHpalette_S23", "ISHpalette_S23")
        panel.adaptor_pair_combo.blockSignals(False)
        self.assertEqual(panel.resource_combo.currentData(), resource_id)
        self.assertEqual(panel.resource_combo.currentText(), "Dmel reference (GCF_000001215.4)")
        self.assertIn(resource_id, panel.resource_combo.itemData(0, Qt.ToolTipRole))
        self.assertEqual(panel.adaptor_pair_combo.currentData(), "ISHpalette_S23")

    def test_external_columns_match_rnastructure_at_multiple_widths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "assets.sqlite3"
            initialize_asset_db(db)
            with patch.object(external_tools.ExternalToolsWidget, "_resolve_asset_db_path", return_value=db):
                widget = external_tools.ExternalToolsWidget()
            self.addCleanup(widget.close)
            widget.resolution_mode_combo.setCurrentIndex(
                widget.resolution_mode_combo.findData("external_path")
            )
            widget.show()
            generic = external_tools.TOOL_NAMES[0]
            for width in (960, 1280, 1600):
                widget.resize(width, 1100)
                self.app.processEvents()
                comparisons = (
                    (widget._tool_version_labels[generic], widget._rna_version_labels["rnastructure"]["Fold"]),
                    (widget._tool_status_labels[generic], widget._rna_status_labels["rnastructure"]["Fold"]),
                    (widget._tool_path_edits[generic], widget._rna_path_edits["rnastructure"]["Fold"]),
                )
                for external, rna in comparisons:
                    self.assertLessEqual(abs(self._global_x(external, widget) - self._global_x(rna, widget)), 2)
                external_right = self._global_x(widget._tool_browse_buttons[generic], widget) + widget._tool_browse_buttons[generic].width()
                rna_right = self._global_x(widget._rna_browse_buttons["rnastructure"]["Fold"], widget) + widget._rna_browse_buttons["rnastructure"]["Fold"].width()
                self.assertLessEqual(abs(external_right - rna_right), 2)
            self.assertEqual(len(widget._tool_path_edits), 7)
            self.assertEqual(set(widget._rna_path_edits["rnastructure"]), {"Fold", "efn2", "bifold"})


if __name__ == "__main__":
    unittest.main()
