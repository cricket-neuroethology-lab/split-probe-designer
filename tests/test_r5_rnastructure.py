from __future__ import annotations

import gzip
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.full_probe_qc import rnastructure_adapter as adapter
from split_probe_designer.jobs import structure_selection as selection
from split_probe_designer.provenance import TOOL_CAPTURE_ROOT, run_recorded


class R5RNAstructureTests(unittest.TestCase):
    def test_datapath_requires_dna_parameter_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "exe" / "Fold"
            exe.parent.mkdir()
            exe.write_text("tool")
            exe.chmod(0o755)
            (root / "data_tables").mkdir()
            with self.assertRaisesRegex(RuntimeError, "missing DNA parameters"):
                adapter._datapath_identity({}, str(exe))

    def test_generated_output_is_retained_by_tool_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tool_invocations.json").write_text('{"tools":{},"calls":[]}')
            output = root / "generated.txt"
            command = ["/bin/sh", "-c", f"printf evidence > {output}"]
            token = TOOL_CAPTURE_ROOT.set(root)
            try:
                result = run_recorded(command, capture_output=True, text=True, check=False,
                                      _capture_output_files=(output,),
                                      _record_environment={"DATAPATH": "/qualified/data"})
            finally:
                TOOL_CAPTURE_ROOT.reset(token)
            self.assertEqual(result.returncode, 0)
            call = json.loads((root / "tool_invocations.json").read_text())["calls"][0]
            self.assertEqual(call["environment"]["DATAPATH"], "/qualified/data")
            retained = root / call["generated_files"][0]["path"]
            self.assertEqual(gzip.decompress(retained.read_bytes()), b"evidence")

    def test_adapter_timeout_is_an_error_not_zero_score(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            adapter, "resolve_execution_environment",
            return_value={"Fold": "/qualified/Fold", "efn2": "/qualified/efn2",
                          "DATAPATH": {"path": "/qualified/data", "sha256": "a" * 64,
                                       "file_count": 4, "files": []}},
        ), patch.object(adapter, "_run_command", side_effect=subprocess.TimeoutExpired(["Fold"], 1)):
            result = adapter.evaluate_single_impl(
                probe_id="probe", probe_seq_full="ACGTACGT", work_dir=Path(tmp),
                config={"timeout_seconds": 1},
            )
            self.assertEqual(result["detail_json"]["status"], "error")
            self.assertIsNone(result["mfe_kcal_mol"])

    def test_rnastructure_raw_output_mutation_is_rejected(self):
        sequence = "ACGT"
        ct = "   4 ENERGY = -1.0 probe\n1 A 0 2 4 1\n2 C 1 3 0 2\n3 G 2 4 0 3\n4 T 3 0 1 4\n"
        energy = "Structure: 1 Energy = -1.0\n"
        import hashlib
        detail = {
            "status": "ok", "probe_id": "probe", "probe_seq_full": sequence,
            "fold_executable": "/qualified/Fold", "efn2_executable": "/qualified/efn2",
            "datapath": {"path": "/qualified/data"}, "temperature_kelvin": 310.15,
            "ct_text": ct, "energy_text": energy,
            "ct_sha256": hashlib.sha256(ct.encode()).hexdigest(),
            "energy_sha256": hashlib.sha256(energy.encode()).hexdigest(),
        }
        result = {"engine": "rnastructure", "probe_id": "probe", "mfe_kcal_mol": -1.0,
                  "score_raw": 1.0, "penalty": 1.0, "structure_dot_bracket": "(..)",
                  "paired_count": 2, "unpaired_count": 2, "paired_fraction": 0.5,
                  "max_stem_bp": 1, "max_loop_nt": 2, "alert_level": "info",
                  "detail_json": detail}
        contract = {"structure_qc_mode": "rnastructure", "fold_executable": "/qualified/Fold",
                    "efn2_executable": "/qualified/efn2", "datapath": {"path": "/qualified/data"},
                    "warn_threshold": 3.0, "reject_threshold": 8.0}
        self.assertEqual(selection.validate_rnastructure_single(result, sequence, contract), "PASS")
        result["detail_json"]["energy_text"] += "tampered"
        with self.assertRaises(selection.StructureSelectionError):
            selection.validate_rnastructure_single(result, sequence, contract)


if __name__ == "__main__":
    unittest.main()
