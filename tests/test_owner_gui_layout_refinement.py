from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QFormLayout, QSizePolicy, QSplitter

from split_probe_designer.db.asset_db import initialize_asset_db
from split_probe_designer.scientific_contracts import PRIMER3_CHEMISTRY
from split_probe_designer.ui import external_tools_widget as external_tools
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.tabs.results_tab import (
    ResultsTab,
    candidate_rows_with_run_adaptor_metadata,
)
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.widgets.results_minimap_contract import candidate_summary_text
from split_probe_designer.ui.widgets.results_minimap_widget import ResultsMinimapWidget
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel


def candidate(candidate_id: str, rank: int, score: float, start: int) -> dict:
    return {
        "candidate_id": candidate_id,
        "final_rank": rank,
        "final_rank_display": str(rank),
        "selection_score": score,
        "selection_score_display": f"{score:.2f}",
        "target_id": "T001",
        "target_display": "target_" + "long_name_" * 12,
        "tile_start_1based": start,
        "tile_end_1based": start + 39,
        "tile_display": f"{start}-{start + 39}",
        "left_len_nt": 20,
        "right_len_nt": 21,
        "base_left_tm": 62.5,
        "base_right_tm": 63.1,
        "left_gc_fraction": 0.45,
        "right_gc_fraction": 0.52,
        "structure_qc_display": "P1: MFE -2.1\nP2: MFE -2.4",
        "selected_adaptor_pair_name": "ISHpalette_S23",
        "probe_pair_display": "P1: AAA\nP2: TTT",
        "metrics_display": "",
        "eval_status": "completed",
    }


class OwnerGuiLayoutRefinementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def results_tab(self) -> ResultsTab:
        with patch.object(ResultsTab, "_apply_auto_context", return_value=None):
            tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._target_sequence_map = {"T001": "A" * 300}
        tab._annotation_rows_by_target = {}
        return tab

    def test_results_initial_split_prioritizes_viewer_and_hides_summary_strip(self) -> None:
        tab = self.results_tab()
        self.assertIsInstance(tab._results_splitter, QSplitter)
        sizes = tab._results_splitter.sizes()
        self.assertEqual(len(sizes), 2)
        self.assertFalse(tab._viewer_summary.isVisible())
        tab.resize(1000, 800)
        tab.show()
        QApplication.processEvents()
        sizes = tab._results_splitter.sizes()
        self.assertGreater(sizes[1], sizes[0])

    def test_candidate_tooltip_uses_row_metadata_and_explicit_missing_values(self) -> None:
        text = candidate_summary_text(candidate("C002", 2, 8.25, 50))
        self.assertIn("Candidate: C002", text)
        self.assertIn("Rank: 2", text)
        self.assertIn("Score: 8.25", text)
        self.assertIn("P1: 20 nt", text)
        self.assertIn("GC 45%", text)
        self.assertIn("ISHpalette_S23", text)
        missing = candidate_summary_text({"candidate_id": "C003"})
        self.assertIn("Target: N/A", missing)
        self.assertIn("Adaptor: N/A", missing)

    def test_saved_rows_inherit_authoritative_run_adaptor_for_tooltips(self) -> None:
        row = candidate("C004", 4, 7.5, 75)
        row.pop("selected_adaptor_pair_name")
        context = {
            "selected_adaptor_pair_name": "ISHpalette_S23",
            "selected_adaptor_pair_id": "ISHpalette_S23",
            "selected_adaptor_pair": {
                "pair_id": "ISHpalette_S23",
                "pair_name": "ISHpalette_S23",
                "adaptor_5p_asset_id": "P1S23",
                "adaptor_3p_asset_id": "P2S23",
            },
        }
        enriched = candidate_rows_with_run_adaptor_metadata([row], context)
        self.assertNotIn("selected_adaptor_pair_name", row)
        self.assertIn("Adaptor: ISHpalette_S23", candidate_summary_text(enriched[0]))

    def test_row_adaptor_identity_takes_precedence_over_run_context(self) -> None:
        row = candidate("C005", 5, 7.0, 90)
        enriched = candidate_rows_with_run_adaptor_metadata(
            [row], {"selected_adaptor_pair_name": "different-run-pair"}
        )
        self.assertIn("Adaptor: ISHpalette_S23", candidate_summary_text(enriched[0]))

    def test_table_tooltip_is_candidate_specific(self) -> None:
        tab = self.results_tab()
        tab._rows = [candidate("C001", 1, 9.0, 1), candidate("C002", 2, 8.0, 50)]
        tab._populate_table()
        self.assertIn("Candidate: C001", tab._table.item(0, 3).toolTip())
        self.assertIn("Candidate: C002", tab._table.item(1, 3).toolTip())

    def test_minimap_hover_uses_rectangle_candidate_not_selected_candidate(self) -> None:
        widget = ResultsMinimapWidget()
        self.addCleanup(widget.close)
        widget.set_rows(
            [candidate("C001", 1, 9.0, 1), candidate("C002", 2, 8.0, 50)],
            selected_candidate_id="C001",
            selected_target_id="T001",
            selected_target_length=300,
        )
        widget._hit_regions = [(QRectF(0, 0, 50, 50), "C002")]
        event = QMouseEvent(
            QEvent.MouseMove,
            QPointF(10, 10),
            Qt.NoButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        with patch("split_probe_designer.ui.widgets.results_minimap_widget.QToolTip.showText") as show:
            widget.mouseMoveEvent(event)
        tooltip = show.call_args.args[1]
        self.assertIn("Candidate: C002", tooltip)
        self.assertNotIn("Candidate: C001", tooltip)

    def test_checkbox_click_does_not_change_displayed_selection(self) -> None:
        tab = self.results_tab()
        tab._rows = [candidate("C001", 1, 9.0, 1), candidate("C002", 2, 8.0, 50)]
        tab._populate_table()
        tab.resize(1100, 800)
        tab.show()
        tab._table.selectRow(0)
        self.app.processEvents()
        rect = tab._table.visualItemRect(tab._table.item(1, 0))
        QTest.mouseClick(tab._table.viewport(), Qt.LeftButton, pos=rect.center())
        self.app.processEvents()
        self.assertEqual(tab._record_for_table_row(tab._table.selectedRanges()[0].topRow())["candidate_id"], "C001")
        self.assertEqual(tab.get_checked_candidate_ids(), ["C002"])

    def test_sort_preserves_selected_candidate_identity(self) -> None:
        tab = self.results_tab()
        tab._rows = [candidate("C010", 10, 1.0, 100), candidate("C002", 2, 9.0, 20)]
        tab._populate_table()
        tab._table.selectRow(0)
        tab._sort_results_by_column(1)
        selected = tab._record_for_table_row(tab._table.selectedRanges()[0].topRow())
        self.assertEqual(selected["candidate_id"], "C010")

    def test_history_path_expands_and_full_value_is_available(self) -> None:
        tab = self.results_tab()
        path = "/a/very/long/history/location/run_history.sqlite3"
        tab._set_history_db_path_display(path)
        self.assertEqual(tab._history_db_path_edit.text(), path)
        self.assertEqual(tab._history_db_path_edit.toolTip(), path)
        self.assertEqual(
            tab._history_db_path_edit.sizePolicy().horizontalPolicy(),
            QSizePolicy.Expanding,
        )
        self.assertEqual(tab._run_id_edit.maximumWidth(), 288)

    def test_external_tool_primary_status_is_concise_and_diagnostics_keep_raw_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "assets.sqlite3"
            initialize_asset_db(db)
            with patch.object(external_tools.ExternalToolsWidget, "_resolve_asset_db_path", return_value=db):
                widget = external_tools.ExternalToolsWidget()
            self.addCleanup(widget.close)
            name = external_tools.TOOL_NAMES[0]
            widget._tool_last_results[name] = {
                "status": "success",
                "version": "tool suite version 2.16.0+ build abc",
                "message": "Version command succeeded. probe=/opt/tool --version ; rc=0 ; tool 2.16.0+",
                "resolved_path": "/opt/tool",
            }
            widget._update_tool_result_widgets(
                name,
                status="success",
                version="tool suite version 2.16.0+ build abc",
                message="Version command succeeded. probe=/opt/tool --version ; rc=0 ; tool 2.16.0+",
                resolved_path="/opt/tool",
            )
            self.assertEqual(widget._tool_status_labels[name].text(), "Ready")
            self.assertEqual(widget._tool_version_labels[name].text(), "2.16.0+")
            index = widget._diagnostic_selector.findText(name)
            self.assertGreaterEqual(index, 0)
            widget._diagnostic_selector.setCurrentIndex(index)
            widget._refresh_diagnostics()
            diagnostics = widget._diagnostic_text.toPlainText()
            self.assertIn("/opt/tool", diagnostics)
            self.assertIn("tool suite version 2.16.0+ build abc", diagnostics)
            self.assertIn("/opt/tool --version", diagnostics)
            self.assertNotIn("Validation command: /opt/tool --version ; rc=", diagnostics)
            self.assertFalse(widget._diagnostics_group.isChecked())

    def test_design_parameters_use_equal_columns_and_fixed_chemistry_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "assets.sqlite3"
            dialog = DesignParametersDialog(db_path=db, preset_id="default")
            self.addCleanup(dialog.close)
            chemistry_group = dialog.chemistry_fields["salt_monovalent_mM"].parentWidget()
            self.assertTrue(all(field.isReadOnly() for field in dialog.chemistry_fields.values()))
            self.assertEqual(dialog.chemistry_fields["tm_formula"].text(), "SantaLucia (1)")
            self.assertEqual(dialog.chemistry_fields["salt_corrections"].text(), "SantaLucia (1)")
            self.assertEqual(
                {key: dialog._collect_sections()["primer3"][key] for key in PRIMER3_CHEMISTRY},
                PRIMER3_CHEMISTRY,
            )
            forms = chemistry_group.findChildren(QFormLayout)
            self.assertEqual(len(forms), 2)

    def test_run_setup_lower_panels_use_historical_one_to_two_stretch(self) -> None:
        with (
            patch.object(RunConfigSelectorPanel, "refresh_from_asset_db", return_value=None),
            patch.object(RunSetupTab, "_reload_adaptor_pair_selector", return_value=None),
            patch.object(RunSetupTab, "refresh_validation_summary", return_value=None),
            patch.object(RunSetupTab, "_poll_run_status", return_value=None),
        ):
            tab = RunSetupTab()
        self.addCleanup(tab.close)
        lower = tab.main_splitter.widget(1)
        layout = lower.layout()
        self.assertEqual(layout.stretch(0), 1)
        self.assertEqual(layout.stretch(1), 2)
        tab.resize(1280, 900)
        tab.show()
        self.app.processEvents()
        self.assertGreater(tab.validation_group.width(), tab.run_config_panel.width())


if __name__ == "__main__":
    unittest.main()
