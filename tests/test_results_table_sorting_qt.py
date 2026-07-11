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
    if find_spec("PyQt5") is None:
        raise unittest.SkipTest("PyQt5 is not available")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class ResultsTableSortingQtTests(unittest.TestCase):
    def test_results_candidate_numeric_sort_and_checked_metadata_stability(self) -> None:
        _qt_app()
        from PyQt5.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._rows = [
            {
                "candidate_id": "C10",
                "final_rank": 10,
                "final_rank_display": "10",
                "final_penalty": 10.0,
                "final_penalty_display": "10.00",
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
                "final_penalty": 2.0,
                "final_penalty_display": "2.00",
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
        tab._table.item(0, 0).setCheckState(Qt.Checked)

        tab._sort_results_by_column(2)

        self.assertEqual(tab._record_for_table_row(0)["candidate_id"], "C2")
        self.assertEqual(tab.get_checked_candidate_ids(), ["C10"])

    def test_saved_results_numeric_sort_and_checked_row_stability(self) -> None:
        _qt_app()
        from PyQt5.QtCore import Qt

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
                    dialog._table.item(row, 0).setCheckState(Qt.Checked)

            dialog._sort_by_column(9)

            self.assertEqual(dialog._table.item(0, 1).text(), "RUN_2")
            self.assertEqual(dialog._table.item(1, 1).text(), "RUN_10")
            self.assertEqual(dialog._checked_run_ids(), ["RUN_10"])


if __name__ == "__main__":
    unittest.main()
