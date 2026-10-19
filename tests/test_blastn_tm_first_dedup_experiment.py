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

        original_raw = "A__L__LEN4\tchr1\t10\t13\tplus\t4\t100.000\t0\t0\t1\t4\t1e-9\t40.0\n"

        def fake_run_blast_short(*, targets_fasta: Path, out_path: Path, stderr_path: Path, **_kwargs):
            self.assertEqual(targets_fasta.read_text(encoding="utf-8").count(">"), 1)
            out_path.write_text(original_raw, encoding="utf-8")
            stderr_path.write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, spd_command=["blastn", "-query", str(targets_fasta)])

        with tempfile.TemporaryDirectory(prefix="spd_blast_dedup_") as tmp_dir:
            output_dir = Path(tmp_dir)
            with patch.object(
                worker, "_run_blast_short", side_effect=fake_run_blast_short
            ), patch.object(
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
            raw_text = (output_dir / "blast_short_shortest_raw.tsv").read_text(encoding="utf-8")
            expanded_raw_rows = (output_dir / "blast_short_shortest_expanded.tsv").read_text(encoding="utf-8").count("\n")

        self.assertEqual(summary["query_count"], 2)
        self.assertEqual(summary["unique_blast_query_count"], 1)
        self.assertEqual(summary["duplicate_blast_query_count"], 1)
        self.assertEqual(len(hit_rows), 2)
        self.assertEqual({row["query_id"] for row in hit_rows}, {"A__L__LEN4", "B__L__LEN4"})
        self.assertTrue(all(row["safe_max_len_nt"] == 4 for row in rows))
        self.assertEqual(raw_text, original_raw)
        self.assertEqual(expanded_raw_rows, 2)

    def test_development_contract_disables_dedup_for_isolated_baseline_mode(self) -> None:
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
            with patch.object(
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
                    isolated_development_baseline=True,
                )

        self.assertEqual(summary["query_deduplication"]["policy"], "DISABLED_EXPERIMENTAL_BASELINE")
        self.assertEqual(summary["query_count"], 2)
        self.assertEqual(summary["unique_blast_query_count"], 2)

    def test_product_contract_enables_dedup_and_rejects_environment_override(self) -> None:
        self.assertTrue(worker._experimental_blast_dedup_enabled())
        self.assertTrue(worker._experimental_blast_dedup_enabled({"_spd_development_optimization_contract": "DEVELOPMENT_BASELINE_ONLY"}))
        self.assertFalse(worker._experimental_blast_dedup_enabled(isolated_development_baseline=True))
        with patch.dict("os.environ", {"SPLIT_PROBE_EXPERIMENTAL_BLAST_DEDUP": "0"}):
            with self.assertRaisesRegex(ValueError, "Environment-variable optimization overrides"):
                worker._experimental_blast_dedup_enabled()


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
            {"left_tm": -1.7976931348623157e308, "right_tm": 62.0, "tm_min": 58.0, "tm_max": 64.0},
            {"left_tm": 62.0, "right_tm": 62.0, "tm_min": None, "tm_max": 64.0},
            {"left_tm": 62.0, "right_tm": 62.0, "tm_min": 65.0, "tm_max": 64.0},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertIsNone(worker._tm_first_reject_reason(**case))

    def test_preblast_tm_first_rejects_only_definite_tm_failures(self) -> None:
        child_rows = [
            {
                "candidate_id": "C_PASS",
                "target_id": "T",
                "anchor_id": "A1",
                "left_seq": "ACGT",
                "right_seq": "TGCA",
                "left_len_nt": 4,
                "right_len_nt": 4,
                "pass_pair": 1,
            },
            {
                "candidate_id": "C_REJECT",
                "target_id": "T",
                "anchor_id": "A1",
                "left_seq": "AAAA",
                "right_seq": "CCCC",
                "left_len_nt": 4,
                "right_len_nt": 4,
                "pass_pair": 1,
            },
            {
                "candidate_id": "C_AMBIG",
                "target_id": "T",
                "anchor_id": "A1",
                "left_seq": "NNNN",
                "right_seq": "GGGG",
                "left_len_nt": 4,
                "right_len_nt": 4,
                "pass_pair": 1,
            },
        ]
        run_context = {
            "design_defaults_snapshot": {
                "primer3": {
                    "tm_min": 61.5,
                    "tm_pref": 64.0,
                    "tm_max": 66.5,
                    "salt_monovalent_mM": 50.0,
                    "salt_divalent_mM": 1.5,
                    "dntp_mM": 0.6,
                    "dna_concentration_nM": 50.0,
                    "tm_formula": 1,
                    "salt_corrections": 1,
                }
            }
        }

        def fake_direct_tms(sequences, primer3_cfg):
            self.assertEqual(set(sequences), {"ACGT", "TGCA", "AAAA", "CCCC", "NNNN", "GGGG"})
            self.assertEqual(primer3_cfg["tm_min"], 61.5)
            return {
                "ACGT": 61.5,
                "TGCA": 66.5,
                "AAAA": 61.499,
                "CCCC": 64.0,
                "NNNN": None,
                "GGGG": 64.0,
            }, {}, {
                "primer3_py_version": "TEST",
                "settings": {"mv_conc": 50.0},
                "unique_arm_sequence_count": len(sequences),
                "tm_error_count": 0,
            }

        with patch.object(
            worker,
            "_calculate_direct_arm_tms",
            side_effect=fake_direct_tms,
        ):
            rows, summary = worker._build_preblast_tm_first_rows(
                run_context=run_context,
                child_rows=child_rows,
                tile_pass_anchor_ids={"A1"},
                emit=lambda _message: None,
            )

        self.assertEqual(summary["rejected_count"], 1)
        self.assertEqual(summary["rejected_candidate_ids"], ["C_REJECT"])
        decisions = {row["candidate_id"]: row["decision"] for row in rows}
        self.assertEqual(decisions["C_PASS"], "FALLTHROUGH")
        self.assertEqual(decisions["C_REJECT"], "REJECT")
        self.assertEqual(decisions["C_AMBIG"], "FALLTHROUGH_AMBIGUOUS")
        self.assertEqual(summary["direct_tm_arm_sequence_count"], 6)

    def test_direct_tm_settings_match_primer3_profile(self) -> None:
        settings = worker._primer3_direct_tm_settings(
            {
                "salt_monovalent_mM": 50.0,
                "salt_divalent_mM": 1.5,
                "dntp_mM": 0.6,
                "dna_concentration_nM": 50.0,
                "tm_formula": 1,
                "salt_corrections": 1,
            }
        )

        self.assertEqual(settings["mv_conc"], 50.0)
        self.assertEqual(settings["dv_conc"], 1.5)
        self.assertEqual(settings["dntp_conc"], 0.6)
        self.assertEqual(settings["dna_conc"], 50.0)
        self.assertEqual(settings["tm_method"], "santalucia")
        self.assertEqual(settings["salt_corrections_method"], "santalucia")

    def test_unsupported_direct_tm_chemistry_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "tm_formula=1"):
            worker._primer3_direct_tm_settings({"tm_formula": 0, "salt_corrections": 1})

    def test_candidate_eval_accepts_tm_first_rejected_without_blast_decisions(self) -> None:
        child_rows = [
            {
                "candidate_id": "C_REJECT",
                "target_id": "T",
                "anchor_id": "A1",
                "left_len_nt": 24,
                "right_len_nt": 24,
                "pass_cheap": 1,
                "pass_pair": 1,
            }
        ]
        tile_screen_rows = [
            {
                "anchor_id": "A1",
                "tile_hit_count": 0,
                "tile_pass": 1,
            }
        ]

        rows = worker._build_candidate_eval_rows(
            child_rows=child_rows,
            tile_screen_rows=tile_screen_rows,
            half_screen_rows=[],
            tm_first_rejected_candidate_ids={"C_REJECT"},
        )

        self.assertEqual(rows[0]["screening_complete"], 1)
        self.assertEqual(rows[0]["blast_screen_pass"], 0)
        self.assertEqual(rows[0]["blast_screen_status"], "NOT_SCREENED_TM_INELIGIBLE")
        self.assertEqual(rows[0]["off_target_risk_flag"], 0)
        self.assertEqual(rows[0]["aggregate_hit_count"], 0)
        self.assertEqual(rows[0]["left_screen_pass"], 0)
        self.assertEqual(rows[0]["right_screen_pass"], 0)


if __name__ == "__main__":
    unittest.main()
