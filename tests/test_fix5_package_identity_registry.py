from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from split_probe_designer import qualified_registry, source_identity
from split_probe_designer.qualified_registry import RegistryError, RegistrySnapshot, load_registry


class Fix5CheckoutIdentityTests(unittest.TestCase):
    def test_checkout_never_reads_unrelated_distribution_metadata(self) -> None:
        checkout = {
            "identity_scheme": "GIT_CHECKOUT", "installation_mode": "GIT_CHECKOUT",
            "checkout_root": str(Path(__file__).resolve().parents[1]),
            "git_commit": "1" * 40, "git_tree": "2" * 40,
            "git_dirty_state": "CLEAN", "git_capture_errors": [],
        }
        with patch("split_probe_designer.source_identity._checkout_identity", return_value=checkout), patch(
            "split_probe_designer.source_identity._owning_distribution_metadata"
        ) as metadata:
            identity = source_identity.runtime_source_identity()
        metadata.assert_not_called()
        self.assertEqual(identity["identity_scheme"], "GIT_CHECKOUT")
        self.assertEqual(identity["package_metadata"]["capture_status"], "NOT_APPLICABLE_GIT_CHECKOUT")
        self.assertEqual(identity["source_identity_status"], "CAPTURED")

    def test_qualification_metadata_is_excluded_from_source_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "module.py").write_text("VALUE = 1\n")
            (root / "qualified_registry.py").write_text("REGISTRY = 1\n")
            (root / "qualified_source_registry.json").write_text('{"generation": 1}\n')
            before = source_identity.package_source_digest(root)
            (root / "qualified_registry.py").write_text("REGISTRY = 2\n")
            (root / "qualified_source_registry.json").write_text('{"generation": 2}\n')
            after = source_identity.package_source_digest(root)
        self.assertEqual(before["sha256"], after["sha256"])
        self.assertEqual(before["file_count"], 1)

    def test_missing_installed_owner_is_unavailable(self) -> None:
        installed = {
            "identity_scheme": "INSTALLED_PACKAGE", "installation_mode": "INSTALLED_PACKAGE",
            "checkout_root": "", "git_commit": "", "git_tree": "",
            "git_dirty_state": "NOT_APPLICABLE", "git_capture_errors": [],
        }
        unavailable = {
            "name": "split-probe-designer", "version": "", "requires_python": "",
            "requires_dist": [], "capture_status": "UNAVAILABLE",
            "capture_error": "no owning distribution",
        }
        with patch("split_probe_designer.source_identity._checkout_identity", return_value=installed), patch(
            "split_probe_designer.source_identity._owning_distribution_metadata", return_value=unavailable
        ):
            identity = source_identity.runtime_source_identity()
        self.assertEqual(identity["source_identity_status"], "UNAVAILABLE")
        self.assertIn("owning distribution", identity["capture_error"])

    def test_shadow_import_is_not_owned_by_unrelated_distribution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            distribution = SimpleNamespace(
                metadata={"Name": "split-probe-designer"},
                locate_file=lambda _name: root / "site-packages",
            )
            imported = root / "shadow" / "split_probe_designer"
            with patch("split_probe_designer.source_identity.importlib.metadata.distributions", return_value=[distribution]):
                metadata = source_identity._owning_distribution_metadata(imported)
        self.assertEqual(metadata["capture_status"], "UNAVAILABLE")
        self.assertIn("found 0", metadata["capture_error"])

    def test_modified_installed_module_changes_actual_imported_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / "module.py"
            module.write_text("VALUE = 1\n")
            before = source_identity.package_source_digest(root)
            module.write_text("VALUE = 2\n")
            after = source_identity.package_source_digest(root)
        self.assertNotEqual(before["sha256"], after["sha256"])


