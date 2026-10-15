from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.db.asset_db import create_design_parameter_preset
from split_probe_designer.jobs.design_run_stub import _completed_run_outcome
from split_probe_designer.ui.dialogs.design_parameters_dialog import (
    DesignParametersDialog,
    _has_preserved_legacy_preset_semantics,
)
from split_probe_designer.ui.tabs.results_tab import ResultsTab


class CompletedRunOutcomeTests(unittest.TestCase):
    def test_zero_selected_is_completed_but_explicitly_not_successful_selection(self):
        outcome = _completed_run_outcome(
            selected_count=0,
            requested_structure_engine="viennarna",
            full_probe_qc_status="engine_failed",
        )
        self.assertEqual(outcome["result_outcome"], "no_suitable_probes")
        self.assertEqual(outcome["structure_qc_outcome"], "not_run")
        self.assertEqual(outcome["structure_qc_outcome_reason"], "no_selected_candidates")
        notice = ResultsTab._format_result_outcome_notice(outcome)
        self.assertIn("no suitable probes", notice)
        self.assertIn("no probes were selected", notice)

    def test_selected_and_not_requested_outcomes_are_distinct(self):
        selected = _completed_run_outcome(
            selected_count=2,
            requested_structure_engine="none",
            full_probe_qc_status="skipped",
        )
        self.assertEqual(selected["result_outcome"], "selected_probes")
        self.assertEqual(selected["structure_qc_outcome"], "skipped")
        self.assertIn("explicitly skipped", ResultsTab._format_result_outcome_notice(selected))


class LegacyPresentationTests(unittest.TestCase):
    def test_preserved_legacy_payload_is_labeled_without_rewrite(self):
        payload = {
            "sweep": {"half_len_min": 9, "half_len_max": 13, "half_len_pref": 10},
            "search": {"max_hsps": 1},
            "primer3": {"adaptor_aware_quality": True},
        }
        before = repr(payload)
        self.assertTrue(_has_preserved_legacy_preset_semantics(payload))
        self.assertEqual(repr(payload), before)
        self.assertFalse(_has_preserved_legacy_preset_semantics({
            "sweep": {"half_len_min": 23, "half_len_max": 27},
            "search": {"max_qualifying_loci": 1},
            "primer3": {},
        }))

    def test_preserved_builtin_is_labeled_in_actual_preset_combo(self):
        from PyQt5.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "assets.sqlite3"
            create_design_parameter_preset(
                db_path,
                preset_id="default",
                preset_name="Default",
                sweep={
                    "probe_len_min": 18,
                    "half_len_min": 9,
                    "half_len_pref": 10,
                    "half_len_max": 13,
                },
                search={"max_hsps": 1},
                primer3={"adaptor_aware_quality": True},
            )
            dialog = DesignParametersDialog(db_path=db_path, preset_id="default")
            try:
                index = dialog.preset_combo.findData("default")
                self.assertGreaterEqual(index, 0)
                self.assertIn("Legacy settings preserved", dialog.preset_combo.itemText(index))
            finally:
                dialog.close()
                app.processEvents()

    def test_results_order_description_matches_saved_contract(self):
        self.assertEqual(
            ResultsTab._result_order_description({
                "is_legacy_run": True,
                "rank_order_source": "display_candidate_subset.rank_index",
            }),
            "displaying saved historical rank order",
        )
        self.assertEqual(
            ResultsTab._result_order_description({
                "is_legacy_run": True,
                "rank_order_source": "legacy_primer3_penalty_fallback",
            }),
            "displaying legacy Primer3-penalty order",
        )


if __name__ == "__main__":
    unittest.main()
