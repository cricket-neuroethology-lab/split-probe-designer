from __future__ import annotations

import os
import tempfile
import unittest
from split_probe_designer.scientific_contracts import BLAST_OUTFMT
from importlib.util import find_spec
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "PYTHONPYCACHEPREFIX",
    str(Path(tempfile.gettempdir()) / "spd_v200_test_pycache"),
)


def _complete_run_context(*, half_len_max_nt: int = 27) -> dict[str, object]:
    return {
        "design_defaults_snapshot": {
            "candidate_generation": {
                "gap_nt": 2,
                "anchor_step_nt": 1,
                "half_len_min_nt": 23,
                "half_len_max_nt": half_len_max_nt,
                "gc_min_fraction": 0.40,
                "gc_max_fraction": 0.65,
                "max_homopolymer_nt": 4,
                "low_complexity_entropy_min": 1.5,
                "repeat_motif_min_repeats_2mer": 4,
                "repeat_motif_min_repeats_3mer": 3,
                "repeat_motif_min_repeats_4mer": 3,
            },
            "search_defaults": {
                "bowtie2": {"alignment_mode": "end-to-end", "sensitivity_preset": "very-sensitive", "no_unaligned": True},
                "blast_short": {"task": "blastn-short", "dust": "no", "soft_masking": "false",
                                "perc_identity": 85.0, "qcov_hsp_perc": 100.0, "max_qualifying_loci": 1, "outfmt": BLAST_OUTFMT},
            },
            "primer3": {
                "tm_min": 58.0,
                "tm_pref": 60.0,
                "tm_max": 64.0,
                "gc_min": 40.0,
                "gc_max": 65.0,
            },
            "scoring": {
                "tm_quality_weight": 1.0,
                "primer3_quality_weight": 1.0,
                "repeat_quality_weight": 1.0,
                "structure_quality_weight": 1.0,
                "primer3_penalty_reference_max": 150.0,
            },
        }
    }


class A2F1F4ReconciliationFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not installed in this Python environment")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_explicit_empty_results_run_does_not_fallback_to_auto_run(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        import split_probe_designer.ui.tabs.results_tab as results_tab_module

        with tempfile.TemporaryDirectory(prefix="spd_f1_results_") as tmp_dir:
            history_db = Path(tmp_dir) / "history.sqlite3"
            history_db.write_text("", encoding="utf-8")
            tab = ResultsTab()
            tab._history_db_path = str(history_db)
            tab._explicit_history_db_path = str(history_db)
            tab._run_id_edit.setText("requested-empty")
            tab._read_primer3_rows = lambda _history, run_id: [{"candidate_id": run_id}]
            tab._read_display_subset_index = lambda _history, _run_id: {}
            tab._read_single_structure_map = lambda _history, _run_id: {}
            tab._read_target_sequence_map = lambda _history, _run_id: {}
            tab._read_candidate_scores = lambda _history, _run_id: ({}, False)
            tab._read_run_context_payload = lambda _history, _run_id: {}
            tab._resolve_auto_run_id = lambda: "auto-with-rows"

            def fake_prepare(primer3_rows, *_args):
                run_id = str(primer3_rows[0]["candidate_id"])
                if run_id == "auto-with-rows":
                    return [{"candidate_id": "auto-cand"}], {"display_count": 1}
                return [], {"display_count": 0}

            tab._prepare_unified_rows = fake_prepare
            old_list = results_tab_module.list_run_target_annotations
            results_tab_module.list_run_target_annotations = lambda _history, run_id: []
            try:
                tab.refresh_results()
            finally:
                results_tab_module.list_run_target_annotations = old_list

            self.assertEqual(tab._run_id, "requested-empty")
            self.assertEqual(tab._run_id_edit.text(), "requested-empty")
            self.assertEqual(tab._rows, [])
            self.assertIn("run_id=requested-empty", tab._summary_label.text())

    def test_gc_default_is_40_percent_in_current_dialog_path(self) -> None:
        from split_probe_designer.db.asset_db import get_default_design_parameter_sections
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        self.assertEqual(get_default_design_parameter_sections()["primer3"]["gc_min"], 40.0)
        with tempfile.TemporaryDirectory(prefix="spd_f2_gc_") as tmp_dir:
            dialog = DesignParametersDialog(db_path=Path(tmp_dir) / "assets.sqlite3")
            dialog._apply_sections({"sweep": {}, "search": {}, "primer3": {}, "scoring": {}})
            sections = dialog._collect_sections()
            self.assertEqual(sections["primer3"]["gc_min"], 40.0)

    def test_run_context_preflight_rejects_missing_primer3_section(self) -> None:
        from split_probe_designer.jobs.design_run_stub import _validate_run_context_preflight

        run_context = _complete_run_context()
        del run_context["design_defaults_snapshot"]["primer3"]
        with self.assertRaisesRegex(ValueError, "primer3"):
            _validate_run_context_preflight(run_context)

    def test_primer3_arm_length_preflight_and_dialog_cap(self) -> None:
        from split_probe_designer.jobs.design_run_stub import _validate_run_context_preflight
        from split_probe_designer.ui.dialogs.design_parameters_dialog import (
            DesignParametersDialog,
            PRIMER3_MAX_ARM_LENGTH_NT,
        )

        _validate_run_context_preflight(_complete_run_context(half_len_max_nt=36))
        with self.assertRaisesRegex(ValueError, "Primer3 supports"):
            _validate_run_context_preflight(_complete_run_context(half_len_max_nt=37))

        with tempfile.TemporaryDirectory(prefix="spd_f4_arm_") as tmp_dir:
            dialog = DesignParametersDialog(db_path=Path(tmp_dir) / "assets.sqlite3")
            self.assertEqual(dialog.half_len_min.maximum(), PRIMER3_MAX_ARM_LENGTH_NT)
            self.assertEqual(dialog.half_len_max.maximum(), PRIMER3_MAX_ARM_LENGTH_NT)


if __name__ == "__main__":
    unittest.main()
