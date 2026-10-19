from __future__ import annotations

import hashlib
import subprocess
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from split_probe_designer.full_probe_qc import rnastructure_adapter as adapter
from split_probe_designer.full_probe_qc.rnastructure_adapter import _parse_energy_file
from split_probe_designer.jobs import structure_selection as selection


class StrictEfn2ParserTests(unittest.TestCase):
    VALID = {
        "negative": ("Structure: 1   Energy = -5.3\n", -5.3),
        "positive": ("Structure: 1 Energy = +1.25\n", 1.25),
        "zero": ("Structure: 1 Energy = 0.0\n", 0.0),
        "exponent": ("Structure: 1 Energy = -1.2e-3\n", -0.0012),
    }
    INVALID = {
        "nan_lower": "Structure: 1 Energy = nan\n",
        "nan_mixed": "Structure: 1 Energy = NaN\n",
        "inf": "Structure: 1 Energy = inf\n",
        "negative_inf": "Structure: 1 Energy = -inf\n",
        "infinity": "Structure: 1 Energy = Infinity\n",
        "nonnumeric": "Structure: 1 Energy = abc\n",
        "empty_field": "Structure: 1 Energy =\n",
        "missing_field": "Structure: 1\n",
        "structure_index_only": "Structure: 1\n",
        "multiple_records": "Structure: 1 Energy = -1.0\nStructure: 2 Energy = -0.5\n",
        "unrelated_numbers": "Structure: 1 temperature 310.15\n",
        "truncated": "Structure: 1 Ene",
        "malformed": "energy -1.0",
        "unsupported_structure": "Structure: 2 Energy = -1.0\n",
        "trailing_diagnostic": "Structure: 1 Energy = -1.0 kcal/mol\n",
    }

    def _parse(self, text: str) -> float:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "energy.txt"
            path.write_text(text, encoding="utf-8")
            return _parse_energy_file(path)

    def test_finite_single_structure_records(self):
        for name, (text, expected) in self.VALID.items():
            with self.subTest(name=name):
                self.assertEqual(self._parse(text), expected)

    def test_malformed_ambiguous_and_nonfinite_records_are_rejected(self):
        for name, text in self.INVALID.items():
            with self.subTest(name=name):
                with self.assertRaises(RuntimeError):
                    self._parse(text)

    def test_empty_file_and_missing_file_are_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "energy.txt"
            path.write_text("", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                _parse_energy_file(path)
            path.unlink()
            with self.assertRaises(RuntimeError):
                _parse_energy_file(path)


class Efn2VerifierTests(unittest.TestCase):
    @staticmethod
    def _fixture(energy_text="Structure: 1 Energy = -1.1\n"):
        sequence = "ACGT"
        ct = "   4 ENERGY = -1.2 probe\n1 A 0 2 4 1\n2 C 1 3 0 2\n3 G 2 4 0 3\n4 T 3 0 1 4\n"
        detail = {
            "status": "ok", "probe_id": "probe", "probe_seq_full": sequence,
            "fold_executable": "/qualified/Fold", "efn2_executable": "/qualified/efn2",
            "datapath": {"path": "/qualified/data"}, "temperature_kelvin": 310.15,
            "ct_text": ct, "energy_text": energy_text,
            "ct_sha256": hashlib.sha256(ct.encode()).hexdigest(),
            "energy_sha256": hashlib.sha256(energy_text.encode()).hexdigest(),
            "authoritative_energy_source": "efn2_simple_ct_recalculation",
            "fold_header_energy_kcal_mol": -1.2, "efn2_energy_kcal_mol": -1.1,
            "fold_efn2_delta_kcal_mol": 0.1,
            "structure_dot_bracket": "(..)",
        }
        result = {
            "engine": "rnastructure", "probe_id": "probe", "mfe_kcal_mol": -1.1,
            "score_raw": 1.1, "penalty": 1.1, "structure_dot_bracket": "(..)",
            "paired_count": 2, "unpaired_count": 2, "paired_fraction": 0.5,
            "max_stem_bp": 1, "max_loop_nt": 2, "alert_level": "info",
            "detail_json": detail,
        }
        contract = {
            "structure_qc_mode": "rnastructure", "fold_executable": "/qualified/Fold",
            "efn2_executable": "/qualified/efn2", "datapath": {"path": "/qualified/data"},
            "warn_threshold": 3.0, "reject_threshold": 8.0,
        }
        return result, contract, sequence

    def test_valid_record_is_accepted(self):
        result, contract, sequence = self._fixture()
        self.assertEqual(selection.validate_rnastructure_single(result, sequence, contract), "PASS")

    def test_coordinated_resealed_forgery_is_rejected(self):
        for forged in (
            "Structure: 1 Energy = nan\n",
            "Structure: 1 Energy = Infinity\n",
            "Structure: 1 Energy =\n",
            "Structure: 1\n",
        ):
            with self.subTest(forged=forged.strip()):
                result, contract, sequence = self._fixture(forged)
                # Simulate coordinated DB/provenance edits and manifest resealing.
                result["mfe_kcal_mol"] = 1.0
                result["score_raw"] = result["penalty"] = 0.0
                result["alert_level"] = "none"
                result["detail_json"]["efn2_energy_kcal_mol"] = 1.0
                result["detail_json"]["fold_efn2_delta_kcal_mol"] = 2.2
                with self.assertRaises(selection.StructureSelectionError):
                    selection.validate_rnastructure_single(result, sequence, contract)


class MalformedEfn2PipelineTests(unittest.TestCase):
    def test_adapter_never_converts_malformed_energy_to_success(self):
        malformed_outputs = (
            "Structure: 1 Energy = nan\n",
            "Structure: 1 Energy = Infinity\n",
            "Structure: 1 Energy =\n",
            "Structure: 1\n",
        )
        for malformed in malformed_outputs:
            with self.subTest(malformed=malformed.strip()), TemporaryDirectory() as tmp:
                def fake_run(command, *, generated_files=(), **_kwargs):
                    output = generated_files[0]
                    if output.suffix == ".ct":
                        output.write_text(
                            "   4 ENERGY = -1.2 probe\n"
                            "1 A 0 2 4 1\n2 C 1 3 0 2\n"
                            "3 G 2 4 0 3\n4 T 3 0 1 4\n",
                            encoding="utf-8",
                        )
                    else:
                        output.write_text(malformed, encoding="utf-8")
                    return subprocess.CompletedProcess(command, 0, "", "")

                environment = {
                    "Fold": "/qualified/Fold", "efn2": "/qualified/efn2",
                    "DATAPATH": {"path": "/qualified/data", "sha256": "a" * 64,
                                 "file_count": 4, "files": []},
                }
                with patch.object(adapter, "resolve_execution_environment", return_value=environment), \
                        patch.object(adapter, "_run_command", side_effect=fake_run):
                    result = adapter.evaluate_single_impl(
                        probe_id="probe", probe_seq_full="ACGT", work_dir=Path(tmp), config={}
                    )
                self.assertEqual(result["detail_json"]["status"], "error")
                self.assertIsNone(result["mfe_kcal_mol"])
                self.assertEqual(result["alert_level"], "error")
                self.assertIn("energy output", result["summary"])


@unittest.skipUnless(find_spec("PyQt5") is not None, "PyQt5 is not installed")
class GuiScoringDescriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_scoring_description_distinguishes_score_rejection_and_reselection(self):
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
        with TemporaryDirectory() as tmp:
            dialog = DesignParametersDialog(db_path=Path(tmp) / "assets.sqlite3")
            text = dialog.scoring_explanation_label.text()
            self.assertIn("does not modify this base selection score", text)
            self.assertIn("rejection and R5 reselection may change", text)
            self.assertIn("structure_adjusted_score", text)
            self.assertIn("Engine = None skips Structure QC", text)


if __name__ == "__main__":
    unittest.main()
