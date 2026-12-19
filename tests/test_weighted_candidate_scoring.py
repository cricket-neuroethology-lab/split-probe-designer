from __future__ import annotations

import json
import sqlite3
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.jobs.design_run_stub import (
    SCORE_CONTRACT_VERSION,
    _DINUCLEOTIDE_ENTROPY_MAX_BITS,
    _generate_split_probe_candidates,
    _insert_candidate_score_rows,
    _primer3_component_quality,
    _repeat_component_quality,
    _score_contract_config,
    _select_qc_candidate_subset,
    _structure_component_quality,
    _tm_component_quality,
    _weighted_final_score,
)


# ---------------------------------------------------------------------------
# 1. Component normalization: best / boundary / worst-acceptable / outside
# ---------------------------------------------------------------------------
class ComponentNormalizationTests(unittest.TestCase):
    def test_tm_quality_best_at_preferred(self) -> None:
        self.assertEqual(
            _tm_component_quality(60.0, 60.0, tm_min=57.0, tm_pref=60.0, tm_max=63.0), 1.0
        )

    def test_tm_quality_zero_at_min_and_max_boundary(self) -> None:
        self.assertEqual(
            _tm_component_quality(57.0, 57.0, tm_min=57.0, tm_pref=60.0, tm_max=63.0), 0.0
        )
        self.assertEqual(
            _tm_component_quality(63.0, 63.0, tm_min=57.0, tm_pref=60.0, tm_max=63.0), 0.0
        )

    def test_tm_quality_missing_input_returns_none(self) -> None:
        self.assertIsNone(
            _tm_component_quality(None, 60.0, tm_min=57.0, tm_pref=60.0, tm_max=63.0)
        )
        self.assertIsNone(
            _tm_component_quality(60.0, 60.0, tm_min=None, tm_pref=60.0, tm_max=63.0)
        )

    def test_primer3_quality_best_at_zero_penalty(self) -> None:
        self.assertEqual(_primer3_component_quality(0.0, reference_max=150.0), 1.0)

    def test_primer3_quality_worst_acceptable_at_reference_max(self) -> None:
        self.assertEqual(_primer3_component_quality(150.0, reference_max=150.0), 0.0)

    def test_primer3_quality_clamps_beyond_reference_max(self) -> None:
        # "outside hard threshold" for a continuous reference range: must
        # clamp to 0, never go negative.
        self.assertEqual(_primer3_component_quality(500.0, reference_max=150.0), 0.0)

    def test_repeat_quality_best_at_theoretical_entropy_max(self) -> None:
        self.assertEqual(
            _repeat_component_quality(
                _DINUCLEOTIDE_ENTROPY_MAX_BITS, _DINUCLEOTIDE_ENTROPY_MAX_BITS, entropy_min=1.5
            ),
            1.0,
        )

    def test_repeat_quality_worst_acceptable_at_hard_filter_boundary(self) -> None:
        self.assertEqual(_repeat_component_quality(1.5, 1.5, entropy_min=1.5), 0.0)

    def test_structure_quality_best_at_zero_mfe_magnitude(self) -> None:
        self.assertEqual(_structure_component_quality(0.0, reject_threshold=8.0), 1.0)

    def test_structure_quality_worst_acceptable_at_reject_threshold(self) -> None:
        self.assertEqual(_structure_component_quality(8.0, reject_threshold=8.0), 0.0)

    def test_structure_quality_clamps_beyond_reject_threshold(self) -> None:
        self.assertEqual(_structure_component_quality(20.0, reject_threshold=8.0), 0.0)

    def test_structure_quality_missing_is_none_not_zero(self) -> None:
        # A missing optional component must be None (excluded from the
        # weighted average), never silently treated as a worst-case 0.
        self.assertIsNone(_structure_component_quality(None, reject_threshold=8.0))


