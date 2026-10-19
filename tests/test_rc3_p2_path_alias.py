import json
import os
from pathlib import Path
import tempfile
import unittest

from split_probe_designer.provenance import (
    ProvenanceError,
    contained_path,
    export_source_identity,
    file_identity,
    record_export,
)


class MacOSPathAliasProvenanceTests(unittest.TestCase):
    def _record(self, root: Path, name: str = "probe.fa") -> tuple[Path, dict]:
        artifact = root / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(">probe\nACGT\n", encoding="utf-8")
        payload = {
            "export_sha256": file_identity(artifact)["sha256"],
            "run_id": "run-alias",
            "source_candidate_ids": ["candidate-alias"],
        }
        sidecar = artifact.with_suffix(artifact.suffix + ".provenance.json")
        record_export(sidecar, payload)
        return artifact, json.loads(sidecar.read_text(encoding="utf-8"))

    @unittest.skipUnless(os.path.islink("/tmp"), "requires the macOS /tmp path alias")
    def test_tmp_alias_records_portable_relative_revision(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as raw_root:
            alias_root = Path(raw_root)
            artifact, sidecar = self._record(alias_root)
            physical_artifact = Path(os.path.realpath(artifact))

            self.assertEqual(artifact.stat().st_dev, physical_artifact.stat().st_dev)
            self.assertEqual(artifact.stat().st_ino, physical_artifact.stat().st_ino)
            self.assertFalse(Path(sidecar["revision"]).is_absolute())
            self.assertEqual(
                export_source_identity(physical_artifact)["run_id"], "run-alias"
            )

    @unittest.skipUnless(os.path.islink("/var"), "requires the macOS /var path alias")
    def test_var_alias_handles_spaces_and_unicode_without_rewriting_raw_path(self):
        temp_root = Path(os.environ.get("TMPDIR", "/var/tmp"))
        if not str(temp_root).startswith("/var/"):
            self.skipTest("TMPDIR is not presented through /var")
        with tempfile.TemporaryDirectory(dir=temp_root) as raw_root:
            alias_root = Path(raw_root) / "space directory" / "証拠"
            artifact, sidecar = self._record(alias_root, "probe data.fa")

            self.assertTrue(sidecar["revision"].startswith(".provenance-exports/"))
            self.assertNotIn("/private/var", sidecar["revision"])
            self.assertEqual(export_source_identity(artifact)["linkage_status"], "CAPTURED")

    def test_different_physical_artifact_is_not_alias_equivalent(self):
        with tempfile.TemporaryDirectory() as raw_root:
            root = Path(raw_root)
            artifact, _ = self._record(root / "original")
            substituted = root / "substituted" / artifact.name
            substituted.parent.mkdir()
            substituted.write_text(">probe\nTGCA\n", encoding="utf-8")
            substituted.with_suffix(substituted.suffix + ".provenance.json").write_bytes(
                artifact.with_suffix(artifact.suffix + ".provenance.json").read_bytes()
            )

            self.assertNotEqual(artifact.stat().st_ino, substituted.stat().st_ino)
            with self.assertRaisesRegex(ProvenanceError, "checksum mismatch"):
                export_source_identity(substituted)

    def test_missing_artifact_is_not_verifiable(self):
        with tempfile.TemporaryDirectory() as raw_root:
            with self.assertRaises(FileNotFoundError):
                export_source_identity(Path(raw_root) / "missing.fa")

    def test_revision_traversal_and_symlink_escape_remain_rejected(self):
        with tempfile.TemporaryDirectory() as raw_root, tempfile.TemporaryDirectory() as outside:
            root = Path(raw_root)
            with self.assertRaisesRegex(ProvenanceError, "Unsafe provenance path"):
                contained_path(root, "../outside.json")

            (root / "escape").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(ProvenanceError, "escapes root"):
                contained_path(root, "escape/revision.json")

    def test_tampered_revision_and_foreign_run_remain_rejected(self):
        with tempfile.TemporaryDirectory() as raw_root:
            artifact, sidecar = self._record(Path(raw_root))
            revision = contained_path(artifact.parent, sidecar["revision"])
            revision_payload = json.loads(revision.read_text(encoding="utf-8"))
            revision_payload["run_id"] = "foreign-run"
            revision.write_text(json.dumps(revision_payload), encoding="utf-8")

            with self.assertRaisesRegex(ProvenanceError, "revision mismatch"):
                export_source_identity(artifact)


if __name__ == "__main__":
    unittest.main()
