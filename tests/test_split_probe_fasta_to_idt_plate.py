from __future__ import annotations

import csv
import dataclasses
import importlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

from split_probe_designer.export.idt_plate import idt_workbook as idt_workbook_module

from split_probe_designer.export.idt_plate import (
    IdtPlateContractError,
    assign_unique_sequence_names,
    assign_wells,
    group_by_target,
    manifest_output_path,
    pair_oligos,
    parse_split_probe_fasta,
    read_idt_workbook,
    write_idt_delimited,
    write_idt_workbook,
    write_manifest_csv,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO_ROOT / "scripts" / "split_probe_fasta_to_idt_plate.py"


def _load_cli_module():
    """Import the CLI script in-process (it lives in scripts/, not a
    package) so tests can call main() directly and use sys.modules
    mocking, instead of only ever exercising it via subprocess."""
    spec = importlib.util.spec_from_file_location("split_probe_fasta_to_idt_plate_cli", CLI_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pair_lines(
    target_label: str,
    candidate_id: str,
    *,
    rank: int | str | None = None,
    p1_seq: str = "ACGTACGTACGTACGTACGT",
    p2_seq: str = "TTGGCCAATTGGCCAATTGG",
    tile: str | None = "1-20",
) -> list[str]:
    rank_field = f"|rank={rank}" if rank is not None else ""
    tile_field = f"|tile={tile}" if tile else ""
    p1_header = f">{target_label}{rank_field}|candidate={candidate_id}{tile_field}|P1"
    p2_header = f">{target_label}{rank_field}|candidate={candidate_id}{tile_field}|P2"
    return [p1_header, p1_seq, p2_header, p2_seq]


def _fasta_text(*line_groups: list[str]) -> str:
    lines: list[str] = []
    for group in line_groups:
        lines.extend(group)
    return "\n".join(lines) + "\n"


def _n_pair_target_lines(
    target_label: str,
    count: int,
    *,
    target_id: str = "T001",
    use_rank: bool = True,
    use_anchor: bool = False,
) -> list[str]:
    groups: list[str] = []
    for index in range(1, count + 1):
        if use_anchor:
            candidate_id = f"{target_id}__A{index:06d}__L20_R20"
        else:
            candidate_id = f"{target_label}_cand_{index:03d}"
        rank = index if use_rank else None
        groups.extend(_pair_lines(target_label, candidate_id, rank=rank))
    return groups


def build_target_groups_from_text(text: str, *, source_fasta: str = "test.fasta"):
    oligos = parse_split_probe_fasta(text, source_fasta=source_fasta)
    pairs = pair_oligos(oligos, source_fasta=source_fasta)
    return group_by_target(pairs, source_fasta=source_fasta)


class ParserContractTests(unittest.TestCase):
    def test_14_candidate_id_missing_raises_error(self) -> None:
        text = _fasta_text([">geneA|rank=1|P1", "ACGTACGTACGT", ">geneA|rank=1|P2", "TTGGCCAATTGG"])
        with self.assertRaisesRegex(IdtPlateContractError, "candidate_id"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_15_missing_p1_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P2", "TTGGCCAATTGGCCAATTGG"])
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        with self.assertRaisesRegex(IdtPlateContractError, "missing side"):
            pair_oligos(oligos, source_fasta="x.fasta")

    def test_16_missing_p2_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", "ACGTACGTACGTACGTACGT"])
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        with self.assertRaisesRegex(IdtPlateContractError, "missing side"):
            pair_oligos(oligos, source_fasta="x.fasta")

    def test_17_duplicate_p1_raises_error(self) -> None:
        text = _fasta_text(
            [">geneA|candidate=C1|P1", "ACGTACGTACGTACGTACGT"],
            [">geneA|candidate=C1|P1", "ACGTACGTACGTACGTACGT"],
        )
        with self.assertRaisesRegex(IdtPlateContractError, "duplicate FASTA record header"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_17b_duplicate_p1_distinct_headers_raises_error(self) -> None:
        text = _fasta_text(
            [">geneA|rank=1|candidate=C1|P1", "ACGTACGTACGTACGTACGT"],
            [">geneA|rank=2|candidate=C1|P1", "ACGTACGTACGTACGTACGT"],
        )
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        with self.assertRaisesRegex(IdtPlateContractError, "duplicate P1"):
            pair_oligos(oligos, source_fasta="x.fasta")

    def test_18_duplicate_p2_raises_error(self) -> None:
        text = _fasta_text(
            [">geneA|rank=1|candidate=C1|P2", "TTGGCCAATTGGCCAATTGG"],
            [">geneA|rank=2|candidate=C1|P2", "TTGGCCAATTGGCCAATTGG"],
        )
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        with self.assertRaisesRegex(IdtPlateContractError, "duplicate P2"):
            pair_oligos(oligos, source_fasta="x.fasta")

    def test_19_malformed_header_raises_error(self) -> None:
        text = _fasta_text([">just_a_bare_header_no_pipe", "ACGTACGTACGTACGTACGT"])
        with self.assertRaisesRegex(IdtPlateContractError, "malformed header"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_19b_unknown_side_token_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P3", "ACGTACGTACGTACGTACGT"])
        with self.assertRaisesRegex(IdtPlateContractError, "unknown side"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_20_invalid_dna_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", "ACGTNNNNACGTACGTACGT"])
        with self.assertRaisesRegex(IdtPlateContractError, "invalid DNA"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_ambiguity_base_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", "ACGTRYSWACGTACGTACGT"])
        with self.assertRaisesRegex(IdtPlateContractError, "invalid DNA"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_u_base_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", "ACGUACGUACGUACGUACGU"])
        with self.assertRaisesRegex(IdtPlateContractError, "invalid DNA"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_empty_sequence_raises_error(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", ""])
        with self.assertRaisesRegex(IdtPlateContractError, "empty sequence"):
            parse_split_probe_fasta(text, source_fasta="x.fasta")

    def test_lowercase_sequence_is_normalized_to_uppercase(self) -> None:
        text = _fasta_text([">geneA|candidate=C1|P1", "acgtacgtacgtacgtacgt"])
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        self.assertEqual(oligos[0].sequence, "ACGTACGTACGTACGTACGT")

    def test_22_shuffled_record_order_still_reconstructs_pairs(self) -> None:
        # P2 before P1, and two candidates interleaved.
        text = _fasta_text(
            [">geneA|candidate=C2|P2", "TTTTTTTTTTTTTTTTTTTT"],
            [">geneA|candidate=C1|P2", "GGGGGGGGGGGGGGGGGGGG"],
            [">geneA|candidate=C2|P1", "AAAAAAAAAAAAAAAAAAAA"],
            [">geneA|candidate=C1|P1", "CCCCCCCCCCCCCCCCCCCC"],
        )
        oligos = parse_split_probe_fasta(text, source_fasta="x.fasta")
        pairs = pair_oligos(oligos, source_fasta="x.fasta")
        by_id = {pair.candidate_id: pair for pair in pairs}
        self.assertEqual(by_id["C1"].p1.sequence, "CCCCCCCCCCCCCCCCCCCC")
        self.assertEqual(by_id["C1"].p2.sequence, "GGGGGGGGGGGGGGGGGGGG")
        self.assertEqual(by_id["C2"].p1.sequence, "AAAAAAAAAAAAAAAAAAAA")
        self.assertEqual(by_id["C2"].p2.sequence, "TTTTTTTTTTTTTTTTTTTT")


class PlatePackingTests(unittest.TestCase):
    def _wells_for(self, target_groups) -> list[tuple[str, str, str, str]]:
        assignments = assign_wells(target_groups)
        return [(a.target_label, a.plate, a.well, a.side) for a in assignments]

    def test_1_single_pair(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 1))
        groups = build_target_groups_from_text(text)
        wells = self._wells_for(groups)
        self.assertEqual(wells, [("geneA", "Plate_01", "A1", "P1"), ("geneA", "Plate_01", "A2", "P2")])

    def test_2_eight_pairs_fill_one_block(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 8))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        wells = sorted({a.well for a in assignments})
        expected = sorted([f"{row}{col}" for row in "ABCDEFGH" for col in (1, 2)])
        self.assertEqual(wells, expected)

    def test_3_nine_pairs_start_second_block(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 9))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        pair9 = [a for a in assignments if a.pair_index == 9]
        self.assertEqual({a.well for a in pair9}, {"A3", "A4"})

    def test_4_fourteen_pairs_matches_worked_example(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 14))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        by_pair_side = {(a.pair_index, a.side): a.well for a in assignments}
        self.assertEqual(by_pair_side[(1, "P1")], "A1")
        self.assertEqual(by_pair_side[(1, "P2")], "A2")
        self.assertEqual(by_pair_side[(8, "P1")], "H1")
        self.assertEqual(by_pair_side[(8, "P2")], "H2")
        self.assertEqual(by_pair_side[(9, "P1")], "A3")
        self.assertEqual(by_pair_side[(9, "P2")], "A4")
        self.assertEqual(by_pair_side[(14, "P1")], "F3")
        self.assertEqual(by_pair_side[(14, "P2")], "F4")

    def test_5_sixteen_pairs_exactly_two_blocks(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 16))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        columns = {int(a.well[1:]) for a in assignments}
        self.assertEqual(columns, {1, 2, 3, 4})

    def test_6_multiple_targets_partial_block_boundary(self) -> None:
        text = _fasta_text(
            _n_pair_target_lines("geneA", 3),
            _n_pair_target_lines("geneB", 2, target_id="T002"),
        )
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        gene_a_wells = {a.well for a in assignments if a.target_label == "geneA"}
        gene_b_wells = {a.well for a in assignments if a.target_label == "geneB"}
        self.assertEqual(gene_a_wells, {"A1", "A2", "B1", "B2", "C1", "C2"})
        # geneB must not reuse geneA's own unused D1/D2..H1/H2 -- it starts a new block.
        self.assertEqual(gene_b_wells, {"A3", "A4", "B3", "B4"})
        self.assertTrue(gene_a_wells.isdisjoint(gene_b_wells))

    def test_7_multiple_fasta_files_same_target_label_not_merged(self) -> None:
        text_a = _fasta_text(_n_pair_target_lines("geneA", 2))
        text_b = _fasta_text(_n_pair_target_lines("geneA", 3, target_id="T002"))
        oligos_a = parse_split_probe_fasta(text_a, source_fasta="fileA.fasta")
        pairs_a = pair_oligos(oligos_a, source_fasta="fileA.fasta")
        groups_a = group_by_target(pairs_a, source_fasta="fileA.fasta")
        oligos_b = parse_split_probe_fasta(text_b, source_fasta="fileB.fasta")
        pairs_b = pair_oligos(oligos_b, source_fasta="fileB.fasta")
        groups_b = group_by_target(pairs_b, source_fasta="fileB.fasta")

        self.assertEqual(len(groups_a), 1)
        self.assertEqual(len(groups_b), 1)
        self.assertEqual(len(groups_a[0].pairs), 2)
        self.assertEqual(len(groups_b[0].pairs), 3)
        self.assertEqual(groups_a[0].source_fasta, "fileA.fasta")
        self.assertEqual(groups_b[0].source_fasta, "fileB.fasta")

        all_groups = groups_a + groups_b
        wells = self._wells_for(all_groups)
        gene_a_file_a = {well for label, _plate, well, _side in wells if label == "geneA"}
        self.assertEqual(len(gene_a_file_a), 10)  # 2 pairs*2 + 3 pairs*2

    def test_8_one_fasta_multiple_targets(self) -> None:
        text = _fasta_text(
            _n_pair_target_lines("geneA", 2),
            _n_pair_target_lines("geneB", 2, target_id="T002"),
            _n_pair_target_lines("geneC", 2, target_id="T003"),
        )
        groups = build_target_groups_from_text(text)
        self.assertEqual([g.target_label for g in groups], ["geneA", "geneB", "geneC"])

    def test_9_forty_eight_pairs_exactly_fills_one_plate(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 48))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        plates = {a.plate for a in assignments}
        self.assertEqual(plates, {"Plate_01"})

    def test_10_forty_nine_pairs_crosses_plate_boundary(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 49))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        pair49 = [a for a in assignments if a.pair_index == 49]
        self.assertTrue(all(a.plate == "Plate_02" for a in pair49))
        self.assertEqual({a.well for a in pair49}, {"A1", "A2"})

    def test_11_fifty_six_pairs_matches_worked_example(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        plate1 = {a.pair_index for a in assignments if a.plate == "Plate_01"}
        plate2 = {a.pair_index for a in assignments if a.plate == "Plate_02"}
        self.assertEqual(plate1, set(range(1, 49)))
        self.assertEqual(plate2, set(range(49, 57)))
        plate2_cols = {int(a.well[1:]) for a in assignments if a.plate == "Plate_02"}
        self.assertEqual(plate2_cols, {1, 2})

    def test_13_target_crossing_plate_boundary_next_target_starts_after(self) -> None:
        text = _fasta_text(
            _n_pair_target_lines("geneA", 56),
            _n_pair_target_lines("geneB", 3, target_id="T002"),
        )
        groups = build_target_groups_from_text(text)
        assignments = assign_wells(groups)
        gene_b = [a for a in assignments if a.target_label == "geneB"]
        self.assertTrue(all(a.plate == "Plate_02" for a in gene_b))
        self.assertEqual({int(a.well[1:]) for a in gene_b}, {3, 4})
        # geneA must never be interrupted by geneB mid-run.
        gene_a_plate2_cols = {int(a.well[1:]) for a in assignments if a.target_label == "geneA" and a.plate == "Plate_02"}
        self.assertEqual(gene_a_plate2_cols, {1, 2})

    def test_over_48_pairs_is_not_an_error(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 60))
        groups = build_target_groups_from_text(text)
        # Must not raise.
        assignments = assign_wells(groups)
        self.assertEqual(len(assignments), 120)


class OrderingTests(unittest.TestCase):
    def test_rank_ordering_used_when_present_and_unique(self) -> None:
        text = _fasta_text(
            _pair_lines("geneA", "C_z", rank=2),
            _pair_lines("geneA", "C_a", rank=1),
        )
        groups = build_target_groups_from_text(text)
        self.assertEqual([p.candidate_id for p in groups[0].pairs], ["C_a", "C_z"])

    def test_anchor_index_used_when_rank_absent(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 4, use_rank=False, use_anchor=True))
        groups = build_target_groups_from_text(text)
        candidate_ids = [p.candidate_id for p in groups[0].pairs]
        self.assertEqual(
            candidate_ids,
            ["T001__A000001__L20_R20", "T001__A000002__L20_R20", "T001__A000003__L20_R20", "T001__A000004__L20_R20"],
        )

    def test_anchor_index_used_when_rank_duplicated(self) -> None:
        text = _fasta_text(
            _pair_lines("geneA", "T001__A000002__L20_R20", rank=1),
            _pair_lines("geneA", "T001__A000001__L20_R20", rank=1),
        )
        groups = build_target_groups_from_text(text)
        candidate_ids = [p.candidate_id for p in groups[0].pairs]
        self.assertEqual(candidate_ids, ["T001__A000001__L20_R20", "T001__A000002__L20_R20"])

    def test_lexical_fallback_when_neither_rank_nor_anchor_available(self) -> None:
        text = _fasta_text(
            _pair_lines("geneA", "zzz_cand", rank=None),
            _pair_lines("geneA", "aaa_cand", rank=None),
        )
        groups = build_target_groups_from_text(text)
        candidate_ids = [p.candidate_id for p in groups[0].pairs]
        self.assertEqual(candidate_ids, ["aaa_cand", "zzz_cand"])

    def test_23_deterministic_across_repeated_runs(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 20))
        first = assign_wells(build_target_groups_from_text(text))
        second = assign_wells(build_target_groups_from_text(text))
        self.assertEqual(
            [(a.candidate_id, a.side, a.plate, a.well) for a in first],
            [(a.candidate_id, a.side, a.plate, a.well) for a in second],
        )


class WorkbookAndManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp_path = Path(self._tmpdir.name)

    def test_21_duplicate_sequence_names_are_disambiguated(self) -> None:
        text_a = _fasta_text(_pair_lines("geneA", "C1", rank=1))
        text_b = _fasta_text(_pair_lines("geneA", "C1", rank=1))
        groups_a = build_target_groups_from_text(text_a, source_fasta="fileA.fasta")
        groups_b = build_target_groups_from_text(text_b, source_fasta="fileB.fasta")
        assignments = assign_wells(groups_a + groups_b)
        named = assign_unique_sequence_names(assignments)
        names = [a.sequence_name for a in named]
        self.assertEqual(len(names), len(set(names)))

    def test_long_target_label_preserves_side_suffix_and_stays_unique(self) -> None:
        long_label = "a" * 80
        text = _fasta_text(_pair_lines(long_label, "T001__A000001__L20_R20", rank=1))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        names = {a.side: a.sequence_name for a in assignments}
        self.assertTrue(names["P1"].endswith("_1_P1"))
        self.assertTrue(names["P2"].endswith("_1_P2"))
        self.assertNotEqual(names["P1"], names["P2"])
        for name in names.values():
            self.assertLessEqual(len(name), 50)

    def test_24_manifest_mapping_round_trip(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        manifest_path = self.tmp_path / "out_manifest.csv"
        write_manifest_csv(assignments, manifest_path)

        with open(manifest_path, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), len(assignments))
        for row, assignment in zip(rows, assignments):
            self.assertEqual(row["candidate_id"], assignment.candidate_id)
            self.assertEqual(row["well"], assignment.well)
            self.assertEqual(row["plate"], assignment.plate)
            self.assertEqual(row["side"], assignment.side)
            self.assertEqual(row["sequence_length"], str(assignment.sequence_length))
            self.assertEqual(row["original_header"], assignment.original_header)

    def test_25_workbook_column_names(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 1))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        output_path = self.tmp_path / "out.xlsx"
        write_idt_workbook(assignments, output_path)

        from openpyxl import load_workbook

        workbook = load_workbook(output_path)
        worksheet = workbook[workbook.sheetnames[0]]
        header = [cell.value for cell in next(worksheet.iter_rows(max_row=1))]
        self.assertEqual(header, ["Well Position", "Sequence Name", "Sequence"])

    def test_26_worksheet_names_match_plates(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        output_path = self.tmp_path / "out.xlsx"
        write_idt_workbook(assignments, output_path)

        from openpyxl import load_workbook

        workbook = load_workbook(output_path)
        self.assertEqual(workbook.sheetnames, ["Plate_01", "Plate_02"])

    def test_27_only_occupied_wells_are_written(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 3))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        output_path = self.tmp_path / "out.xlsx"
        write_idt_workbook(assignments, output_path)

        result = read_idt_workbook(output_path)
        self.assertEqual(len(result["Plate_01"]), 6)  # 3 pairs * 2 oligos, no blank wells


