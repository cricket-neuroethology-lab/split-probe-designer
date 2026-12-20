from __future__ import annotations

import gzip
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from split_probe_designer.provenance import (
    MANIFEST, ProvenanceError, atomic_json, begin_finalization, contained_path,
    file_identity, finalize_run, verify_run,
)


class FinalizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="spd_q4_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        atomic_json(self.root / "result_stub.json", {"status": "completed"})

    def finalize(self):
        return finalize_run(self.root, run_id="R1", status="completed")

    def test_fresh_reopen_and_stable_content_determinism(self):
        revision = self.finalize()
        before = revision.read_bytes()
        self.assertEqual(verify_run(Path(str(self.root)))["status"], "VERIFIED")
        self.assertEqual(self.finalize(), revision)
        self.assertEqual(revision.read_bytes(), before)

    def test_mutation_fails_then_explicit_regeneration_preserves_old_digest(self):
        old = self.finalize()
        content = old.read_bytes()
        (self.root / "result_stub.json").write_text("changed")
        with self.assertRaisesRegex(ProvenanceError, "checksum mismatch"):
            verify_run(self.root)
        new = self.finalize()
        self.assertNotEqual(old, new)
        self.assertEqual(old.read_bytes(), content)

    def test_missing_artifact_fails(self):
        self.finalize()
        (self.root / "result_stub.json").unlink()
        with self.assertRaises(ProvenanceError):
            verify_run(self.root)

    def test_missing_manifest_is_not_legacy(self):
        self.finalize()
        (self.root / MANIFEST).unlink()
        with self.assertRaisesRegex(ProvenanceError, "manifest is missing"):
            verify_run(self.root)

    def test_legacy_unknown_does_not_create_files(self):
        before = list(self.root.iterdir())
        self.assertEqual(verify_run(self.root)["status"], "LEGACY_NOT_RECORDED")
        self.assertEqual(list(self.root.iterdir()), before)

    def test_revision_tampering_fails(self):
        revision = self.finalize()
        revision.write_text("{}")
        with self.assertRaisesRegex(ProvenanceError, "revision checksum"):
            verify_run(self.root)

    def test_traversal_absolute_and_symlink_paths_rejected(self):
        absolute_outside = str(Path(self.temp.name).anchor + "outside")
        for name in ["../outside", absolute_outside]:
            with self.assertRaises(ProvenanceError):
                contained_path(self.root, name)
        (self.root / "link").symlink_to(self.root / "result_stub.json")
        with self.assertRaises(ProvenanceError):
            self.finalize()

    def test_manifest_path_traversal_rejected_on_reopen(self):
        self.finalize()
        pointer = json.loads((self.root / MANIFEST).read_text())
        pointer["revision"] = "../escape.json"
        atomic_json(self.root / MANIFEST, pointer)
        with self.assertRaises(ProvenanceError):
            verify_run(self.root)

    def test_gzip_positive_and_truncated_negative(self):
        path = self.root / "raw.sam.gz"
        path.write_bytes(gzip.compress(b"SAM evidence\n", mtime=0))
        self.finalize()
        self.assertEqual(verify_run(self.root)["status"], "VERIFIED")
        path.write_bytes(path.read_bytes()[:-5])
        with self.assertRaises(ProvenanceError):
            verify_run(self.root)
        with self.assertRaisesRegex(ProvenanceError, "truncated gzip"):
            self.finalize()

    def test_interrupted_finalization_and_recovery(self):
        old = self.finalize()
        with patch("split_probe_designer.provenance.os.replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.finalize()
        self.assertTrue(old.exists())
        begin_finalization(self.root)
        with self.assertRaisesRegex(ProvenanceError, "incomplete"):
            verify_run(self.root)
        self.finalize()
        self.assertEqual(verify_run(self.root)["status"], "VERIFIED")

    def test_noncheckpointed_wal_is_refused(self):
        (self.root / "run_db.sqlite3-wal").write_bytes(b"pending")
        with self.assertRaisesRegex(ProvenanceError, "WAL"):
            self.finalize()

    def test_closed_sqlite_digest_and_non_circular_boundary(self):
        path = self.root / "run_db.sqlite3"
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE data(value TEXT)")
        conn.execute("INSERT INTO data VALUES ('final')")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
        self.finalize()
        entry = next(row for row in verify_run(self.root)["artifacts"] if row["path"] == path.name)
        self.assertEqual(entry["sha256"], file_identity(path)["sha256"])
        self.assertNotIn(MANIFEST, [row["path"] for row in verify_run(self.root)["artifacts"]])

    def test_size_limit_is_explicit_failure(self):
        with patch("split_probe_designer.provenance.MAX_ARTIFACT_BYTES", 1):
            with self.assertRaisesRegex(ProvenanceError, "exceeds"):
                self.finalize()


if __name__ == "__main__":
    unittest.main()
