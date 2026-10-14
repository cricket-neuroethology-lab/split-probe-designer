from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker


class ExactBlastDeduplicationTests(unittest.TestCase):
    def test_exact_sequence_dedup_preserves_alias_mapping(self) -> None:
        records = [
            ("A__L__LEN4", "ACGT"),
            ("B__L__LEN4", "ACGT"),
            ("C__L__LEN4", "TGCA"),
        ]

        unique, representative_by_query, summary = worker._deduplicate_exact_blast_query_records(records)

        self.assertEqual(unique, [("A__L__LEN4", "ACGT"), ("C__L__LEN4", "TGCA")])
        self.assertEqual(
            representative_by_query,
            {
                "A__L__LEN4": "A__L__LEN4",
                "B__L__LEN4": "A__L__LEN4",
                "C__L__LEN4": "C__L__LEN4",
            },
        )
        self.assertEqual(summary["policy"], "EXACT_SEQUENCE_ONLY_V1")
        self.assertEqual(summary["duplicate_query_count"], 1)

    def test_dedup_does_not_collapse_reverse_complements_or_prefixes(self) -> None:
        records = [
            ("A__L__LEN4", "ACGT"),
            ("B__L__LEN4", "ACGT"),
            ("C__L__LEN4", "TGCA"),
            ("D__L__LEN3", "ACG"),
        ]

        unique, _representative_by_query, summary = worker._deduplicate_exact_blast_query_records(records)

        self.assertEqual([query for query, _seq in unique], ["A__L__LEN4", "C__L__LEN4", "D__L__LEN3"])
        self.assertEqual(summary["unique_query_count"], 3)

    def test_representative_blast_screen_expands_hits_for_duplicate_queries(self) -> None:
        half_screen_rows = [
            {
                "half_group_id": "A__L",
                "target_id": "T",
                "anchor_id": "A",
                "query_side": "L",
                "length_to_seq": {4: "ACGT"},
                "shortest_len_nt": 4,
                "longest_len_nt": 4,
            },
            {
                "half_group_id": "B__L",
                "target_id": "T",
                "anchor_id": "B",
                "query_side": "L",
                "length_to_seq": {4: "ACGT"},
                "shortest_len_nt": 4,
                "longest_len_nt": 4,
            },
        ]

        def fake_run_blast_short(*, targets_fasta: Path, out_path: Path, stderr_path: Path, **_kwargs):
            self.assertEqual(targets_fasta.read_text(encoding="utf-8").count(">"), 1)
            out_path.write_text(
                "A__L__LEN4\tchr1\t10\t13\tplus\t4\t100.0\t0\t0\t1\t4\t1e-9\t40.0\n",
                encoding="utf-8",
            )
            stderr_path.write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, spd_command=["blastn", "-query", str(targets_fasta)])

        with tempfile.TemporaryDirectory(prefix="spd_blast_dedup_") as tmp_dir:
            output_dir = Path(tmp_dir)
            with patch.object(worker, "_run_blast_short", side_effect=fake_run_blast_short), patch.object(
                worker,
                "_tool_version_capture",
                return_value={"capture_status": "TEST"},
            ):
                rows, hit_rows, summary = worker._representative_blast_screen(
                    blastn_executable="/unused/blastn",
                    blast_db_prefix="/unused/db",
                    blast_defaults={"perc_identity": 100, "qcov_hsp_perc": 100, "max_qualifying_loci": 1},
                    output_dir=output_dir,
                    half_screen_rows=half_screen_rows,
                )
            replay_raw_rows = (output_dir / "blast_short_shortest_raw.tsv").read_text(encoding="utf-8").count("\n")
            representative_raw_rows = (
                output_dir / "blast_short_shortest_raw.representative.tsv"
            ).read_text(encoding="utf-8").count("\n")

        self.assertEqual(summary["query_count"], 2)
        self.assertEqual(summary["unique_blast_query_count"], 1)
        self.assertEqual(summary["duplicate_blast_query_count"], 1)
        self.assertEqual(len(hit_rows), 2)
        self.assertEqual({row["query_id"] for row in hit_rows}, {"A__L__LEN4", "B__L__LEN4"})
        self.assertTrue(all(row["safe_max_len_nt"] == 4 for row in rows))
        self.assertEqual(replay_raw_rows, 2)
        self.assertEqual(representative_raw_rows, 1)

    def test_environment_switch_disables_dedup_for_baseline_mode(self) -> None:
        half_screen_rows = [
            {
                "half_group_id": "A__L",
                "target_id": "T",
                "anchor_id": "A",
                "query_side": "L",
                "length_to_seq": {4: "ACGT"},
                "shortest_len_nt": 4,
                "longest_len_nt": 4,
            },
            {
                "half_group_id": "B__L",
                "target_id": "T",
                "anchor_id": "B",
                "query_side": "L",
                "length_to_seq": {4: "ACGT"},
                "shortest_len_nt": 4,
                "longest_len_nt": 4,
            },
        ]

        def fake_run_blast_short(*, targets_fasta: Path, out_path: Path, stderr_path: Path, **_kwargs):
            self.assertEqual(targets_fasta.read_text(encoding="utf-8").count(">"), 2)
            out_path.write_text("", encoding="utf-8")
            stderr_path.write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, spd_command=["blastn", "-query", str(targets_fasta)])

        with tempfile.TemporaryDirectory(prefix="spd_blast_no_dedup_") as tmp_dir:
            output_dir = Path(tmp_dir)
            with patch.dict("os.environ", {"SPLIT_PROBE_EXPERIMENTAL_BLAST_DEDUP": "0"}), patch.object(
                worker,
                "_run_blast_short",
                side_effect=fake_run_blast_short,
            ), patch.object(worker, "_tool_version_capture", return_value={"capture_status": "TEST"}):
                _rows, _hit_rows, summary = worker._representative_blast_screen(
                    blastn_executable="/unused/blastn",
                    blast_db_prefix="/unused/db",
                    blast_defaults={"perc_identity": 100, "qcov_hsp_perc": 100, "max_qualifying_loci": 1},
                    output_dir=output_dir,
                    half_screen_rows=half_screen_rows,
                )

        self.assertEqual(summary["query_deduplication"]["policy"], "DISABLED_EXPERIMENTAL_BASELINE")
        self.assertEqual(summary["query_count"], 2)
        self.assertEqual(summary["unique_blast_query_count"], 2)


