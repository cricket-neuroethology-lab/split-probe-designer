from __future__ import annotations

import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.jobs.design_run_stub import (
    _build_candidate_primer3_rows,
    _is_valid_primer3_metric,
)


# ---------------------------------------------------------------------------
# Primer3 sentinel rejection / normal values unaffected (P314A0)
# ---------------------------------------------------------------------------
class Primer3SentinelValidationTests(unittest.TestCase):
    def test_sentinel_value_rejected(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(-1.7976931348623157e+308))

    def test_nan_and_inf_rejected(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(float("nan")))
        self.assertFalse(_is_valid_primer3_metric(float("inf")))
        self.assertFalse(_is_valid_primer3_metric(float("-inf")))

    def test_none_rejected(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(None))

    def test_normal_thermodynamic_values_accepted(self) -> None:
        # Real observed range from the P314A audit was 0-~250.
        for value in (0.0, 35.42, 71.51, 209.53, 248.78):
            self.assertTrue(_is_valid_primer3_metric(value), value)

    def test_build_candidate_primer3_rows_marks_sentinel_row_invalid(self) -> None:
        """End-to-end through _build_candidate_primer3_rows: a candidate
        whose Primer3 output contains a sentinel SELF_END_TH (the exact
        real-world pattern found in the P314A audit -- present in 13% of
        132 real runs) must be marked eval_status='invalid_primer3_metric',
        primer3_metrics_valid=False, and never contribute to primer3_penalty.
        """
        import unittest.mock as mock

        candidate_eval_rows = [
            {
                "candidate_id": "C1", "target_id": "T001", "anchor_id": "A1",
                "blast_screen_pass": 1,
            },
            {
                "candidate_id": "C2", "target_id": "T001", "anchor_id": "A2",
                "blast_screen_pass": 1,
            },
        ]
        child_rows = [
            {"candidate_id": "C1", "left_seq": "ACGTACGTACGTACGTACGT", "right_seq": "ACGTACGTACGTACGTACGT"},
            {"candidate_id": "C2", "left_seq": "ACGTACGTACGTACGTACGT", "right_seq": "ACGTACGTACGTACGTACGT"},
        ]
        run_context = {"design_defaults_snapshot": {}}

        fake_primer3_results = {
            "BASE::C1": {
                "PRIMER_LEFT_0_TM": "60.0", "PRIMER_RIGHT_0_TM": "60.0",
                "PRIMER_LEFT_0_SELF_ANY_TH": "0.0", "PRIMER_LEFT_0_SELF_END_TH": "0.0",
                "PRIMER_LEFT_0_HAIRPIN_TH": "0.0", "PRIMER_RIGHT_0_SELF_ANY_TH": "50.31",
                # The exact real-world sentinel value found in the audit.
                "PRIMER_RIGHT_0_SELF_END_TH": "-1.7976931348623157e+308",
                "PRIMER_RIGHT_0_HAIRPIN_TH": "53.57",
                "PRIMER_PAIR_0_COMPL_ANY_TH": "6.71", "PRIMER_PAIR_0_COMPL_END_TH": "9.47",
            },
            "BASE::C2": {
                "PRIMER_LEFT_0_TM": "60.0", "PRIMER_RIGHT_0_TM": "60.0",
                "PRIMER_LEFT_0_SELF_ANY_TH": "0.0", "PRIMER_LEFT_0_SELF_END_TH": "0.0",
                "PRIMER_LEFT_0_HAIRPIN_TH": "35.26", "PRIMER_RIGHT_0_SELF_ANY_TH": "0.0",
                "PRIMER_RIGHT_0_SELF_END_TH": "0.0",
                "PRIMER_RIGHT_0_HAIRPIN_TH": "33.61",
                "PRIMER_PAIR_0_COMPL_ANY_TH": "0.0", "PRIMER_PAIR_0_COMPL_END_TH": "0.0",
            },
        }

        with mock.patch(
            "split_probe_designer.jobs.design_run_stub._resolve_primer3_core_executable",
            return_value="/usr/bin/true",
        ), mock.patch(
            "split_probe_designer.jobs.design_run_stub._run_primer3_boulder_records",
            return_value=fake_primer3_results,
        ), mock.patch(
            "split_probe_designer.jobs.design_run_stub._selected_adaptor_sequences_for_primer3",
            return_value={"adaptor_5p_sequence": "", "adaptor_3p_sequence": "", "adaptor_5p_id": "", "adaptor_3p_id": ""},
        ):
            rows, summary = _build_candidate_primer3_rows(
                run_context=run_context,
                child_rows=child_rows,
                candidate_eval_rows=candidate_eval_rows,
                emit=lambda _msg: None,
            )

        by_id = {row["candidate_id"]: row for row in rows}
        self.assertEqual(by_id["C1"]["eval_status"], "invalid_primer3_metric")
        self.assertFalse(by_id["C1"]["primer3_metrics_valid"])
        self.assertEqual(by_id["C1"]["primer3_penalty"], 0.0)

        self.assertEqual(by_id["C2"]["eval_status"], "completed")
        self.assertTrue(by_id["C2"]["primer3_metrics_valid"])
        self.assertGreater(by_id["C2"]["primer3_penalty"], 0.0)

        self.assertEqual(summary["invalid_primer3_metric_count"], 1)


