from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.jobs.design_run_stub import (
    _exclude_design_intervals_by_target,
    _generate_split_probe_candidates,
    _overlaps_any_interval,
)


def _loose_candidate_generation_config() -> dict[str, object]:
    """Disable every 'cheap' sequence filter so pass/fail is driven only by
    the annotation-exclusion check under test, not by GC/homopolymer/etc.
    """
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


def _run_context(target_annotations: list[dict[str, object]]) -> dict[str, object]:
    return {
        "design_defaults_snapshot": {
            "candidate_generation": _loose_candidate_generation_config(),
        },
        "target_annotations": target_annotations,
    }


class OverlapHelperTests(unittest.TestCase):
    def test_overlaps_any_interval_detects_partial_and_full_overlap(self) -> None:
        intervals = [(50, 55)]
        self.assertTrue(_overlaps_any_interval(intervals, 16, 52))
        self.assertTrue(_overlaps_any_interval(intervals, 51, 87))
        self.assertTrue(_overlaps_any_interval(intervals, 50, 55))

    def test_overlaps_any_interval_false_when_adjacent_but_not_touching(self) -> None:
        intervals = [(50, 55)]
        self.assertFalse(_overlaps_any_interval(intervals, 1, 37))
        self.assertFalse(_overlaps_any_interval(intervals, 56, 92))

    def test_overlaps_any_interval_empty_list_is_false(self) -> None:
        self.assertFalse(_overlaps_any_interval([], 1, 100))

    def test_exclude_design_intervals_by_target_filters_flag_and_target(self) -> None:
        run_context = {
            "target_annotations": [
                {"target_id": "T001", "start_1based": 10, "end_1based": 20, "exclude_design": True},
                {"target_id": "T001", "start_1based": 30, "end_1based": 40, "exclude_design": False},
                {"target_id": "T002", "start_1based": 5, "end_1based": 8, "exclude_design": True},
            ]
        }
        result = _exclude_design_intervals_by_target(run_context)
        self.assertEqual(result, {"T001": [(10, 20)], "T002": [(5, 8)]})

    def test_exclude_design_intervals_by_target_handles_missing_key(self) -> None:
        self.assertEqual(_exclude_design_intervals_by_target({}), {})


class GenerateSplitProbeCandidatesAnnotationExclusionTests(unittest.TestCase):
    def _run(self, target_annotations: list[dict[str, object]]) -> tuple[dict[str, object], str]:
        sequence = "ACGT" * 25  # 100 nt, canonical-only, no ambiguous bases
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            targets_fasta = tmp_path / "targets.fasta"
            targets_fasta.write_text(f">T001 target one\n{sequence}\n", encoding="utf-8")

            result = _generate_split_probe_candidates(
                targets_fasta=targets_fasta,
                run_context=_run_context(target_annotations),
                anchor_groups_path=tmp_path / "anchor_groups.tsv",
                child_candidates_path=tmp_path / "child_candidates.tsv",
                candidates_fasta_path=tmp_path / "candidates.fasta",
                candidate_summary_path=tmp_path / "candidate_summary.json",
            )
            fasta_text = (tmp_path / "candidates.fasta").read_text(encoding="utf-8")
            return result, fasta_text

    def test_no_annotations_all_candidates_pass(self) -> None:
        result, fasta_text = self._run([])

        child_rows = result["child_rows"]
        self.assertEqual(len(child_rows), 13)
        for row in child_rows:
            self.assertEqual(row["pass_pair"], 1)
            self.assertEqual(row["reject_reason"], "")
            self.assertIn(f"{row['candidate_id']}__L", fasta_text)
            self.assertIn(f"{row['candidate_id']}__R", fasta_text)

        self.assertEqual(result["summary"]["annotation_exclusion_reject_count"], 0)

    def test_excluded_region_rejects_overlapping_candidates_only(self) -> None:
        result, fasta_text = self._run(
            [
                {
                    "target_id": "T001",
                    "annotation_type": "custom",
                    "start_1based": 50,
                    "end_1based": 55,
                    "label": "exclusion zone",
                    "exclude_design": True,
                }
            ]
        )

        child_rows = {row["candidate_id"]: row for row in result["child_rows"]}
        self.assertEqual(len(child_rows), 13)

        expected_excluded_gap_starts = {33, 38, 43, 48, 53, 58, 63, 68}
        excluded_count = 0
        for row in child_rows.values():
            gap_start_0based = int(row["gap_start_1based"]) - 1
            candidate_id = str(row["candidate_id"])
            if gap_start_0based in expected_excluded_gap_starts:
                excluded_count += 1
                self.assertEqual(row["pass_pair"], 0, candidate_id)
                self.assertEqual(row["reject_reason"], "excluded_annotation", candidate_id)
                self.assertNotIn(f"{candidate_id}__L", fasta_text)
                self.assertNotIn(f"{candidate_id}__R", fasta_text)
            else:
                self.assertEqual(row["pass_pair"], 1, candidate_id)
                self.assertEqual(row["reject_reason"], "", candidate_id)
                self.assertIn(f"{candidate_id}__L", fasta_text)
                self.assertIn(f"{candidate_id}__R", fasta_text)

        self.assertEqual(excluded_count, 8)
        self.assertEqual(result["summary"]["annotation_exclusion_reject_count"], 8)
        self.assertEqual(
            result["summary"]["pass_pair_candidate_count"],
            13 - 8,
        )

    def test_exclude_design_false_annotation_does_not_reject(self) -> None:
        result, fasta_text = self._run(
            [
                {
                    "target_id": "T001",
                    "annotation_type": "custom",
                    "start_1based": 1,
                    "end_1based": 100,
                    "label": "informational only",
                    "exclude_design": False,
                }
            ]
        )
        for row in result["child_rows"]:
            self.assertEqual(row["pass_pair"], 1)
            self.assertEqual(row["reject_reason"], "")
        self.assertEqual(result["summary"]["annotation_exclusion_reject_count"], 0)

    def test_annotation_for_different_target_is_ignored(self) -> None:
        result, _fasta_text = self._run(
            [
                {
                    "target_id": "T999_UNRELATED",
                    "annotation_type": "custom",
                    "start_1based": 1,
                    "end_1based": 100,
                    "label": "wrong target",
                    "exclude_design": True,
                }
            ]
        )
        for row in result["child_rows"]:
            self.assertEqual(row["pass_pair"], 1)
        self.assertEqual(result["summary"]["annotation_exclusion_reject_count"], 0)


if __name__ == "__main__":
    unittest.main()
