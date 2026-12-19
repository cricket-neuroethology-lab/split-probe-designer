from __future__ import annotations

import os
import sqlite3
import unittest
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.db.history_db import create_design_run_skeleton


@dataclass
class _Target:
    target_id: str
    target_name: str
    sequence: str
    length: int
    canonical_count: int
    ambiguous_count: int
    invalid_count: int
    status: str


def _selector_state() -> dict[str, object]:
    return {
        "selected_genome_id": "genome_a",
        "selected_adapter_library_id": "adapter_a",
        "selected_score_profile_id": "managed_in_design_parameters_dialog",
        "selected_primer3_profile_id": "managed_in_design_parameters_dialog",
        "selected_annotation_mode": "none",
        "selected_sweep_preset": "default",
        "resolved_bowtie2_index_id": "bt2_a",
        "resolved_blast_db_id": "blast_a",
        "source_ready": True,
        "bowtie2_ready": True,
        "blast_ready": True,
    }


def _qt_app():
    if find_spec("PyQt6") is None:
        raise unittest.SkipTest("PyQt6 is not available")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class ResultsTableSortingQtTests(unittest.TestCase):
    def test_results_candidate_numeric_sort_and_checked_metadata_stability(self) -> None:
        self._app = _qt_app()
        from PyQt6.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._rows = [
            {
                "candidate_id": "C10",
                "final_rank": 10,
                "final_rank_display": "10",
                "selection_score": 10.0,
                "selection_score_display": "10.00",
                "target_id": "T1",
                "target_display": "target",
                "tile_start_1based": 10,
                "tile_end_1based": 20,
                "tile_display": "10-20",
                "probe_pair_display": "P1: AAA\nP2: TTT",
                "metrics_display": "",
                "structure_qc_display": "",
                "eval_status": "completed",
            },
            {
                "candidate_id": "C2",
                "final_rank": 2,
                "final_rank_display": "2",
                "selection_score": 2.0,
                "selection_score_display": "2.00",
                "target_id": "T1",
                "target_display": "target",
                "tile_start_1based": 2,
                "tile_end_1based": 8,
                "tile_display": "2-8",
                "probe_pair_display": "P1: CCC\nP2: GGG",
                "metrics_display": "",
                "structure_qc_display": "",
                "eval_status": "completed",
            },
        ]
        tab._target_sequence_map = {"T1": "A" * 40}
        tab._annotation_rows_by_target = {}
        tab._populate_table()
        tab._table.item(0, 0).setCheckState(Qt.CheckState.Checked)

        tab._sort_results_by_column(2)

        self.assertEqual(tab._record_for_table_row(0)["candidate_id"], "C2")
        self.assertEqual(tab.get_checked_candidate_ids(), ["C10"])

    def test_saved_results_numeric_sort_and_checked_row_stability(self) -> None:
        self._app = _qt_app()
        from PyQt6.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            history_db = Path(tmp_dir) / "history.sqlite3"
            target = _Target("T1", "target", "ACGT", 4, 4, 0, 0, "ok")
            create_design_run_skeleton(
                history_db,
                run_id="RUN_10",
                output_dir=Path(tmp_dir) / "run10",
                targets=[target],
                selector_state=_selector_state(),
                batch_id="batch",
                batch_index=10,
                batch_total=10,
            )
            create_design_run_skeleton(
                history_db,
                run_id="RUN_2",
                output_dir=Path(tmp_dir) / "run2",
                targets=[target],
                selector_state=_selector_state(),
                batch_id="batch",
                batch_index=2,
                batch_total=10,
            )
            with sqlite3.connect(str(history_db)) as conn:
                conn.execute("UPDATE run SET created_at = ? WHERE run_id = ?", ("2026-07-11T10:00:00", "RUN_10"))
                conn.execute("UPDATE run SET created_at = ? WHERE run_id = ?", ("2026-07-11T09:00:00", "RUN_2"))

            dialog = SavedRunsDialog(None, history_db_path=str(history_db))
            self.addCleanup(dialog.close)
            for row in range(dialog._table.rowCount()):
                if dialog._table.item(row, 1).text() == "RUN_10":
                    dialog._table.item(row, 0).setCheckState(Qt.CheckState.Checked)

            dialog._sort_by_column(9)

            self.assertEqual(dialog._table.item(0, 1).text(), "RUN_2")
            self.assertEqual(dialog._table.item(1, 1).text(), "RUN_10")
            self.assertEqual(dialog._checked_run_ids(), ["RUN_10"])

    def test_saved_results_search_case_insensitive_partial_match_and_target_id_fallback(self) -> None:
        self._app = _qt_app()
        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            history_db = Path(tmp_dir) / "history.sqlite3"
            target_named = _Target("T1", "GbSerT", "ACGT", 4, 4, 0, 0, "ok")
            target_unnamed = _Target("T2", "", "ACGT", 4, 4, 0, 0, "ok")
            create_design_run_skeleton(
                history_db,
                run_id="RUN_NAMED",
                output_dir=Path(tmp_dir) / "run_named",
                targets=[target_named],
                selector_state=_selector_state(),
            )
            create_design_run_skeleton(
                history_db,
                run_id="RUN_UNNAMED",
                output_dir=Path(tmp_dir) / "run_unnamed",
                targets=[target_unnamed],
                selector_state=_selector_state(),
            )

            dialog = SavedRunsDialog(None, history_db_path=str(history_db))
            self.addCleanup(dialog.close)

            def visible_run_ids() -> list[str]:
                return [
                    dialog._table.item(row, 1).text()
                    for row in range(dialog._table.rowCount())
                    if not dialog._table.isRowHidden(row)
                ]

            dialog._search_edit.setText("sert")
            self.assertEqual(visible_run_ids(), ["RUN_NAMED"])

            dialog._search_edit.setText("T2")
            self.assertEqual(visible_run_ids(), ["RUN_UNNAMED"])

            dialog._search_edit.setText("")
            self.assertEqual(sorted(visible_run_ids()), ["RUN_NAMED", "RUN_UNNAMED"])

    def test_saved_results_search_coexists_with_sort_and_preserves_checked_state(self) -> None:
        self._app = _qt_app()
        from PyQt6.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            history_db = Path(tmp_dir) / "history.sqlite3"
            target_a = _Target("T1", "GbSerT", "ACGT", 4, 4, 0, 0, "ok")
            target_b = _Target("T2", "Notch1", "ACGT", 4, 4, 0, 0, "ok")
            create_design_run_skeleton(
                history_db,
                run_id="RUN_SERT",
                output_dir=Path(tmp_dir) / "run_sert",
                targets=[target_a],
                selector_state=_selector_state(),
            )
            create_design_run_skeleton(
                history_db,
                run_id="RUN_NOTCH",
                output_dir=Path(tmp_dir) / "run_notch",
                targets=[target_b],
                selector_state=_selector_state(),
            )

            dialog = SavedRunsDialog(None, history_db_path=str(history_db))
            self.addCleanup(dialog.close)

            for row in range(dialog._table.rowCount()):
                if dialog._table.item(row, 1).text() == "RUN_NOTCH":
                    dialog._table.item(row, 0).setCheckState(Qt.CheckState.Checked)

            dialog._sort_by_column(1)
            dialog._search_edit.setText("sert")

            visible_rows = [row for row in range(dialog._table.rowCount()) if not dialog._table.isRowHidden(row)]
            self.assertEqual([dialog._table.item(row, 1).text() for row in visible_rows], ["RUN_SERT"])

            # Checked row remains checked (and part of the Append Targets scope)
            # even though the search filter has hidden it.
            self.assertEqual(dialog._checked_run_ids(), ["RUN_NOTCH"])

            dialog._search_edit.setText("")
            self.assertEqual(dialog._checked_run_ids(), ["RUN_NOTCH"])


if __name__ == "__main__":
    unittest.main()