# ---------------------------------------------------------------------------
# Structure engine status contract: not_requested / completed / engine_failed
# ---------------------------------------------------------------------------
class StructureEngineStatusContractTests(unittest.TestCase):
    """[P314D] Exercises the three-way status contract at the level closest
    to main()'s actual full-probe QC loop logic: given a set of strand
    evaluation outcomes, the resulting structure_status must be exactly one
    of not_requested/completed/engine_failed, and structure_adjusted_score
    must be populated if and only if structure_status=='completed'.
    """

    def _simulate_stage2(self, strand_outcomes: list[tuple[str, bool]]):
        """strand_outcomes: list of (strand_name, succeeded). Mirrors the
        exact branching added to main()'s full-probe QC loop in P314D.
        """
        strand_score_raws: list[float] = []
        strand_any_failure = False
        expected_strand_count = len(strand_outcomes)
        for _name, succeeded in strand_outcomes:
            if succeeded:
                strand_score_raws.append(1.0)
            else:
                strand_any_failure = True

        if expected_strand_count == 0:
            return "not_requested", None
        if strand_any_failure or len(strand_score_raws) < expected_strand_count:
            return "engine_failed", None
        return "completed", sum(strand_score_raws) / len(strand_score_raws)

    def test_no_strands_expected_is_not_requested(self) -> None:
        status, score = self._simulate_stage2([])
        self.assertEqual(status, "not_requested")
        self.assertIsNone(score)

    def test_both_strands_succeed_is_completed(self) -> None:
        status, score = self._simulate_stage2([("P1", True), ("P2", True)])
        self.assertEqual(status, "completed")
        self.assertIsNotNone(score)

    def test_one_strand_fails_is_engine_failed_not_partial_success(self) -> None:
        status, score = self._simulate_stage2([("P1", True), ("P2", False)])
        self.assertEqual(status, "engine_failed")
        self.assertIsNone(score)

    def test_both_strands_fail_is_engine_failed(self) -> None:
        status, score = self._simulate_stage2([("P1", False), ("P2", False)])
        self.assertEqual(status, "engine_failed")
        self.assertIsNone(score)