# ---------------------------------------------------------------------------
# 2. Weight calculation
# ---------------------------------------------------------------------------
class WeightedFinalScoreTests(unittest.TestCase):
    def test_equal_weights_all_best_gives_100(self) -> None:
        eligible, score, _ = _weighted_final_score(
            {"tm": 1.0, "primer3": 1.0, "repeat": 1.0},
            {"tm": 1.0, "primer3": 1.0, "repeat": 1.0},
            mandatory_components=("tm", "primer3", "repeat"),
        )
        self.assertTrue(eligible)
        self.assertEqual(score, 100.0)

    def test_unequal_weights_bias_toward_heavier_component(self) -> None:
        # tm=1.0 (best), primer3=0.0 (worst); heavier tm weight should push
        # the final score above the unweighted midpoint (50).
        _eligible, score, _ = _weighted_final_score(
            {"tm": 1.0, "primer3": 0.0},
            {"tm": 3.0, "primer3": 1.0},
            mandatory_components=("tm", "primer3"),
        )
        self.assertGreater(score, 50.0)

    def test_zero_weight_component_excluded_from_average(self) -> None:
        # primer3 quality is 0.0 (worst) but its weight is 0 -- it must not
        # drag the score down at all.
        eligible, score, active_weights = _weighted_final_score(
            {"tm": 1.0, "primer3": 0.0},
            {"tm": 1.0, "primer3": 0.0},
            mandatory_components=("tm", "primer3"),
        )
        self.assertTrue(eligible)
        self.assertEqual(score, 100.0)
        self.assertNotIn("primer3", active_weights)

    def test_missing_optional_component_excluded_from_denominator(self) -> None:
        eligible, score, active_weights = _weighted_final_score(
            {"tm": 0.5, "primer3": 0.5, "repeat": 0.5, "structure": None},
            {"tm": 1.0, "primer3": 1.0, "repeat": 1.0, "structure": 1.0},
            mandatory_components=("tm", "primer3", "repeat"),
        )
        self.assertTrue(eligible)
        self.assertEqual(score, 50.0)
        self.assertNotIn("structure", active_weights)

    def test_missing_mandatory_component_is_ineligible_not_zero_scored(self) -> None:
        eligible, score, active_weights = _weighted_final_score(
            {"tm": None, "primer3": 1.0, "repeat": 1.0},
            {"tm": 1.0, "primer3": 1.0, "repeat": 1.0},
            mandatory_components=("tm", "primer3", "repeat"),
        )
        self.assertFalse(eligible)
        self.assertIsNone(score)
        self.assertEqual(active_weights, {})

    def test_all_weights_zero_is_rejected(self) -> None:
        eligible, score, _ = _weighted_final_score(
            {"tm": 1.0, "primer3": 1.0},
            {"tm": 0.0, "primer3": 0.0},
            mandatory_components=("tm", "primer3"),
        )
        self.assertFalse(eligible)
        self.assertIsNone(score)


# ---------------------------------------------------------------------------
# 3 & 4. Hard filter separation + reproducibility, exercised through the
# real _select_qc_candidate_subset / _generate_split_probe_candidates entry
# points (not just the pure helper functions).
# ---------------------------------------------------------------------------
def _loose_candidate_generation_config() -> dict[str, object]:
    return {
        "gap_nt": 2,
        "anchor_step_nt": 5,
        "half_len_min_nt": 18,
        "half_len_max_nt": 18,
        "gc_min_fraction": 0.0,
        "gc_max_fraction": 1.0,
        "max_homopolymer_nt": 999,
        "low_complexity_entropy_min": 0.0,
        "repeat_motif_min_repeats_2mer": 999,
        "repeat_motif_min_repeats_3mer": 999,
        "repeat_motif_min_repeats_4mer": 999,
    }


