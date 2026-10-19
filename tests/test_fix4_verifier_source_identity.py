from __future__ import annotations

import csv
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer import provenance
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.source_identity import package_source_digest, runtime_source_identity


class Fix4SourceIdentityTests(unittest.TestCase):
    def test_worker_uses_shared_runtime_package_digest(self) -> None:
        self.assertEqual(worker._executed_source_digest(), runtime_source_identity()["package_digest"])

    def test_package_digest_changes_when_installed_module_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "module.py").write_text("VALUE = 1\n")
            before = package_source_digest(root)
            (root / "module.py").write_text("VALUE = 2\n")
            after = package_source_digest(root)
        self.assertNotEqual(before["sha256"], after["sha256"])


class Fix4FormatClassificationTests(unittest.TestCase):
    def test_genuine_legacy_without_optimized_signals_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            status = provenance.verify_execution_contract(
                Path(directory), run_id="R", artifacts=set(), run_status="completed"
            )
        self.assertEqual(status, "LEGACY_OR_NOT_RECORDED")

    def test_stage_a_artifact_prevents_legacy_downgrade(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "preblast_tm_first.tsv").write_text("candidate_id\tdecision\nC\tREJECT\n")
            with self.assertRaisesRegex(provenance.ProvenanceError, "optimized-format"):
                provenance.verify_execution_contract(
                    root, run_id="R", artifacts={"preblast_tm_first.tsv"}, run_status="completed"
                )


class Fix4IndependentStageATests(unittest.TestCase):
    SETTINGS = {
        "mv_conc": 50.0,
        "dv_conc": 1.5,
        "dntp_conc": 0.6,
        "dna_conc": 50.0,
        "tm_method": "santalucia",
        "salt_corrections_method": "santalucia",
    }

    def _fixture(self, root: Path, *, decision: str = "REJECT", left_tm: str = "62.0") -> dict:
        candidate = {
            "candidate_id": "C1",
            "target_id": "T1",
            "anchor_id": "A1",
            "left_len_nt": "4",
            "right_len_nt": "4",
            "left_target_seq": "AAAA",
            "right_target_seq": "CCCC",
            "left_seq": "TTTT",
            "right_seq": "GGGG",
            "pass_pair": "1",
        }
        with (root / "split_probe_children.tsv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(candidate), delimiter="\t")
            writer.writeheader()
            writer.writerow(candidate)
        context = {"design_defaults_snapshot": {"primer3": {
            "tm_min": 61.5, "tm_max": 66.5, "tm_formula": 1, "salt_corrections": 1,
            "salt_monovalent_mM": 50.0, "salt_divalent_mM": 1.5,
            "dntp_mM": 0.6, "dna_concentration_nM": 50.0,
        }}}
        (root / "run_context.json").write_text(json.dumps(context))
        summary = {
            "enabled": True, "policy": "CONSERVATIVE_PRIMER3_ARM_TM_V1",
            "tm_min": 61.5, "tm_max": 66.5, "settings": self.SETTINGS,
            "candidate_count": 1, "direct_tm_arm_sequence_count": 2,
            "direct_tm_error_count": 0, "rejected_count": 1,
            "fallthrough_count": 0, "ambiguous_count": 0,
            "rejected_candidate_ids": ["C1"],
        }
        (root / "preblast_tm_first_summary.json").write_text(json.dumps(summary))
        evidence = {
            "candidate_id": "C1", "target_id": "T1", "anchor_id": "A1",
            "left_len_nt": "4", "right_len_nt": "4", "left_tm": left_tm,
            "right_tm": "67.0", "decision": decision,
            "reason": "tm_first_right_out_of_range" if decision == "REJECT" else "tm_first_not_rejected",
            "primer3_error": "", "primer3_warning": "",
        }
        with (root / "preblast_tm_first.tsv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(evidence), delimiter="\t")
            writer.writeheader()
            writer.writerow(evidence)
        return {"C1": candidate}

    def _fake_primer3(self) -> types.ModuleType:
        module = types.ModuleType("primer3")
        module.calc_tm = lambda sequence, **settings: 62.0 if sequence == "TTTT" else 67.0
        return module

    def test_independent_recalculation_accepts_exact_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"primer3": self._fake_primer3()}):
            children = self._fixture(Path(directory))
            decisions = provenance._verify_stage_a_independently(Path(directory), children)
        self.assertEqual(decisions, {"C1": "REJECT"})

    def test_independent_recalculation_rejects_decision_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"primer3": self._fake_primer3()}):
            children = self._fixture(Path(directory), decision="FALLTHROUGH")
            with self.assertRaisesRegex(provenance.ProvenanceError, "decision differs"):
                provenance._verify_stage_a_independently(Path(directory), children)

    def test_independent_recalculation_rejects_tm_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"primer3": self._fake_primer3()}):
            children = self._fixture(Path(directory), left_tm="63.0")
            with self.assertRaisesRegex(provenance.ProvenanceError, "stored Tm differs"):
                provenance._verify_stage_a_independently(Path(directory), children)

    def test_independent_recalculation_rejects_arm_orientation_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"primer3": self._fake_primer3()}):
            children = self._fixture(Path(directory))
            children["C1"] = dict(children["C1"], left_seq="AAAA")
            with self.assertRaisesRegex(provenance.ProvenanceError, "inventory mismatch"):
                provenance._verify_stage_a_independently(Path(directory), children)


if __name__ == "__main__":
    unittest.main()