class ProductionFixtureTests(unittest.TestCase):
    """[P326A] Generate the FASTA fixture from the actual, unmodified
    production writer (results_tab.py's own _build_fasta_export_text),
    not a hand-written string, and confirm this converter parses it
    successfully -- same technique P326A's own audit used."""

    def test_production_writer_fasta_round_trips(self) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not available")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        rows = [
            {
                "candidate_id": "T001__A000001__L20_R22",
                "target_id": "T001",
                "target_name": "geneA",
                "target_display": "geneA",
                "final_rank_display": "1",
                "left_probe_seq": "ACGTACGTACGTACGTACGT",
                "right_probe_seq": "TTGGCCAATTGGCCAATTGGCC",
                "left_augmented_seq": "GAGGAGGGCAGCAAACGGAAACGTACGTACGTACGTACGT",
                "right_augmented_seq": "TTGGCCAATTGGCCAATTGGCCCATTCTTTCTTGAGGAGGCG",
                "tile_start_1based": 101,
                "tile_end_1based": 150,
            },
            {
                "candidate_id": "T001__A000002__L21_R21",
                "target_id": "T001",
                "target_name": "geneA",
                "target_display": "geneA",
                "final_rank_display": "2",
                "left_probe_seq": "GGCCTTAAGGCCTTAAGGCCT",
                "right_probe_seq": "AATTCCGGAATTCCGGAATTC",
                "left_augmented_seq": "GAGGAGGGCAGCAAACGGAAGGCCTTAAGGCCTTAAGGCCT",
                "right_augmented_seq": "AATTCCGGAATTCCGGAATTCCATTCTTTCTTGAGGAGGCG",
                "tile_start_1based": 201,
                "tile_end_1based": 250,
            },
        ]
        for row in rows:
            row["p1_display_full"] = row["left_augmented_seq"]
            row["p2_display_full"] = row["right_augmented_seq"]

        settings = {
            "scope": "all",
            "include_target": True,
            "include_rank": True,
            "include_candidate_id": True,
            "include_tile": True,
            "include_penalty": False,
            "include_adapter": False,
        }

        instance = ResultsTab.__new__(ResultsTab)
        instance._run_context = {}
        fasta_text = ResultsTab._build_fasta_export_text(instance, rows, settings)

        oligos = parse_split_probe_fasta(fasta_text, source_fasta="production.fasta")
        pairs = pair_oligos(oligos, source_fasta="production.fasta")
        groups = group_by_target(pairs, source_fasta="production.fasta")

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].target_label, "geneA")
        self.assertEqual(len(groups[0].pairs), 2)
        self.assertEqual(
            [pair.candidate_id for pair in groups[0].pairs],
            ["T001__A000001__L20_R22", "T001__A000002__L21_R21"],
        )
        self.assertEqual(groups[0].pairs[0].p1.sequence, "GAGGAGGGCAGCAAACGGAAACGTACGTACGTACGTACGT")