class Fix5RegistryTrustTests(unittest.TestCase):
    def _write_registry(self, root: Path, *, generation: int = 5) -> Path:
        payload = {
            "schema": qualified_registry.REGISTRY_SCHEMA,
            "generation": generation,
            "trust_boundary": "test",
            "entries": [{"release_id": "R", "qualification_status": "QUALIFIED"}],
        }
        path = root / "registry.json"
        path.write_text(json.dumps(payload, sort_keys=True) + "\n")
        return path

    def test_packaged_registry_is_valid(self) -> None:
        snapshot = load_registry()
        self.assertGreaterEqual(snapshot.payload["generation"], 5)
        self.assertEqual(len(snapshot.sha256), 64)

    def test_modified_registry_digest_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_registry(Path(directory))
            with self.assertRaisesRegex(RegistryError, "DIGEST_MISMATCH"):
                load_registry(path)

    def test_registry_rollback_is_rejected_even_with_matching_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_registry(Path(directory), generation=4)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with patch("split_probe_designer.qualified_registry.TRUSTED_REGISTRY_SHA256", digest):
                with self.assertRaisesRegex(RegistryError, "ROLLBACK"):
                    load_registry(path)

    def test_missing_registry_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RegistryError, "MISSING"):
                load_registry(Path(directory) / "missing.json")

    def test_release_check_fails_for_unregistered_current_digest(self) -> None:
        with patch("split_probe_designer.source_identity.verify_qualified_source", return_value={"status": "SOURCE_UNKNOWN"}):
            with self.assertRaisesRegex(RegistryError, "CURRENT_SOURCE_NOT_QUALIFIED:SOURCE_UNKNOWN"):
                source_identity.require_current_source_qualified()

    def test_release_check_rejects_metadata_claim_mismatch(self) -> None:
        with patch("split_probe_designer.source_identity.runtime_source_identity", return_value={"package_digest": {}}), patch(
            "split_probe_designer.source_identity.verify_qualified_source",
            return_value={"status": "SOURCE_MISMATCH", "reason": "metadata differs"},
        ):
            with self.assertRaisesRegex(RegistryError, "CURRENT_SOURCE_NOT_QUALIFIED:SOURCE_MISMATCH"):
                source_identity.require_current_source_qualified()

    def test_release_check_returns_verified_admission(self) -> None:
        identity = {"package_digest": {}}
        verified = {"status": "SOURCE_VERIFIED", "release_id": "TEST"}
        with patch("split_probe_designer.source_identity.runtime_source_identity", return_value=identity), patch(
            "split_probe_designer.source_identity.verify_qualified_source", return_value=verified
        ):
            result = source_identity.require_current_source_qualified()
        self.assertEqual(result["source_admission"], verified)


