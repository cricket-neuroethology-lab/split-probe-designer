from __future__ import annotations

import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QLabel, QScrollArea, QSizePolicy, QTextEdit

from split_probe_designer.db.asset_db import initialize_asset_db, set_environment_config
from split_probe_designer.ui import external_tools_widget as external_tools
from split_probe_designer.ui.dialogs.annotation_editor_dialog import AnnotationEditorDialog
from split_probe_designer.ui.dialogs.design_parameters_dialog import ScoringWeightSpinBox
from split_probe_designer.ui.dialogs.export_dialog import ExportDialog
from split_probe_designer.ui.dialogs.paste_sequence_dialog import PasteSequenceDialog
from split_probe_designer.ui.dialogs.run_design_parameters_viewer_dialog import (
    RunDesignParametersViewerDialog,
)
from split_probe_designer.ui.tabs.results_tab import ResultsTab


class Qa35GuiLayoutRemediationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_scoring_weight_editor_is_readable_and_lossless(self) -> None:
        editor = ScoringWeightSpinBox()
        self.addCleanup(editor.close)
        value = 99.12345678901234
        editor.setValue(value)
        self.assertGreaterEqual(editor.minimumWidth(), 180)
        self.assertEqual(editor.lineEdit().text(), repr(value))
        self.assertEqual(editor.value(), value)
        self.assertEqual(editor.lineEdit().accessibleName(), "Scoring weight value")

    def test_long_target_does_not_expand_annotation_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "assets.sqlite3"
            initialize_asset_db(db_path)
            name = "長い標的_" + "unicode_target_" * 80
            target = types.SimpleNamespace(
                target_id="T001", target_name=name, length=279
            )
            dialog = AnnotationEditorDialog(db_path=db_path, targets=[target])
            self.addCleanup(dialog.close)
            dialog.resize(820, 560)
            dialog.show()
            self.app.processEvents()
            self.assertLessEqual(dialog.width(), 900)
            self.assertEqual(dialog.target_combo.itemData(0, Qt.ToolTipRole), f"{name} [T001] len=279")
            self.assertTrue(dialog.target_combo.sizePolicy().horizontalPolicy())

    def test_long_snapshot_target_wraps_without_expanding_dialog(self) -> None:
        target = "実験標的_" + "long_target_" * 100
        dialog = RunDesignParametersViewerDialog(
            snapshot={
                "run_id": "RUN_LAYOUT",
                "target_display": target,
                "sections": {"primer3": {"chemistry_origin": {"contract": "fixed", "source": "default"}}},
            }
        )
        self.addCleanup(dialog.close)
        dialog.resize(860, 680)
        dialog.show()
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), 900)
        selectable = [label for label in dialog.findChildren(QLabel) if label.toolTip() == target]
        self.assertEqual(len(selectable), 1)
        self.assertTrue(selectable[0].wordWrap())
        structured = [
            w for w in dialog.findChildren(QTextEdit)
            if '"contract": "fixed"' in w.toPlainText() and w.maximumHeight() == 132
        ]
        self.assertEqual(len(structured), 1)

    def test_form_fields_expand(self) -> None:
        paste = PasteSequenceDialog()
        export = ExportDialog(displayed_count=1)
        self.addCleanup(paste.close)
        self.addCleanup(export.close)
        self.assertEqual(paste.target_name_edit.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)
        self.assertEqual(export._normalized_target_edit.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)

    def test_export_preview_uses_real_sequences_and_zero_scope_is_disabled(self) -> None:
        dialog = ExportDialog(
            sample_record={
                "target_name": "target",
                "p1_full_seq_dna": "ACGTACGT",
                "p2_full_seq_dna": "TGCATGCA",
            },
            displayed_count=1,
        )
        self.addCleanup(dialog.close)
        preview = dialog._preview.toPlainText()
        self.assertIn("ACGTACGT", preview)
        self.assertIn("TGCATGCA", preview)
        self.assertNotIn("NNNNNNNN", preview)

        empty = ExportDialog(displayed_count=0, checked_count=0)
        self.addCleanup(empty.close)
        self.assertFalse(empty._export_now_button.isEnabled())

    def test_tool_results_are_bound_to_resolution_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "assets.sqlite3"
            initialize_asset_db(db_path)
            set_environment_config(
                db_path,
                resolution_mode="external_path",
                conda_executable_path="",
                conda_env_name="",
                env_python_path="",
                auto_detect_on_startup=0,
            )
            with patch.object(external_tools.ExternalToolsWidget, "_resolve_asset_db_path", return_value=db_path):
                widget = external_tools.ExternalToolsWidget()
            self.addCleanup(widget.close)
            widget._tool_results_mode = "external_path"
            for name in external_tools.TOOL_NAMES:
                widget._tool_last_results[name] = {
                    "status": "success", "version": "v1", "message": "ok", "resolved_path": f"/bin/{name}"
                }
            conda_index = widget.resolution_mode_combo.findData("conda_env")
            widget.resolution_mode_combo.setCurrentIndex(conda_index)
            self.app.processEvents()
            self.assertIn("Not tested for this mode", widget.mode_summary_label.text())
            self.assertIn("0/", widget.mode_summary_label.text())
            self.assertTrue(all("not tested for this mode" in label.text() for label in widget._conda_status_labels.values()))

    def test_results_base_viewer_has_bounded_scroll_viewport(self) -> None:
        with patch.object(ResultsTab, "_apply_auto_context", return_value=None):
            tab = ResultsTab()
        self.addCleanup(tab.close)
        self.assertIsInstance(tab._base_viewer_scroll, QScrollArea)
        self.assertIs(tab._base_viewer_scroll.widget(), tab._base_viewer_widget)
        self.assertTrue(tab._base_viewer_scroll.widgetResizable())
        self.assertGreaterEqual(tab._base_viewer_widget.minimumHeight(), 276)

        tab._base_viewer_widget.set_payload(
            {
                "candidate_id": "C001",
                "target_display": "long target",
                "target_window_seq_rna": "A" * 120,
                "target_window_start_1based": 1,
                "target_window_end_1based": 120,
                "p1_arm_target_start": 1,
                "p1_arm_target_end": 20,
                "p2_arm_target_start": 101,
                "p2_arm_target_end": 120,
                "p1_arm_seq_dna": "T" * 20,
                "p2_arm_seq_dna": "T" * 20,
            }
        )
        content_width = tab._base_viewer_widget.minimumWidth()
        self.assertGreater(content_width, 920)
        tab._base_viewer_scroll.resize(700, 300)
        tab._base_viewer_scroll.show()
        self.app.processEvents()
        self.assertGreater(tab._base_viewer_scroll.horizontalScrollBar().maximum(), 0)
        tab._base_viewer_scroll.resize(content_width + 200, 300)
        self.app.processEvents()
        self.assertGreaterEqual(tab._base_viewer_widget.width(), tab._base_viewer_scroll.viewport().width())

    def test_native_result_record_resolves_real_export_preview_sequences(self) -> None:
        with patch.object(ResultsTab, "_apply_auto_context", return_value=None):
            tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._target_sequence_map = {}
        payload = tab._build_viewer_payload(
            {
                "target_id": "T001",
                "left_probe_seq": "ACGT",
                "right_probe_seq": "TGCA",
                "left_augmented_seq": "GGAAACGT",
                "right_augmented_seq": "TGCATTCC",
                "tile_start_1based": 1,
                "tile_end_1based": 8,
            }
        )
        self.assertEqual(payload["p1_full_seq_dna"], "GGAAACGT")
        self.assertEqual(payload["p2_full_seq_dna"], "TGCATTCC")

    def test_open_export_dialog_preserves_header_fields_and_adds_only_sequences(self) -> None:
        with patch.object(ResultsTab, "_apply_auto_context", return_value=None):
            tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._target_sequence_map = {}
        tab._rows = [
            {
                "target_id": "T001",
                "target_name": "LONG TARGET NAME FROM RESULT ROW",
                "target_display": "LONG TARGET NAME FROM RESULT ROW",
                "final_rank_display": "4",
                "adaptor_5p_asset_id": "P1S23",
                "adaptor_3p_asset_id": "P2S23",
                "left_probe_seq": "ACGT",
                "right_probe_seq": "TGCA",
                "left_augmented_seq": "GGAAACGT",
                "right_augmented_seq": "TGCATTCC",
                "tile_start_1based": 1,
                "tile_end_1based": 8,
            }
        ]
        fake_dialog = MagicMock()
        fake_dialog.Accepted = 1
        fake_dialog.exec_.return_value = 0
        with patch("split_probe_designer.ui.tabs.results_tab.ExportDialog", return_value=fake_dialog) as dialog_class:
            tab._open_export_dialog()
        preview_record = dialog_class.call_args.kwargs["sample_record"]
        self.assertEqual(preview_record["target_display"], "LONG TARGET NAME FROM RESULT ROW")
        self.assertEqual(preview_record["final_rank_display"], "4")
        self.assertEqual(preview_record["adaptor_5p_asset_id"], "P1S23")
        self.assertEqual(preview_record["p1_full_seq_dna"], "GGAAACGT")
        self.assertEqual(preview_record["p2_full_seq_dna"], "TGCATTCC")

    def test_structured_provenance_tolerates_non_json_native_values(self) -> None:
        dialog = RunDesignParametersViewerDialog(
            snapshot={
                "sections": {
                    "primer3": {
                        "nested": {Path("input.fa"): {"tags": {"a", "b"}}}
                    }
                }
            }
        )
        self.addCleanup(dialog.close)
        rendered = "\n".join(widget.toPlainText() for widget in dialog.findChildren(QTextEdit))
        self.assertIn('"input.fa"', rendered)
        self.assertIn("{'", rendered)


if __name__ == "__main__":
    unittest.main()