class SequenceNameContractWordingTests(unittest.TestCase):
    """[P326C/P326D] Sequence Name length is this app's own conservative
    choice, never a verified IDT specification -- guard the wording and
    the constant name so it cannot silently drift back to implying
    otherwise. [P326D] The constant/naming logic now lives in
    plate_serialization.py (shared by xlsx and csv/tsv writers), not
    idt_workbook.py (XLSX-only)."""

    def test_constant_is_app_defined_not_idt_named(self) -> None:
        from split_probe_designer.export.idt_plate import plate_serialization

        self.assertTrue(hasattr(plate_serialization, "APP_SEQUENCE_NAME_MAX_LENGTH"))
        self.assertEqual(plate_serialization.APP_SEQUENCE_NAME_MAX_LENGTH, 50)
        self.assertFalse(hasattr(plate_serialization, "MAX_SEQUENCE_NAME_LENGTH"))
        self.assertFalse(hasattr(plate_serialization, "IDT_SEQUENCE_NAME_MAX_LENGTH"))

    def test_module_does_not_claim_an_idt_official_length_limit(self) -> None:
        from split_probe_designer.export.idt_plate import plate_serialization

        source = Path(plate_serialization.__file__).read_text(encoding="utf-8")
        normalized = " ".join(source.split())
        self.assertNotIn("IDT official", normalized)
        self.assertNotIn("official IDT", normalized)
        self.assertIn("application-defined conservative maximum", normalized)
        # Confirmed-vs-unconfirmed facts must both be stated explicitly.
        self.assertIn("Well Position", normalized)
        self.assertIn("NOT independently confirmed", normalized)


