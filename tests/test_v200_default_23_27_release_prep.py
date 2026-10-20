from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.export.idt_plate import assign_wells, group_by_target, pair_oligos, parse_split_probe_fasta
from split_probe_designer.jobs.design_run_stub import (
    SCORE_CONTRACT_VERSION,
    _build_candidate_eval_rows,
    _candidate_generation_config,
    _generate_split_probe_candidates,
    _initialize_run_db,
    _insert_candidate_eval_rows,
    _write_candidate_eval_tsv,
    _reverse_complement,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


def _loose_generation_config(*, half_min: int = 23, half_max: int = 27) -> dict[str, object]:
    return {
        "gap_nt": 2,
        "anchor_step_nt": 1,
        "half_len_min_nt": half_min,
        "half_len_max_nt": half_max,
        "gc_min_fraction": 0.0,
        "gc_max_fraction": 1.0,
        "max_homopolymer_nt": 999,
        "low_complexity_entropy_min": 0.0,
        "repeat_motif_min_repeats_2mer": 999,
        "repeat_motif_min_repeats_3mer": 999,
        "repeat_motif_min_repeats_4mer": 999,
    }


def _generate_rows(sequence: str, config: dict[str, object]) -> list[dict[str, object]]:
    with TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        targets_fasta = tmp_path / "targets.fasta"
        targets_fasta.write_text(f">T001 synthetic\n{sequence}\n", encoding="utf-8")
        result = _generate_split_probe_candidates(
            targets_fasta=targets_fasta,
            run_context={"design_defaults_snapshot": {"candidate_generation": config}},
            anchor_groups_path=tmp_path / "anchor_groups.tsv",
            child_candidates_path=tmp_path / "child_candidates.tsv",
            candidates_fasta_path=tmp_path / "candidates.fasta",
            candidate_summary_path=tmp_path / "candidate_summary.json",
        )
        return list(result["child_rows"])


class DefaultHalfLengthReleasePrepTests(unittest.TestCase):
    def test_packaged_defaults_are_23_to_27(self) -> None:
        defaults_path = REPO_ROOT / "src" / "split_probe_designer" / "resources" / "defaults" / "design_search_defaults.json"
        defaults = json.loads(defaults_path.read_text(encoding="utf-8"))
        candidate = defaults["candidate_generation"]
        self.assertEqual(candidate["half_len_min_nt"], 23)
        self.assertEqual(candidate["half_len_max_nt"], 27)
        self.assertEqual(_candidate_generation_config({})["half_len_min_nt"], 23)
        self.assertEqual(_candidate_generation_config({})["half_len_max_nt"], 27)

    def test_explicit_override_21_to_26_reaches_worker_config(self) -> None:
        run_context = {
            "design_defaults_snapshot": {
                "candidate_generation": {
                    "half_len_min_nt": 21,
                    "half_len_max_nt": 26,
                }
            }
        }
        resolved = _candidate_generation_config(run_context)
        self.assertEqual(resolved["half_len_min_nt"], 21)
        self.assertEqual(resolved["half_len_max_nt"], 26)

    def test_default_fully_supported_anchor_enumerates_25_length_pairs(self) -> None:
        sequence = "ACGT" * 40
        rows = _generate_rows(sequence, _loose_generation_config())
        fully_supported = [
            row for row in rows
            if int(row["gap_start_1based"]) == 31
        ]
        observed_pairs = {
            (int(row["left_len_nt"]), int(row["right_len_nt"]))
            for row in fully_supported
        }
        expected_pairs = {(left, right) for left in range(23, 28) for right in range(23, 28)}
        self.assertEqual(observed_pairs, expected_pairs)
        self.assertEqual(len(fully_supported), 25)

    def test_boundary_candidates_beyond_target_are_absent(self) -> None:
        sequence = "ACGT" * 40
        rows = _generate_rows(sequence, _loose_generation_config())
        left_boundary = [
            row for row in rows
            if int(row["gap_start_1based"]) == 24
        ]
        self.assertEqual({int(row["left_len_nt"]) for row in left_boundary}, {23})
        self.assertEqual({int(row["right_len_nt"]) for row in left_boundary}, {23, 24, 25, 26, 27})
        self.assertEqual(len(left_boundary), 5)

    def test_antisense_reverse_complement_orientation_is_unchanged(self) -> None:
        sequence = ("ACGT" * 40)
        rows = _generate_rows(sequence, _loose_generation_config())
        row = next(
            row for row in rows
            if int(row["gap_start_1based"]) == 31
            and int(row["left_len_nt"]) == 23
            and int(row["right_len_nt"]) == 27
        )
        self.assertEqual(row["left_seq"], _reverse_complement(str(row["left_target_seq"])))
        self.assertEqual(row["right_seq"], _reverse_complement(str(row["right_target_seq"])))

    def test_new_candidate_eval_contract_omits_legacy_rank_fields(self) -> None:
        child_rows = [
            {
                "candidate_id": "T001__A000001__L23_R23",
                "target_id": "T001",
                "anchor_id": "T001__A000001",
                "left_len_nt": 23,
                "right_len_nt": 23,
                "pass_cheap": 1,
                "pass_pair": 1,
            }
        ]
        tile_rows = [
            {
                "tile_group_id": "T001__A000001__TILE",
                "anchor_id": "T001__A000001",
                "tile_hit_count": 1,
                "tile_pass": 1,
            }
        ]
        half_rows = [
            {
                "half_group_id": "T001__A000001__L",
                "candidate_id": "T001__A000001__L23_R23",
                "side": "left",
                "screening_stage": "completed",
                "screening_status": "pass",
                "safe_max_len_nt": 23,
                "shortest_hit_count": 1,
                "longest_hit_count": 1,
            },
            {
                "half_group_id": "T001__A000001__R",
                "candidate_id": "T001__A000001__L23_R23",
                "side": "right",
                "screening_stage": "completed",
                "screening_status": "pass",
                "safe_max_len_nt": 23,
                "shortest_hit_count": 1,
                "longest_hit_count": 1,
            },
        ]
        rows = _build_candidate_eval_rows(
            child_rows=child_rows,
            tile_screen_rows=tile_rows,
            half_screen_rows=half_rows,
        )

        self.assertEqual(len(rows), 1)
        self.assertNotIn("rank_score", rows[0])
        self.assertNotIn("rank_order", rows[0])

        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            conn = _initialize_run_db(tmp_path / "run_db.sqlite3")
            try:
                _insert_candidate_eval_rows(conn, rows, standalone=True)
                columns = {
                    row[1]
                    for row in conn.execute("PRAGMA table_info(candidate_eval)").fetchall()
                }
            finally:
                conn.close()
            self.assertNotIn("rank_score", columns)
            self.assertNotIn("rank_order", columns)

            tsv_path = tmp_path / "candidate_eval.tsv"
            _write_candidate_eval_tsv(tsv_path, rows)
            header = tsv_path.read_text(encoding="utf-8").splitlines()[0].split("\t")
            self.assertNotIn("rank_score", header)
            self.assertNotIn("rank_order", header)

    def test_override_21_to_26_enumerates_override_range_not_default(self) -> None:
        sequence = "ACGT" * 40
        rows = _generate_rows(sequence, _loose_generation_config(half_min=21, half_max=26))
        fully_supported = [
            row for row in rows
            if int(row["gap_start_1based"]) == 31
        ]
        observed_pairs = {
            (int(row["left_len_nt"]), int(row["right_len_nt"]))
            for row in fully_supported
        }
        expected_pairs = {(left, right) for left in range(21, 27) for right in range(21, 27)}
        self.assertEqual(observed_pairs, expected_pairs)
        self.assertFalse(any(27 in pair for pair in observed_pairs))

    def test_filter_thresholds_and_score_contract_remain_unchanged(self) -> None:
        cfg = _candidate_generation_config({})
        self.assertEqual(cfg["gc_min_fraction"], 0.40)
        self.assertEqual(cfg["gc_max_fraction"], 0.65)
        self.assertEqual(cfg["max_homopolymer_nt"], 4)
        self.assertEqual(cfg["low_complexity_entropy_min"], 1.50)
        self.assertEqual(cfg["repeat_motif_min_repeats_2mer"], 4)
        self.assertEqual(cfg["repeat_motif_min_repeats_3mer"], 3)
        self.assertEqual(cfg["repeat_motif_min_repeats_4mer"], 3)
        self.assertEqual(SCORE_CONTRACT_VERSION, "weighted_score_v1")

    def test_idt_plate_packing_contract_unchanged(self) -> None:
        fasta_text = "\n".join(
            [
                ">geneA|rank=1|candidate=C1|P1",
                "ACGTACGTACGTACGTACGT",
                ">geneA|rank=1|candidate=C1|P2",
                "TTGGCCAATTGGCCAATTGG",
                ">geneA|rank=2|candidate=C2|P1",
                "CCCCCCCCCCCCCCCCCCCC",
                ">geneA|rank=2|candidate=C2|P2",
                "GGGGGGGGGGGGGGGGGGGG",
                "",
            ]
        )
        oligos = parse_split_probe_fasta(fasta_text, source_fasta="idt.fasta")
        groups = group_by_target(pair_oligos(oligos, source_fasta="idt.fasta"), source_fasta="idt.fasta")
        wells = {(assignment.candidate_id, assignment.side): assignment.well for assignment in assign_wells(groups)}
        self.assertEqual(wells[("C1", "P1")], "A1")
        self.assertEqual(wells[("C1", "P2")], "A2")
        self.assertEqual(wells[("C2", "P1")], "B1")
        self.assertEqual(wells[("C2", "P2")], "B2")

    def test_active_package_version_is_2_0_0(self) -> None:
        with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
            pyproject = tomllib.load(handle)
        self.assertEqual(pyproject["project"]["version"], "2.1.0")


if __name__ == "__main__":
    unittest.main()