class Fix5QualifiedClaimsTests(unittest.TestCase):
    def _digest(self) -> dict:
        files = [["module.py", hashlib.sha256(b"source").hexdigest()]]
        return {
            "schema": "TEST_DIGEST_V1",
            "sha256": hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "file_count": 1, "files": files, "capture_status": "CAPTURED",
        }

    def _snapshot(self, digest: dict, *, scheme: str = "GIT_CHECKOUT") -> RegistrySnapshot:
        entry = {
            "release_id": "TEST", "qualification_status": "QUALIFIED",
            "execution_contract_schema": "SPD_EXECUTION_CONTRACT_V2",
            "evidence_schema": "F6_FINAL_BYTES_V1", "source_identity_schema": "TEST_IDENTITY_V1",
            "identity_scheme": scheme, "source_digest_schema": digest["schema"],
            "source_digest_sha256": digest["sha256"], "package_version": "2.0.0",
            "verification_contract": "TEST_VERIFY_V1", "assurance": "TEST_ASSURANCE",
        }
        if scheme == "INSTALLED_PACKAGE":
            entry["require_dirty_state"] = "NOT_APPLICABLE"
        return RegistrySnapshot(
            payload={"generation": 5, "entries": [entry]}, sha256="a" * 64, path=Path("registry.json")
        )

    def test_checkout_git_claims_are_informational_when_not_qualified(self) -> None:
        digest = self._digest()
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "GIT_CHECKOUT",
            "installation_mode": "GIT_CHECKOUT", "package_digest": digest,
            "package_version": "2.0.0", "git_commit": "1" * 40, "git_tree": "2" * 40,
            "git_dirty_state": "DIRTY", "python_executable": "/python",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=self._snapshot(digest)):
            result = source_identity.verify_qualified_source(
                recorded, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_VERIFIED")
        self.assertEqual(result["field_claims"]["git_commit"], "INFORMATIONAL")
        self.assertEqual(result["field_claims"]["python_executable"], "INFORMATIONAL")

    def test_installed_package_with_git_claims_is_mismatch(self) -> None:
        digest = self._digest()
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "INSTALLED_PACKAGE",
            "installation_mode": "INSTALLED_PACKAGE", "package_digest": digest,
            "package_version": "2.0.0", "git_commit": "1" * 40, "git_tree": "",
            "git_dirty_state": "NOT_APPLICABLE",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=self._snapshot(digest, scheme="INSTALLED_PACKAGE")):
            result = source_identity.verify_qualified_source(
                recorded, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_MISMATCH")

    def test_unknown_source_is_not_upgraded(self) -> None:
        digest = self._digest()
        snapshot = RegistrySnapshot(payload={"generation": 5, "entries": []}, sha256="a" * 64, path=Path("registry.json"))
        with patch("split_probe_designer.source_identity.load_registry", return_value=snapshot):
            result = source_identity.verify_qualified_source(
                {"package_digest": digest}, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_UNKNOWN")

    def test_wrong_identity_scheme_is_mismatch(self) -> None:
        digest = self._digest()
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "INSTALLED_PACKAGE",
            "installation_mode": "INSTALLED_PACKAGE", "package_digest": digest,
            "package_version": "2.0.0", "git_commit": "", "git_tree": "",
            "git_dirty_state": "NOT_APPLICABLE",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=self._snapshot(digest)):
            result = source_identity.verify_qualified_source(
                recorded, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_MISMATCH")

    def test_wrong_contract_version_is_mismatch(self) -> None:
        digest = self._digest()
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "GIT_CHECKOUT",
            "installation_mode": "GIT_CHECKOUT", "package_digest": digest,
            "package_version": "2.0.0", "git_commit": "", "git_tree": "",
            "git_dirty_state": "CLEAN",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=self._snapshot(digest)):
            result = source_identity.verify_qualified_source(recorded, "WRONG_CONTRACT", "F6_FINAL_BYTES_V1")
        self.assertEqual(result["status"], "SOURCE_MISMATCH")

    def test_stale_package_metadata_is_mismatch(self) -> None:
        digest = self._digest()
        snapshot = self._snapshot(digest, scheme="INSTALLED_PACKAGE")
        snapshot.payload["entries"][0]["package_metadata_sha256"] = "a" * 64
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "INSTALLED_PACKAGE",
            "installation_mode": "INSTALLED_PACKAGE", "package_digest": digest,
            "package_version": "2.0.0", "package_metadata": {"sha256": "b" * 64},
            "git_commit": "", "git_tree": "", "git_dirty_state": "NOT_APPLICABLE",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=snapshot):
            result = source_identity.verify_qualified_source(
                recorded, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_MISMATCH")

    def test_wrong_package_digest_is_rejected_before_registry_match(self) -> None:
        digest = self._digest()
        digest["sha256"] = "f" * 64
        result = source_identity.verify_qualified_source(
            {"package_digest": digest}, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
        )
        self.assertEqual(result["status"], "SOURCE_MISMATCH")

    def test_wrong_interpreter_claim_is_only_informational(self) -> None:
        digest = self._digest()
        recorded = {
            "schema": "TEST_IDENTITY_V1", "identity_scheme": "GIT_CHECKOUT",
            "installation_mode": "GIT_CHECKOUT", "package_digest": digest,
            "package_version": "2.0.0", "git_commit": "", "git_tree": "",
            "git_dirty_state": "CLEAN", "python_executable": "/not/the/verifier/python",
        }
        with patch("split_probe_designer.source_identity.load_registry", return_value=self._snapshot(digest)):
            result = source_identity.verify_qualified_source(
                recorded, "SPD_EXECUTION_CONTRACT_V2", "F6_FINAL_BYTES_V1"
            )
        self.assertEqual(result["status"], "SOURCE_VERIFIED")
        self.assertEqual(result["field_claims"]["python_executable"], "INFORMATIONAL")


if __name__ == "__main__":
    unittest.main()