class MissingOpenpyxlImportErrorTests(unittest.TestCase):
    """[P326C/P326D] item 3: importing the XLSX-specific backend module
    without openpyxl installed must raise an explicit, actionable
    ImportError -- never a bare traceback from inside openpyxl's own
    import machinery. [P326D] The message no longer points at the
    runtime audit as the fix (openpyxl is an optional feature dependency
    now, not something the audit blocks on) -- it points at how to
    actually install it, and notes CSV/TSV need no such install."""

    def test_import_without_openpyxl_raises_actionable_import_error(self) -> None:
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with self.assertRaises(ImportError) as ctx:
                importlib.reload(idt_workbook_module)
        message = str(ctx.exception)
        self.assertIn("openpyxl", message)
        self.assertIn("requirements.txt", message)
        self.assertIn("CSV/TSV", message)
        # Restore the real module state for every subsequent test in this process.
        importlib.reload(idt_workbook_module)


class CliTests(unittest.TestCase):
    """[P326D] --output is now a filename STEM (no extension); the actual
    filename(s) depend on --format. xlsx remains the default format."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp_path = Path(self._tmpdir.name)

    def _run_cli(self, args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            capture_output=True,
            text=True,
            cwd=str(self.tmp_path),
        )

    def test_28_cli_positional_mode(self) -> None:
        fasta_a = self.tmp_path / "geneA.fasta"
        fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 2)), encoding="utf-8")
        output_stem = self.tmp_path / "out"

        result = self._run_cli([str(fasta_a), "--format", "xlsx", "--output", str(output_stem)])

        self.assertEqual(result.returncode, 0, result.stderr)
        xlsx_path = output_stem.parent / f"{output_stem.name}.xlsx"
        self.assertTrue(xlsx_path.exists())
        self.assertTrue(manifest_output_path(output_stem).exists())

    def test_29_cli_directory_mode(self) -> None:
        (self.tmp_path / "fastas").mkdir()
        (self.tmp_path / "fastas" / "geneA.fasta").write_text(
            _fasta_text(_n_pair_target_lines("geneA", 2)), encoding="utf-8"
        )
        (self.tmp_path / "fastas" / "geneB.fasta").write_text(
            _fasta_text(_n_pair_target_lines("geneB", 2, target_id="T002")), encoding="utf-8"
        )
        output_stem = self.tmp_path / "out"

        result = self._run_cli(
            ["--input-dir", str(self.tmp_path / "fastas"), "--glob", "*.fasta", "--output", str(output_stem)]
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((output_stem.parent / f"{output_stem.name}.xlsx").exists())

    def test_30_dry_run_prints_summary_and_writes_nothing(self) -> None:
        fasta_a = self.tmp_path / "geneA.fasta"
        fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 14)), encoding="utf-8")
        output_stem = self.tmp_path / "out"

        result = self._run_cli([str(fasta_a), "--output", str(output_stem), "--dry-run"])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((output_stem.parent / f"{output_stem.name}.xlsx").exists())
        self.assertFalse(list(self.tmp_path.glob("out_Plate_*")))
        self.assertIn("Plate_01", result.stdout)
        self.assertIn("geneA", result.stdout)
        self.assertIn("total pairs: 14", result.stdout)
        self.assertIn("total oligos: 28", result.stdout)
        self.assertIn("total plates: 1", result.stdout)

    def test_dry_run_is_format_independent(self) -> None:
        # [P326D] item 7: --dry-run behavior/output must not change with --format.
        fasta_a = self.tmp_path / "geneA.fasta"
        fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 14)), encoding="utf-8")
        output_stem = self.tmp_path / "out"

        xlsx_result = self._run_cli([str(fasta_a), "--output", str(output_stem), "--format", "xlsx", "--dry-run"])
        csv_result = self._run_cli([str(fasta_a), "--output", str(output_stem), "--format", "csv", "--dry-run"])
        tsv_result = self._run_cli([str(fasta_a), "--output", str(output_stem), "--format", "tsv", "--dry-run"])

        self.assertEqual(xlsx_result.stdout, csv_result.stdout)
        self.assertEqual(xlsx_result.stdout, tsv_result.stdout)
        self.assertFalse(list(self.tmp_path.iterdir()) != [fasta_a], "dry-run must write nothing")

    def test_cli_missing_candidate_id_exits_nonzero(self) -> None:
        fasta_a = self.tmp_path / "bad.fasta"
        fasta_a.write_text(">geneA|rank=1|P1\nACGTACGTACGTACGTACGT\n", encoding="utf-8")
        output_stem = self.tmp_path / "out"

        result = self._run_cli([str(fasta_a), "--output", str(output_stem)])

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ERROR", result.stderr)
        self.assertFalse((output_stem.parent / f"{output_stem.name}.xlsx").exists())

    def test_cli_format_csv_end_to_end(self) -> None:
        fasta_a = self.tmp_path / "geneA.fasta"
        fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 2)), encoding="utf-8")
        output_stem = self.tmp_path / "out"

        result = self._run_cli([str(fasta_a), "--format", "csv", "--output", str(output_stem)])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.tmp_path / "out_Plate_01.csv").exists())
        self.assertTrue(manifest_output_path(output_stem).exists())
        self.assertFalse((self.tmp_path / "out.xlsx").exists())

    def test_cli_format_tsv_end_to_end(self) -> None:
        fasta_a = self.tmp_path / "geneA.fasta"
        fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 2)), encoding="utf-8")
        output_stem = self.tmp_path / "out"

        result = self._run_cli([str(fasta_a), "--format", "tsv", "--output", str(output_stem)])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.tmp_path / "out_Plate_01.tsv").exists())
        self.assertTrue(manifest_output_path(output_stem).exists())


class DelimitedWriterTests(unittest.TestCase):
    """[P326D] items 1-9: CSV/TSV writer, stdlib csv only."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp_path = Path(self._tmpdir.name)

    def test_1_csv_single_plate(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="csv")
        self.assertEqual([p.name for p in written], ["out_Plate_01.csv"])
        self.assertTrue(written[0].exists())

    def test_2_csv_multiple_plates(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="csv")
        self.assertEqual([p.name for p in written], ["out_Plate_01.csv", "out_Plate_02.csv"])
        for path in written:
            self.assertTrue(path.exists())

    def test_3_tsv_single_plate(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="tsv")
        self.assertEqual([p.name for p in written], ["out_Plate_01.tsv"])

    def test_4_tsv_multiple_plates(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="tsv")
        self.assertEqual([p.name for p in written], ["out_Plate_01.tsv", "out_Plate_02.tsv"])

    def test_5_csv_header_row_exact(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 1))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="csv")
        with open(written[0], newline="", encoding="utf-8") as handle:
            header = next(csv.reader(handle))
        self.assertEqual(header, ["Well Position", "Sequence Name", "Sequence"])

    def test_6_tsv_header_row_exact(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 1))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="tsv")
        with open(written[0], newline="", encoding="utf-8") as handle:
            header = next(csv.reader(handle, delimiter="\t"))
        self.assertEqual(header, ["Well Position", "Sequence Name", "Sequence"])

    def test_7_delimited_only_occupied_wells_written(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 3))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="csv")
        with open(written[0], newline="", encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(len(rows) - 1, 6)  # 3 pairs * 2 oligos, header excluded

    def test_8_csv_roundtrip_with_stdlib_csv_reader(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="csv")
        with open(written[0], newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["Well Position"], "A1")
        self.assertEqual(rows[0]["Sequence"], assignments[0].sequence)

    def test_9_tsv_roundtrip_with_stdlib_csv_reader(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        written = write_idt_delimited(assignments, self.tmp_path / "out", fmt="tsv")
        with open(written[0], newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["Well Position"], "A1")

    def test_invalid_format_raises(self) -> None:
        with self.assertRaises(ValueError):
            write_idt_delimited([], self.tmp_path / "out", fmt="json")


class OpenpyxlBoundaryTests(unittest.TestCase):
    """[P326D] items 10-12: the openpyxl import boundary."""

    def test_10_csv_and_tsv_work_without_openpyxl(self) -> None:
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with tempfile.TemporaryDirectory() as tmpdir:
                text = _fasta_text(_n_pair_target_lines("geneA", 2))
                groups = build_target_groups_from_text(text)
                assignments = assign_unique_sequence_names(assign_wells(groups))
                for fmt in ("csv", "tsv"):
                    written = write_idt_delimited(assignments, Path(tmpdir) / f"out_{fmt}", fmt=fmt)
                    self.assertTrue(all(path.exists() for path in written))

    def test_11_xlsx_without_openpyxl_raises_explicit_error(self) -> None:
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with self.assertRaises(ImportError) as ctx:
                importlib.reload(idt_workbook_module)
            self.assertIn("openpyxl", str(ctx.exception))
        importlib.reload(idt_workbook_module)

    def test_11b_cli_xlsx_without_openpyxl_reports_clean_error_no_traceback(self) -> None:
        # Three separate caches must all be cleared to genuinely force a
        # fresh "is openpyxl available" check, exactly like a new process
        # would see -- otherwise this test would just be exercising
        # whichever of these caches happened to already be warm from an
        # earlier test in this same process, not the real code path:
        #   1. __init__.py's own __getattr__ cache (globals()[name] = value
        #      the first time write_idt_workbook resolves -- see that
        #      module's own comment).
        #   2. sys.modules['...idt_plate.idt_workbook'] -- Python does not
        #      re-execute an already-imported module's body.
        #   3. The idt_plate PACKAGE's own `idt_workbook` submodule
        #      attribute -- `import package.submodule` also sets
        #      `submodule` as an attribute on `package` as a side effect
        #      (independent of sys.modules), and `from package import
        #      submodule` resolves via that attribute first if present,
        #      bypassing sys.modules entirely.
        import split_probe_designer.export.idt_plate as pkg

        cli = _load_cli_module()
        idt_workbook_name = "split_probe_designer.export.idt_plate.idt_workbook"
        saved_cached_attr = pkg.__dict__.pop("write_idt_workbook", None)
        saved_submodule_attr = pkg.__dict__.pop("idt_workbook", None)
        saved_module = sys.modules.pop(idt_workbook_name, None)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_path = Path(tmpdir)
                fasta_a = tmp_path / "geneA.fasta"
                fasta_a.write_text(_fasta_text(_n_pair_target_lines("geneA", 1)), encoding="utf-8")
                with mock.patch.dict(sys.modules, {"openpyxl": None}):
                    exit_code = cli.main(
                        [str(fasta_a), "--format", "xlsx", "--output", str(tmp_path / "out")]
                    )
                self.assertEqual(exit_code, 1)
                self.assertFalse((tmp_path / "out.xlsx").exists())
        finally:
            if saved_module is not None:
                sys.modules[idt_workbook_name] = saved_module
            if saved_submodule_attr is not None:
                pkg.idt_workbook = saved_submodule_attr
            if saved_cached_attr is not None:
                pkg.write_idt_workbook = saved_cached_attr

    def test_12_package_import_without_openpyxl_succeeds(self) -> None:
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            import split_probe_designer.export.idt_plate as pkg

            importlib.reload(pkg)
            # Bare package import must not itself have imported openpyxl.
            self.assertIsNone(sys.modules.get("openpyxl"))
        import split_probe_designer.export.idt_plate as pkg

        importlib.reload(pkg)


class CrossFormatConsistencyTests(unittest.TestCase):
    """[P326D] items 13-17: xlsx/csv/tsv must serialize the identical
    layout -- assign_wells(...) is the sole source of truth, writers only
    serialize."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp_path = Path(self._tmpdir.name)

    def _rows_from_csv(self, path: Path, delimiter: str) -> list[tuple[str, str, str]]:
        with open(path, newline="", encoding="utf-8") as handle:
            rows = list(csv.reader(handle, delimiter=delimiter))
        return [tuple(row) for row in rows[1:]]

    def _assert_identical_across_formats(self, assignments) -> None:
        xlsx_path = self.tmp_path / "cmp.xlsx"
        write_idt_workbook(assignments, xlsx_path)
        xlsx_rows = read_idt_workbook(xlsx_path)

        csv_paths = write_idt_delimited(assignments, self.tmp_path / "cmp_csv", fmt="csv")
        tsv_paths = write_idt_delimited(assignments, self.tmp_path / "cmp_tsv", fmt="tsv")

        self.assertEqual(len(xlsx_rows), len(csv_paths))
        self.assertEqual(len(xlsx_rows), len(tsv_paths))

        for plate_name, csv_path, tsv_path in zip(sorted(xlsx_rows), csv_paths, tsv_paths):
            csv_rows = self._rows_from_csv(csv_path, ",")
            tsv_rows = self._rows_from_csv(tsv_path, "\t")
            self.assertEqual(list(xlsx_rows[plate_name]), csv_rows)
            self.assertEqual(list(xlsx_rows[plate_name]), tsv_rows)

    def test_14_manifest_identical_regardless_of_output_format(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 14))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))

        manifest_xlsx = self.tmp_path / "xlsx_manifest.csv"
        manifest_csv = self.tmp_path / "csv_manifest.csv"
        manifest_tsv = self.tmp_path / "tsv_manifest.csv"
        write_manifest_csv(assignments, manifest_xlsx)
        write_manifest_csv(assignments, manifest_csv)
        write_manifest_csv(assignments, manifest_tsv)

        self.assertEqual(manifest_xlsx.read_text(), manifest_csv.read_text())
        self.assertEqual(manifest_xlsx.read_text(), manifest_tsv.read_text())

    def test_15_delimited_output_naming_deterministic(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 20))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        first = write_idt_delimited(assignments, self.tmp_path / "det1", fmt="csv")
        second = write_idt_delimited(assignments, self.tmp_path / "det2", fmt="csv")
        self.assertEqual(
            [p.name.replace("det1", "X") for p in first],
            [p.name.replace("det2", "X") for p in second],
        )

    def test_16_fourteen_plus_five_pair_layout_identical_across_formats(self) -> None:
        text = _fasta_text(
            _n_pair_target_lines("geneA", 14),
            _n_pair_target_lines("geneB", 5, target_id="T002"),
        )
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        self._assert_identical_across_formats(assignments)

    def test_17_fifty_six_pair_cross_plate_layout_identical_across_formats(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        self._assert_identical_across_formats(assignments)

    def test_18_xlsx_bytes_are_deterministic_across_time_separated_writes(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 56))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        first = self.tmp_path / "first.xlsx"
        second = self.tmp_path / "second.xlsx"

        write_idt_workbook(assignments, first)
        time.sleep(2.1)
        write_idt_workbook(assignments, second)

        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(read_idt_workbook(first), read_idt_workbook(second))
        with zipfile.ZipFile(first) as archive:
            self.assertTrue(archive.infolist())
            self.assertTrue(all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist()))
            core = archive.read("docProps/core.xml")
            self.assertEqual(core.count(b"1980-01-01T00:00:00Z"), 2)

    def test_19_changed_xlsx_input_changes_bytes_and_content(self) -> None:
        text = _fasta_text(_n_pair_target_lines("geneA", 2))
        groups = build_target_groups_from_text(text)
        assignments = assign_unique_sequence_names(assign_wells(groups))
        changed = list(assignments)
        replacement = "C" if changed[0].sequence[0] != "C" else "A"
        changed[0] = dataclasses.replace(changed[0], sequence=replacement + changed[0].sequence[1:])
        first = self.tmp_path / "first.xlsx"
        second = self.tmp_path / "changed.xlsx"

        write_idt_workbook(assignments, first)
        write_idt_workbook(changed, second)

        self.assertNotEqual(first.read_bytes(), second.read_bytes())
        self.assertNotEqual(read_idt_workbook(first), read_idt_workbook(second))


if __name__ == "__main__":
    unittest.main()
