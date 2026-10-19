from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from split_probe_designer.full_probe_qc.ct_validation import (
    CtValidationError,
    parse_ct_text,
)
from split_probe_designer.full_probe_qc.rnastructure_adapter import _parse_ct
from split_probe_designer.jobs import structure_selection


VALID_PAIRED = (
    "4 ENERGY = -1.2 probe\n"
    "1 A 0 2 4 1\n"
    "2 C 1 3 0 2\n"
    "3 G 2 4 0 3\n"
    "4 T 3 0 1 4\n"
)
VALID_UNPAIRED = (
    "4 probe\n"
    "1 A 0 2 0 1\n"
    "2 C 1 3 0 2\n"
    "3 G 2 4 0 3\n"
    "4 T 3 0 0 4\n"
)
REAL_RNASTRUCTURE_66 = (
    "   8  ENERGY = -0.3  real_probe\n"
    "    1 G       0    2    0    1\n"
    "    2 G       1    3    7    2\n"
    "    3 T       2    4    6    3\n"
    "    4 A       3    5    0    4\n"
    "    5 C       4    6    0    5\n"
    "    6 G       5    7    3    6\n"
    "    7 C       6    8    2    7\n"
    "    8 T       7    0    0    8\n"
)


def invalid_ct_cases():
    crossing = (
        "4 probe\n"
        "1 A 0 2 3 1\n"
        "2 C 1 3 4 2\n"
        "3 G 2 4 1 3\n"
        "4 T 3 0 2 4\n"
    )
    return {
        "self_pair": VALID_PAIRED.replace("1 A 0 2 4 1", "1 A 0 2 1 1"),
        "nonreciprocal": VALID_PAIRED.replace("4 T 3 0 1 4", "4 T 3 0 0 4"),
        "out_of_range": VALID_PAIRED.replace("1 A 0 2 4 1", "1 A 0 2 5 1"),
        "negative_pair": VALID_PAIRED.replace("2 C 1 3 0 2", "2 C 1 3 -1 2"),
        "duplicate_index": VALID_PAIRED.replace("2 C 1 3 0 2", "1 C 1 3 0 2"),
        "wrong_row_order": VALID_PAIRED.replace(
            "1 A 0 2 4 1\n2 C 1 3 0 2",
            "2 C 1 3 0 2\n1 A 0 2 4 1",
        ),
        "missing_row": VALID_PAIRED.replace("2 C 1 3 0 2\n", ""),
        "wrong_length": VALID_PAIRED.replace("4 ENERGY", "5 ENERGY"),
        "wrong_neighbor": VALID_PAIRED.replace("2 C 1 3 0 2", "2 C 0 3 0 2"),
        "wrong_natural_index": VALID_PAIRED.replace("2 C 1 3 0 2", "2 C 1 3 0 9"),
        "sequence_mismatch": VALID_PAIRED.replace("2 C 1 3 0 2", "2 G 1 3 0 2"),
        "truncated": VALID_PAIRED.rsplit("\n", 2)[0] + "\n",
        "extra_structure": VALID_PAIRED + VALID_PAIRED,
        "ambiguous_title": VALID_PAIRED.replace(
            "4 ENERGY = -1.2 probe", "4 ENERGY = -1.2"
        ),
        "malformed_integer": VALID_PAIRED.replace("2 C 1 3 0 2", "2 C one 3 0 2"),
        "extra_row_field": VALID_PAIRED.replace("2 C 1 3 0 2", "2 C 1 3 0 2 extra"),
        "crossing_pairs": crossing,
    }


def verifier_fixture(ct_text: str = VALID_PAIRED):
    energy_text = "Structure: 1 Energy = -1.1\n"
    detail = {
        "status": "ok",
        "probe_id": "probe",
        "probe_seq_full": "ACGT",
        "fold_executable": "/qualified/Fold",
        "efn2_executable": "/qualified/efn2",
        "datapath": {"path": "/qualified/data"},
        "temperature_kelvin": 310.15,
        "ct_text": ct_text,
        "energy_text": energy_text,
        "ct_sha256": hashlib.sha256(ct_text.encode()).hexdigest(),
        "energy_sha256": hashlib.sha256(energy_text.encode()).hexdigest(),
        "authoritative_energy_source": "efn2_simple_ct_recalculation",
        "fold_header_energy_kcal_mol": -1.2,
        "efn2_energy_kcal_mol": -1.1,
        "fold_efn2_delta_kcal_mol": 0.1,
        "structure_dot_bracket": "(..)",
    }
    result = {
        "engine": "rnastructure",
        "probe_id": "probe",
        "mfe_kcal_mol": -1.1,
        "score_raw": 1.1,
        "penalty": 1.1,
        "structure_dot_bracket": "(..)",
        "paired_count": 2,
        "unpaired_count": 2,
        "paired_fraction": 0.5,
        "max_stem_bp": 1,
        "max_loop_nt": 2,
        "alert_level": "info",
        "detail_json": detail,
    }
    contract = {
        "structure_qc_mode": "rnastructure",
        "fold_executable": "/qualified/Fold",
        "efn2_executable": "/qualified/efn2",
        "datapath": {"path": "/qualified/data"},
        "warn_threshold": 3.0,
        "reject_threshold": 8.0,
    }
    return result, contract