# ---------------------------------------------------------------------------
# Legacy run compatibility / new+legacy coexistence (P314C)
# ---------------------------------------------------------------------------
class LegacyRunResultsCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not installed in this Python environment")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _legacy_primer3_rows(self) -> list[dict]:
        return [
            {"candidate_id": "L1", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "primer3_penalty": 30.0,
             "left_start_1based": 1, "left_end_1based": 20, "right_start_1based": 25, "right_end_1based": 44},
            {"candidate_id": "L2", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "primer3_penalty": 10.0,
             "left_start_1based": 100, "left_end_1based": 120, "right_start_1based": 125, "right_end_1based": 144},
        ]

    def _legacy_subset_index(self) -> dict:
        return {
            "L1": {"selection_reason": "legacy", "tile_start_1based": 1, "tile_end_1based": 44, "rank_index": 1},
            "L2": {"selection_reason": "legacy", "tile_start_1based": 100, "tile_end_1based": 144, "rank_index": 2},
        }

    def _results_tab_for_unified_rows(self):
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        return ResultsTab.__new__(ResultsTab)

    def test_legacy_run_without_candidate_score_table_still_shows_candidates(self) -> None:
        """[P314C] The confirmed regression: before this fix, a run with no
        candidate_score table (candidate_scores={}, table_exists=False)
        made _prepare_unified_rows exclude every row, showing 0 candidates
        for any pre-P313 run. It must instead fall back to the legacy
        primer3_penalty-ordered path.
        """
        tab = self._results_tab_for_unified_rows()

        ranked, stats = tab._prepare_unified_rows(
            self._legacy_primer3_rows(),
            self._legacy_subset_index(),
            {},
            candidate_scores={},
            candidate_score_table_exists=False,
        )

        self.assertEqual(len(ranked), 2)
        self.assertTrue(stats["is_legacy_run"])
        # C2-FIX: valid persisted display_candidate_subset.rank_index is the
        # historical final display rank. It must not be recomputed from
        # primer3_penalty or weighted_score_v1.
        self.assertEqual([r["candidate_id"] for r in ranked], ["L1", "L2"])
        self.assertEqual(stats["rank_order_source"], "display_candidate_subset.rank_index")
        for row in ranked:
            self.assertTrue(row["is_legacy_score"])
            self.assertEqual(row["selection_score_display"], "Legacy")
            self.assertIsNone(row["selection_score"])

    def test_legacy_run_duplicate_rank_index_falls_back_to_primer3_penalty(self) -> None:
        tab = self._results_tab_for_unified_rows()

        subset_index = self._legacy_subset_index()
        subset_index["L2"] = dict(subset_index["L2"], rank_index=1)
        ranked, stats = tab._prepare_unified_rows(
            self._legacy_primer3_rows(),
            subset_index,
            {},
            candidate_scores={},
            candidate_score_table_exists=False,
        )

        self.assertEqual([r["candidate_id"] for r in ranked], ["L2", "L1"])
        self.assertEqual(stats["rank_order_source"], "legacy_primer3_penalty_fallback")

    def test_legacy_run_missing_rank_index_falls_back_to_primer3_penalty(self) -> None:
        tab = self._results_tab_for_unified_rows()

        subset_index = self._legacy_subset_index()
        subset_index["L1"] = dict(subset_index["L1"], rank_index=None)
        ranked, stats = tab._prepare_unified_rows(
            self._legacy_primer3_rows(),
            subset_index,
            {},
            candidate_scores={},
            candidate_score_table_exists=False,
        )

        self.assertEqual([r["candidate_id"] for r in ranked], ["L2", "L1"])
        self.assertEqual(stats["rank_order_source"], "legacy_primer3_penalty_fallback")

    def test_legacy_run_gapped_rank_index_falls_back_to_primer3_penalty(self) -> None:
        tab = self._results_tab_for_unified_rows()

        subset_index = self._legacy_subset_index()
        subset_index["L2"] = dict(subset_index["L2"], rank_index=3)
        ranked, stats = tab._prepare_unified_rows(
            self._legacy_primer3_rows(),
            subset_index,
            {},
            candidate_scores={},
            candidate_score_table_exists=False,
        )

        self.assertEqual([r["candidate_id"] for r in ranked], ["L2", "L1"])
        self.assertEqual(stats["rank_order_source"], "legacy_primer3_penalty_fallback")

    def test_new_run_with_candidate_score_uses_weighted_score_v1_path(self) -> None:
        tab = self._results_tab_for_unified_rows()

        primer3_rows = [
            {"candidate_id": "N1", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "primer3_penalty": 30.0,
             "left_start_1based": 1, "left_end_1based": 20, "right_start_1based": 25, "right_end_1based": 44},
        ]
        subset_index = {
            "N1": {"selection_reason": "x", "tile_start_1based": 1, "tile_end_1based": 44, "rank_index": 1},
        }
        candidate_scores = {
            "N1": {
                "eligible_for_ranking": 1, "selection_score": 77.0,
                "tm_component_score": 0.7, "primer3_component_score": 0.8,
                "repeat_component_score": 0.8, "structure_component_score": None,
                "structure_adjusted_score": None, "structure_status": "not_requested",
                "component_weights": {}, "score_contract_version": "weighted_score_v1",
            }
        }

        ranked, stats = tab._prepare_unified_rows(
            primer3_rows, subset_index, {}, candidate_scores, candidate_score_table_exists=True
        )
        self.assertEqual(len(ranked), 1)
        self.assertFalse(stats["is_legacy_run"])
        self.assertFalse(ranked[0]["is_legacy_score"])
        self.assertEqual(ranked[0]["selection_score_display"], "77.00")
        self.assertEqual(stats["rank_order_source"], "display_candidate_subset.rank_index")

    def test_modern_run_preserves_saved_subset_rank_index(self) -> None:
        tab = self._results_tab_for_unified_rows()

        primer3_rows = [
            {"candidate_id": "N1", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "primer3_penalty": 30.0,
             "left_start_1based": 1, "left_end_1based": 20, "right_start_1based": 25, "right_end_1based": 44},
            {"candidate_id": "N2", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "primer3_penalty": 10.0,
             "left_start_1based": 100, "left_end_1based": 120, "right_start_1based": 125, "right_end_1based": 144},
        ]
        subset_index = {
            "N1": {"selection_reason": "x", "tile_start_1based": 1, "tile_end_1based": 44, "rank_index": 2},
            "N2": {"selection_reason": "x", "tile_start_1based": 100, "tile_end_1based": 144, "rank_index": 1},
        }
        candidate_scores = {
            "N1": {
                "eligible_for_ranking": 1, "selection_score": 99.0,
                "tm_component_score": 1.0, "primer3_component_score": 1.0,
                "repeat_component_score": 1.0, "structure_component_score": None,
                "structure_adjusted_score": None, "structure_status": "not_requested",
                "component_weights": {}, "score_contract_version": "weighted_score_v1",
            },
            "N2": {
                "eligible_for_ranking": 1, "selection_score": 77.0,
                "tm_component_score": 1.0, "primer3_component_score": 1.0,
                "repeat_component_score": 1.0, "structure_component_score": None,
                "structure_adjusted_score": None, "structure_status": "not_requested",
                "component_weights": {}, "score_contract_version": "weighted_score_v1",
            },
        }

        ranked, stats = tab._prepare_unified_rows(
            primer3_rows, subset_index, {}, candidate_scores, candidate_score_table_exists=True
        )

        self.assertEqual([r["candidate_id"] for r in ranked], ["N2", "N1"])
        self.assertEqual(stats["rank_order_source"], "display_candidate_subset.rank_index")

    def test_legacy_and_new_run_coexist_across_separate_loads(self) -> None:
        """A single ResultsTab instance loading a legacy run and then a new
        run (as a user switching between Saved Results entries would) must
        produce independently correct results for each -- no cross-run
        state leakage.
        """
        tab = self._results_tab_for_unified_rows()

        legacy_ranked, legacy_stats = tab._prepare_unified_rows(
            self._legacy_primer3_rows(), self._legacy_subset_index(), {},
            candidate_scores={}, candidate_score_table_exists=False,
        )
        new_primer3_rows = [
            {"candidate_id": "N1", "target_id": "T2", "target_name": "t2", "eval_status": "completed",
             "primer3_penalty": 5.0,
             "left_start_1based": 1, "left_end_1based": 20, "right_start_1based": 25, "right_end_1based": 44},
        ]
        new_subset_index = {
            "N1": {"selection_reason": "x", "tile_start_1based": 1, "tile_end_1based": 44, "rank_index": 1},
        }
        new_scores = {
            "N1": {
                "eligible_for_ranking": 1, "selection_score": 95.0,
                "tm_component_score": 1.0, "primer3_component_score": 1.0,
                "repeat_component_score": 1.0, "structure_component_score": None,
                "structure_adjusted_score": None, "structure_status": "not_requested",
                "component_weights": {}, "score_contract_version": "weighted_score_v1",
            }
        }
        new_ranked, new_stats = tab._prepare_unified_rows(
            new_primer3_rows, new_subset_index, {}, new_scores, candidate_score_table_exists=True
        )

        self.assertTrue(legacy_stats["is_legacy_run"])
        self.assertTrue(legacy_ranked[0]["is_legacy_score"])
        self.assertFalse(new_stats["is_legacy_run"])
        self.assertFalse(new_ranked[0]["is_legacy_score"])
        self.assertEqual(new_ranked[0]["selection_score_display"], "95.00")


if __name__ == "__main__":
    unittest.main()