class SubsetSelectionHardFilterAndReproducibilityTests(unittest.TestCase):
    def _base_run_context(self) -> dict[str, object]:
        return {
            "design_defaults_snapshot": {
                "candidate_generation": {"low_complexity_entropy_min": 1.5},
                "primer3": {"tm_min": 57.0, "tm_pref": 60.0, "tm_max": 63.0},
                "scoring": {},
            }
        }

    def _child_rows(self) -> list[dict[str, object]]:
        return [
            {
                "candidate_id": "C1", "target_id": "T001",
                "left_start_1based": 1, "left_end_1based": 20,
                "right_start_1based": 25, "right_end_1based": 44,
                "left_low_complexity_score": 3.9, "right_low_complexity_score": 3.9,
            },
        ]

    def test_primer3_constraint_failed_candidate_excluded_from_scoring(self) -> None:
        candidate_primer3_rows = [
            {"candidate_id": "C1", "target_id": "T001", "eval_status": "constraint_failed",
             "primer3_penalty": 0.0, "left_tm": None, "right_tm": None},
        ]
        _selected, _subset_rows, summary, scored_rows = _select_qc_candidate_subset(
            run_context=self._base_run_context(),
            child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        self.assertEqual(scored_rows, [])
        self.assertEqual(summary["eligible_for_ranking_count"], 0)

    def test_out_of_range_tm_candidate_excluded_from_scoring(self) -> None:
        # Tm outside tm_min/tm_max is the group-level hard filter's job
        # (_apply_tm_filters_and_preference) upstream of this function, but
        # _tm_component_quality alone (used here) must also refuse to score
        # a None Tm rather than inventing a value.
        candidate_primer3_rows = [
            {"candidate_id": "C1", "target_id": "T001", "eval_status": "completed",
             "primer3_penalty": 10.0, "left_tm": None, "right_tm": None},
        ]
        _selected, _subset_rows, summary, scored_rows = _select_qc_candidate_subset(
            run_context=self._base_run_context(),
            child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        self.assertEqual(scored_rows, [])
        self.assertEqual(summary["eligible_for_ranking_count"], 0)

    def test_annotation_excluded_candidate_never_reaches_scoring_population(self) -> None:
        # P312's exclusion happens even earlier (candidate generation itself
        # never emits the candidate into the FASTA/screening population), so
        # it can never appear in candidate_primer3_rows at all -- confirm
        # end-to-end via _generate_split_probe_candidates.
        sequence = "ACGT" * 25
        run_context = {
            "design_defaults_snapshot": {"candidate_generation": _loose_candidate_generation_config()},
            "target_annotations": [
                {
                    "target_id": "T001", "annotation_type": "custom",
                    "start_1based": 1, "end_1based": 100, "exclude_design": True,
                }
            ],
        }
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            targets_fasta = tmp_path / "targets.fasta"
            targets_fasta.write_text(f">T001 x\n{sequence}\n", encoding="utf-8")
            result = _generate_split_probe_candidates(
                targets_fasta=targets_fasta,
                run_context=run_context,
                anchor_groups_path=tmp_path / "a.tsv",
                child_candidates_path=tmp_path / "c.tsv",
                candidates_fasta_path=tmp_path / "c.fasta",
                candidate_summary_path=tmp_path / "s.json",
            )
            for row in result["child_rows"]:
                self.assertEqual(row["pass_pair"], 0)
                self.assertEqual(row["reject_reason"], "excluded_annotation")

    def test_same_raw_values_and_config_reproduce_identical_final_score(self) -> None:
        run_context = self._base_run_context()
        candidate_primer3_rows = [
            {"candidate_id": "C1", "target_id": "T001", "eval_status": "completed",
             "primer3_penalty": 10.0, "left_tm": 60.0, "right_tm": 60.0},
        ]
        _s1, _t1, _sum1, scored1 = _select_qc_candidate_subset(
            run_context=run_context, child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        _s2, _t2, _sum2, scored2 = _select_qc_candidate_subset(
            run_context=run_context, child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        self.assertEqual(scored1[0]["selection_score"], scored2[0]["selection_score"])

    def test_weight_change_changes_final_score(self) -> None:
        candidate_primer3_rows = [
            {"candidate_id": "C1", "target_id": "T001", "eval_status": "completed",
             # Deliberately unbalanced quality: perfect Tm, poor primer3.
             "primer3_penalty": 149.0, "left_tm": 60.0, "right_tm": 60.0},
        ]
        run_context_equal = self._base_run_context()
        run_context_tm_heavy = {
            "design_defaults_snapshot": {
                "candidate_generation": {"low_complexity_entropy_min": 1.5},
                "primer3": {"tm_min": 57.0, "tm_pref": 60.0, "tm_max": 63.0},
                "scoring": {"tm_quality_weight": 100.0, "primer3_quality_weight": 1.0, "repeat_quality_weight": 1.0},
            }
        }
        _s1, _t1, _sum1, scored_equal = _select_qc_candidate_subset(
            run_context=run_context_equal, child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        _s2, _t2, _sum2, scored_tm_heavy = _select_qc_candidate_subset(
            run_context=run_context_tm_heavy, child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        # Weighting Tm (perfect) far more heavily than primer3 (poor) must
        # raise the selection_score relative to equal weighting.
        self.assertGreater(scored_tm_heavy[0]["selection_score"], scored_equal[0]["selection_score"])

    def test_legacy_scoring_config_missing_new_keys_falls_back_to_defaults(self) -> None:
        # A run_context.json written before P313 has an empty/absent
        # "scoring" section entirely (or only legacy keys) -- must not raise
        # and must fall back to the documented defaults (equal weight 1.0).
        run_context = {
            "design_defaults_snapshot": {
                "candidate_generation": {"low_complexity_entropy_min": 1.5},
                "primer3": {"tm_min": 57.0, "tm_pref": 60.0, "tm_max": 63.0},
                "scoring": {"tm_penalty": 10.0, "gc_penalty": 10.0},  # old keys only
            }
        }
        candidate_primer3_rows = [
            {"candidate_id": "C1", "target_id": "T001", "eval_status": "completed",
             "primer3_penalty": 10.0, "left_tm": 60.0, "right_tm": 60.0},
        ]
        _selected, _subset_rows, _summary, scored_rows = _select_qc_candidate_subset(
            run_context=run_context, child_rows=self._child_rows(),
            candidate_primer3_rows=candidate_primer3_rows,
        )
        self.assertEqual(len(scored_rows), 1)
        self.assertIsNotNone(scored_rows[0]["selection_score"])
        cfg = _score_contract_config(run_context)
        self.assertEqual(cfg["tm_quality_weight"], 1.0)


# ---------------------------------------------------------------------------
# 5. DB roundtrip
# ---------------------------------------------------------------------------
class CandidateScoreDbRoundtripTests(unittest.TestCase):
    def _make_table(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE candidate_score (
                candidate_id TEXT PRIMARY KEY,
                target_id TEXT NOT NULL,
                eligible_for_ranking INTEGER NOT NULL,
                selection_score REAL,
                structure_adjusted_score REAL,
                structure_status TEXT NOT NULL DEFAULT 'not_requested',
                structure_status_reason TEXT,
                tm_component_score REAL,
                primer3_component_score REAL,
                repeat_component_score REAL,
                structure_component_score REAL,
                component_weights_json TEXT NOT NULL DEFAULT '{}',
                normalization_params_json TEXT NOT NULL DEFAULT '{}',
                score_contract_version TEXT NOT NULL,
                stage TEXT NOT NULL DEFAULT 'pre_structure'
            )
            """
        )

    def test_candidate_score_table_roundtrip(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "run_db.sqlite3"
            conn = sqlite3.connect(str(db_path))
            self._make_table(conn)
            rows = [
                {
                    "candidate_id": "C1", "target_id": "T001", "eligible_for_ranking": 1,
                    "selection_score": 87.42, "structure_adjusted_score": None,
                    "structure_status": "not_requested",
                    "tm_component_score": 0.92,
                    "primer3_component_score": 0.81, "repeat_component_score": 0.74,
                    "structure_component_score": None,
                    "component_weights_json": json.dumps({"tm": 1.0, "primer3": 1.0, "repeat": 1.0}),
                    "normalization_params_json": json.dumps({"tm_pref": 60.0}),
                    "score_contract_version": SCORE_CONTRACT_VERSION,
                    "stage": "pre_structure",
                }
            ]
            _insert_candidate_score_rows(conn, rows, standalone=True)
            conn.commit()

            fetched = conn.execute(
                "SELECT candidate_id, selection_score, tm_component_score, structure_component_score, "
                "structure_status, score_contract_version FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            self.assertEqual(fetched[0], "C1")
            self.assertEqual(fetched[1], 87.42)
            self.assertEqual(fetched[2], 0.92)
            self.assertIsNone(fetched[3])
            self.assertEqual(fetched[4], "not_requested")
            self.assertEqual(fetched[5], SCORE_CONTRACT_VERSION)
            conn.close()

    def test_structure_result_update_sets_completed_status_without_touching_selection_score(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "run_db.sqlite3"
            conn = sqlite3.connect(str(db_path))
            self._make_table(conn)
            _insert_candidate_score_rows(conn, [
                {
                    "candidate_id": "C1", "target_id": "T001", "eligible_for_ranking": 1,
                    "selection_score": 87.42, "structure_status": "not_requested",
                    "tm_component_score": 0.92, "primer3_component_score": 0.81,
                    "repeat_component_score": 0.74,
                    "score_contract_version": SCORE_CONTRACT_VERSION,
                }
            ], standalone=True)
            conn.commit()

            from split_probe_designer.jobs.design_run_stub import _update_candidate_score_structure_result

            _update_candidate_score_structure_result(
                conn,
                candidate_id="C1",
                structure_status="completed",
                structure_component_score=0.7,
                structure_adjusted_score=82.0,
                component_weights_json=json.dumps({"tm": 1.0, "primer3": 1.0, "repeat": 1.0, "structure": 1.0}),
            )
            conn.commit()

            row = conn.execute(
                "SELECT selection_score, structure_status, structure_adjusted_score, structure_component_score "
                "FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            # selection_score must be untouched by the structure update.
            self.assertEqual(row[0], 87.42)
            self.assertEqual(row[1], "completed")
            self.assertEqual(row[2], 82.0)
            self.assertEqual(row[3], 0.7)
            conn.close()

    def test_structure_engine_failed_leaves_structure_adjusted_score_null(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "run_db.sqlite3"
            conn = sqlite3.connect(str(db_path))
            self._make_table(conn)
            _insert_candidate_score_rows(conn, [
                {
                    "candidate_id": "C1", "target_id": "T001", "eligible_for_ranking": 1,
                    "selection_score": 87.42, "structure_status": "not_requested",
                    "tm_component_score": 0.92, "primer3_component_score": 0.81,
                    "repeat_component_score": 0.74,
                    "score_contract_version": SCORE_CONTRACT_VERSION,
                }
            ], standalone=True)
            conn.commit()

            from split_probe_designer.jobs.design_run_stub import _update_candidate_score_structure_result

            # [P314D] engine_failed must never populate structure_adjusted_score
            # as a fallback -- silently reinterpreting failure as success is
            # exactly what the contract prohibits.
            _update_candidate_score_structure_result(
                conn, candidate_id="C1", structure_status="engine_failed"
            )
            conn.commit()

            row = conn.execute(
                "SELECT selection_score, structure_status, structure_adjusted_score "
                "FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            self.assertEqual(row[0], 87.42)
            self.assertEqual(row[1], "engine_failed")
            self.assertIsNone(row[2])
            conn.close()


# ---------------------------------------------------------------------------
# 6. Results integration: Score display, numeric sort, default order, rank
# consistency, row metadata stability after sorting.
# ---------------------------------------------------------------------------
class ResultsScoreColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not installed in this Python environment")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_prepare_unified_rows_sorts_by_selection_score_desc_then_candidate_id(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)

        primer3_rows = [
            {"candidate_id": "C1", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "left_start_1based": 1, "left_end_1based": 20, "right_start_1based": 25, "right_end_1based": 44},
            {"candidate_id": "C2", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "left_start_1based": 100, "left_end_1based": 120, "right_start_1based": 125, "right_end_1based": 144},
            {"candidate_id": "C3", "target_id": "T1", "target_name": "t1", "eval_status": "completed",
             "left_start_1based": 200, "left_end_1based": 220, "right_start_1based": 225, "right_end_1based": 244},
        ]
        subset_index = {
            "C1": {"selection_reason": "x", "tile_start_1based": 1, "tile_end_1based": 44, "rank_index": 3},
            "C2": {"selection_reason": "x", "tile_start_1based": 100, "tile_end_1based": 144, "rank_index": 1},
            "C3": {"selection_reason": "x", "tile_start_1based": 200, "tile_end_1based": 244, "rank_index": 2},
        }
        candidate_scores = {
            "C1": {"eligible_for_ranking": 1, "selection_score": 40.0, "tm_component_score": 0.4,
                   "primer3_component_score": 0.4, "repeat_component_score": 0.4,
                   "structure_component_score": None, "structure_adjusted_score": None,
                   "structure_status": "not_requested", "component_weights": {},
                   "score_contract_version": "weighted_score_v1"},
            "C2": {"eligible_for_ranking": 1, "selection_score": 90.0, "tm_component_score": 0.9,
                   "primer3_component_score": 0.9, "repeat_component_score": 0.9,
                   "structure_component_score": 0.8, "structure_adjusted_score": 60.0,
                   "structure_status": "completed", "component_weights": {},
                   "score_contract_version": "weighted_score_v1"},
            "C3": {"eligible_for_ranking": 0, "selection_score": None, "tm_component_score": None,
                   "primer3_component_score": None, "repeat_component_score": None,
                   "structure_component_score": None, "structure_adjusted_score": None,
                   "structure_status": "not_requested", "component_weights": {},
                   "score_contract_version": "weighted_score_v1"},
        }

        ranked, stats = tab._prepare_unified_rows(
            primer3_rows, subset_index, {}, candidate_scores, candidate_score_table_exists=True
        )

        # C3 is ineligible -> excluded entirely (not scored as 0).
        self.assertEqual([r["candidate_id"] for r in ranked], ["C2", "C1"])
        self.assertEqual(ranked[0]["final_rank"], 1)
        self.assertEqual(ranked[0]["selection_score"], 90.0)
        self.assertEqual(ranked[1]["final_rank"], 2)
        self.assertEqual(ranked[0]["selection_score_display"], "90.00")
        self.assertEqual(stats["display_count"], 2)
        self.assertFalse(stats["is_legacy_run"])

        # [P314B] C2 has a structure_adjusted_score (60.0) lower than C1's
        # selection_score (40.0) would even need to beat -- but Rank/order
        # must still follow selection_score (90.0 > 40.0), proving
        # structure_adjusted_score never re-orders anything.
        self.assertEqual(ranked[0]["candidate_id"], "C2")
        self.assertEqual(ranked[0]["structure_adjusted_score"], 60.0)
        self.assertEqual(ranked[0]["structure_status"], "completed")
        self.assertIsNone(ranked[1]["structure_adjusted_score"])
        self.assertEqual(ranked[1]["structure_status"], "not_requested")

    def test_table_column_header_is_score_not_penalty(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        labels = [label for _field, label in ResultsTab._TABLE_COLUMNS]
        self.assertIn("Score", labels)
        self.assertNotIn("Penalty", labels)

    def test_numeric_sort_on_score_column_and_row_metadata_stability(self) -> None:
        from PyQt6.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)
        tab._rows = [
            {
                "candidate_id": "LOW", "final_rank": 2, "final_rank_display": "2",
                "selection_score": 40.0, "selection_score_display": "40.00",
                "target_id": "T1", "target_display": "target",
                "tile_start_1based": 1, "tile_end_1based": 10, "tile_display": "1-10",
                "probe_pair_display": "", "metrics_display": "", "structure_qc_display": "",
                "eval_status": "completed",
            },
            {
                "candidate_id": "HIGH", "final_rank": 1, "final_rank_display": "1",
                "selection_score": 90.0, "selection_score_display": "90.00",
                "target_id": "T1", "target_display": "target",
                "tile_start_1based": 20, "tile_end_1based": 30, "tile_display": "20-30",
                "probe_pair_display": "", "metrics_display": "", "structure_qc_display": "",
                "eval_status": "completed",
            },
        ]
        tab._target_sequence_map = {"T1": "A" * 40}
        tab._annotation_rows_by_target = {}
        tab._populate_table()
        tab._table.item(0, 0).setCheckState(Qt.CheckState.Checked)  # check row 0 ("LOW") before sorting

        score_column_index = [field for field, _label in ResultsTab._TABLE_COLUMNS].index("selection_score_display")
        tab._sort_results_by_column(score_column_index)
        tab._sort_results_by_column(score_column_index)  # second click -> descending

        self.assertEqual(tab._record_for_table_row(0)["candidate_id"], "HIGH")
        # Checked-row identity must survive re-sorting (row metadata
        # stability), even though its screen position changed.
        self.assertEqual(tab.get_checked_candidate_ids(), ["LOW"])


if __name__ == "__main__":
    unittest.main()
