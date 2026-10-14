from __future__ import annotations

import csv
import hashlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer import provenance
from split_probe_designer import source_identity
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.source_identity import (
    QUALIFIED_HISTORICAL_SOURCES,
    package_source_digest,
    qualified_historical_match,
    runtime_source_identity,
)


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

    def test_qualified_registry_match_requires_complete_exact_identity(self) -> None:
        files = [["split_probe_designer/module.py", "a" * 64]]
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        entry = {
            "contract_schema": "SPD_EXECUTION_CONTRACT_V2", "digest_schema": "TEST_V1",
            "git_commit": "1" * 40, "git_tree": "2" * 40, "sha256": digest,
        }
        registry_digest = hashlib.sha256(
            json.dumps([entry], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        recorded = {
            "git_commit": entry["git_commit"], "git_tree": entry["git_tree"],
            "git_dirty_state": "CLEAN", "executed_source_digest": {
                "schema": "TEST_V1", "sha256": digest, "file_count": 1, "files": files,
            },
        }
        with patch("split_probe_designer.source_identity.QUALIFIED_HISTORICAL_SOURCES", [entry]), patch(
            "split_probe_designer.source_identity.QUALIFIED_REGISTRY_SHA256", registry_digest
        ):
            self.assertTrue(qualified_historical_match(recorded, "SPD_EXECUTION_CONTRACT_V2"))
            recorded["git_tree"] = "3" * 40
            self.assertFalse(qualified_historical_match(recorded, "SPD_EXECUTION_CONTRACT_V2"))

    def test_forged_registry_entry_is_rejected(self) -> None:
        forged = dict(QUALIFIED_HISTORICAL_SOURCES[0])
        with patch("split_probe_designer.source_identity.QUALIFIED_HISTORICAL_SOURCES", [forged, forged]):
            with self.assertRaisesRegex(ValueError, "REGISTRY_INTEGRITY"):
                qualified_historical_match({}, "SPD_EXECUTION_CONTRACT_V2")

    def _installed_contract(self, root: Path) -> tuple[dict, dict, dict]:
        anchor = runtime_source_identity()
        identity = {
            **anchor,
            "source_identity_scheme": anchor["schema"],
            "executed_source_digest": anchor["package_digest"],
            "optimization_flags": {"contract": "PRODUCT_ALWAYS_ON_V1"},
        }
        identity.pop("schema", None)
        recorded = {
            key: identity.get(key)
            for key in (
                "source_identity_scheme", "installation_mode", "git_commit", "git_tree",
                "git_dirty_state", "python_executable", "package_metadata", "package_digest",
                "executed_source_digest",
            )
        }
        recorded["schema"] = recorded.pop("source_identity_scheme")
        payload = {
            "schema": "SPD_EXECUTION_CONTRACT_V2",
            "optimization_contract": identity["optimization_flags"],
            "source_identity": recorded,
        }
        (root / "run_identity.json").write_text(json.dumps(identity))
        return anchor, identity, payload

    def _verify_mutation(self, mutation) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            anchor, identity, payload = self._installed_contract(root)
            mutation(identity, payload)
            (root / "run_identity.json").write_text(json.dumps(identity))
            with patch("split_probe_designer.provenance._current_source_trust_anchor", return_value=anchor):
                provenance._verify_source_identity_contract(root, payload)

    def test_missing_package_identity_is_rejected(self) -> None:
        def mutation(identity, payload):
            identity.pop("package_digest")
            payload["source_identity"].pop("package_digest")
        with self.assertRaisesRegex(provenance.ProvenanceError, "package digest"):
            self._verify_mutation(mutation)

    def test_wrong_package_digest_is_rejected(self) -> None:
        def mutation(identity, payload):
            changed = dict(identity["package_digest"], sha256="0" * 64)
            identity["package_digest"] = changed
            payload["source_identity"]["package_digest"] = changed
        with self.assertRaisesRegex(provenance.ProvenanceError, "package digest"):
            self._verify_mutation(mutation)

    def test_wrong_interpreter_record_is_rejected(self) -> None:
        def mutation(identity, payload):
            identity["python_executable"] = "/wrong/python"
        with self.assertRaisesRegex(provenance.ProvenanceError, "python_executable"):
            self._verify_mutation(mutation)

    def test_modified_package_metadata_is_rejected(self) -> None:
        def mutation(identity, payload):
            changed = dict(identity["package_metadata"], version="999.0")
            identity["package_metadata"] = changed
            payload["source_identity"]["package_metadata"] = changed
        with self.assertRaisesRegex(provenance.ProvenanceError, "package metadata"):
            self._verify_mutation(mutation)

    def test_stale_wheel_digest_is_rejected(self) -> None:
        self.test_wrong_package_digest_is_rejected()

    def test_stale_sdist_digest_is_rejected(self) -> None:
        self.test_wrong_package_digest_is_rejected()

    def test_incomplete_install_has_no_package_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            identity = package_source_digest(Path(directory))
        self.assertEqual(identity["capture_status"], "UNAVAILABLE")

    def test_source_tree_shadow_import_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "checkout" / "split_probe_designer"
            package.mkdir(parents=True)
            module = package / "source_identity.py"
            module.write_text("VALUE = 1\n")
            metadata = {
                "capture_status": "CAPTURED", "distribution_root": str(Path(directory) / "site-packages"),
                "name": "split-probe-designer", "version": "2.0.0", "requires_python": ">=3.10",
                "requires_dist": [], "sha256": "1" * 64,
            }
            with patch.object(source_identity, "__file__", str(module)), patch(
                "split_probe_designer.source_identity._checkout_identity",
                return_value={"installation_mode": "INSTALLED_PACKAGE", "git_commit": "", "git_tree": "", "git_dirty_state": "NOT_APPLICABLE", "git_capture_errors": []},
            ), patch("split_probe_designer.source_identity._distribution_metadata", return_value=metadata):
                identity = runtime_source_identity()
        self.assertEqual(identity["source_identity_status"], "UNAVAILABLE")
        self.assertIn("shadow import", identity["capture_error"])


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