class TmFirstPredicateTests(unittest.TestCase):
    def test_rejects_only_finite_out_of_range_tm_values(self) -> None:
        self.assertEqual(
            worker._tm_first_reject_reason(left_tm=57.9, right_tm=62.0, tm_min=58.0, tm_max=64.0),
            "tm_first_left_out_of_range",
        )
        self.assertEqual(
            worker._tm_first_reject_reason(left_tm=65.0, right_tm=57.0, tm_min=58.0, tm_max=64.0),
            "tm_first_left_right_out_of_range",
        )
        self.assertIsNone(worker._tm_first_reject_reason(left_tm=58.0, right_tm=64.0, tm_min=58.0, tm_max=64.0))

    def test_missing_nonfinite_or_invalid_ranges_fall_through(self) -> None:
        cases = [
            {"left_tm": None, "right_tm": 62.0, "tm_min": 58.0, "tm_max": 64.0},
            {"left_tm": math.nan, "right_tm": 62.0, "tm_min": 58.0, "tm_max": 64.0},
            {"left_tm": 62.0, "right_tm": math.inf, "tm_min": 58.0, "tm_max": 64.0},
            {"left_tm": 62.0, "right_tm": 62.0, "tm_min": None, "tm_max": 64.0},
            {"left_tm": 62.0, "right_tm": 62.0, "tm_min": 65.0, "tm_max": 64.0},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertIsNone(worker._tm_first_reject_reason(**case))


if __name__ == "__main__":
    unittest.main()