class CtParserContractTests(unittest.TestCase):
    def test_valid_unpaired_paired_and_real_rnastructure_66(self):
        cases = (
            (VALID_UNPAIRED, "ACGT", "probe", "....", None),
            (VALID_PAIRED, "ACGT", "probe", "(..)", -1.2),
            (REAL_RNASTRUCTURE_66, "GGTACGCT", "real_probe", ".((..)).", -0.3),
        )
        for text, sequence, title, dot, energy in cases:
            with self.subTest(title=title):
                parsed = parse_ct_text(text, sequence, expected_title=title)
                self.assertEqual(parsed.dot_bracket, dot)
                self.assertEqual(parsed.header_energy, energy)

    def test_required_malformed_structures_are_rejected(self):
        for name, text in invalid_ct_cases().items():
            with self.subTest(name=name), self.assertRaises(CtValidationError):
                parse_ct_text(text, "ACGT", expected_title="probe")

    def test_crossing_pairs_are_rejected_as_unrepresentable(self):
        crossing = (
            "4 crossing\n"
            "1 A 0 2 3 1\n"
            "2 C 1 3 4 2\n"
            "3 G 2 4 1 3\n"
            "4 T 3 0 2 4\n"
        )
        with self.assertRaisesRegex(CtValidationError, "crossing"):
            parse_ct_text(crossing, "ACGT", expected_title="crossing")


class ProducerCtValidationTests(unittest.TestCase):
    def test_producer_accepts_valid_ct_with_or_without_title_energy(self):
        for text, expected_dot, expected_energy in (
            (VALID_PAIRED, "(..)", -1.2),
            (VALID_UNPAIRED, "....", None),
        ):
            with self.subTest(expected_dot=expected_dot), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "single.ct"
                path.write_text(text, encoding="utf-8")
                self.assertEqual(
                    _parse_ct(path, "ACGT", "probe"),
                    (expected_dot, expected_energy),
                )

    def test_producer_rejects_self_pair_before_energy_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "single.ct"
            for name, text in invalid_ct_cases().items():
                with self.subTest(name=name):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(RuntimeError):
                        _parse_ct(path, "ACGT", "probe")


class VerifierCtReconstructionTests(unittest.TestCase):
    def test_verifier_reconstructs_valid_ct(self):
        result, contract = verifier_fixture()
        self.assertEqual(
            structure_selection.validate_rnastructure_single(result, "ACGT", contract),
            "PASS",
        )

    def test_verifier_rejects_coordinated_self_pair_reseal(self):
        for name, attacked in invalid_ct_cases().items():
            result, contract = verifier_fixture(attacked)
            with self.subTest(name=name), self.assertRaises(
                structure_selection.StructureSelectionError
            ):
                structure_selection.validate_rnastructure_single(result, "ACGT", contract)

    def test_verifier_rejects_ct_dot_bracket_mismatch(self):
        result, contract = verifier_fixture()
        forged = copy.deepcopy(result)
        forged["structure_dot_bracket"] = "...."
        forged["detail_json"]["structure_dot_bracket"] = "...."
        forged.update(
            paired_count=0,
            unpaired_count=4,
            paired_fraction=0.0,
            max_stem_bp=0,
            max_loop_nt=4,
        )
        with self.assertRaisesRegex(
            structure_selection.StructureSelectionError, "reconstruction mismatch"
        ):
            structure_selection.validate_rnastructure_single(forged, "ACGT", contract)

    def test_verifier_rejects_ambiguous_structure_selection(self):
        result, contract = verifier_fixture(VALID_PAIRED + VALID_PAIRED)
        with self.assertRaisesRegex(
            structure_selection.StructureSelectionError, "one complete structure"
        ):
            structure_selection.validate_rnastructure_single(result, "ACGT", contract)


if __name__ == "__main__":
    unittest.main()
