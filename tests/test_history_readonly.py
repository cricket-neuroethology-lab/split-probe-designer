import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer.application.native_export import NativeExportService
from split_probe_designer.db.history_db import (
    get_run_output_dir,
    get_run_output_dir_readonly,
    initialize_history_db,
)
from split_probe_designer.db.readonly import ReadonlyDatabaseError, readonly_database
from split_probe_designer.provenance import ProvenanceError


def observe(path: Path) -> dict[str, tuple | None]:
    """Capture content and filesystem identity for a database and sidecars."""
    result = {}
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            metadata = candidate.lstat()
            result[suffix] = (
                hashlib.sha256(candidate.read_bytes()).hexdigest(),
                metadata.st_dev,
                metadata.st_ino,
                metadata.st_nlink,
                metadata.st_size,
                metadata.st_mode,
                metadata.st_uid,
                metadata.st_gid,
                metadata.st_mtime_ns,
                metadata.st_ctime_ns,
            )
        else:
            result[suffix] = None
    return result


class ReadonlyHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / "history with space 日本語.sqlite3"
        self.run = self.root / "run"
        self.run.mkdir()
        (self.run / "run_context.json").write_text(
            json.dumps({"run_id": "READONLY_TEST", "history_db_path": str(self.db)}),
            encoding="utf-8",
        )

    def make_legacy(self) -> None:
        with sqlite3.connect(self.db) as connection:
            connection.execute("CREATE TABLE audit_sentinel(x TEXT)")

    def make_current(self) -> None:
        with sqlite3.connect(self.db) as connection:
            connection.execute("CREATE TABLE run(run_id TEXT, output_dir TEXT)")
            connection.execute(
                "INSERT INTO run VALUES(?, ?)",
                ("READONLY_TEST", str(self.run)),
            )

    def test_valid_history_admission_and_expected_query(self):
        self.make_current()
        before = observe(self.db)
        self.assertEqual(
            get_run_output_dir_readonly(self.db, run_id="READONLY_TEST"),
            str(self.run),
        )
        self.assertEqual(get_run_output_dir_readonly(self.db, run_id="UNKNOWN"), "")
        self.assertEqual(observe(self.db), before)

    def test_definitive_history_schema_is_compatible(self):
        initialize_history_db(self.db)
        before = observe(self.db)
        self.assertEqual(get_run_output_dir_readonly(self.db, run_id="UNKNOWN"), "")
        self.assertEqual(observe(self.db), before)

    def test_missing_history_does_not_create_file_or_parent(self):
        missing = self.root / "absent parent" / "history.sqlite3"
        with self.assertRaisesRegex(ReadonlyDatabaseError, "READONLY_DATABASE_MISSING"):
            get_run_output_dir_readonly(missing, run_id="R")
        self.assertFalse(missing.parent.exists())

    def test_invalid_database_is_not_repaired_or_replaced(self):
        self.db.write_bytes(b"not a sqlite database")
        before = observe(self.db)
        with self.assertRaises(sqlite3.DatabaseError):
            get_run_output_dir_readonly(self.db, run_id="R")
        self.assertEqual(observe(self.db), before)

    def test_legacy_schema_refuses_without_migration(self):
        self.make_legacy()
        before = observe(self.db)
        with self.assertRaisesRegex(
            ReadonlyDatabaseError,
            "READONLY_HISTORY_SCHEMA_UNAVAILABLE",
        ):
            get_run_output_dir_readonly(self.db, run_id="R")
        self.assertEqual(observe(self.db), before)
        with readonly_database(self.db) as connection:
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            ]
        self.assertEqual(tables, ["audit_sentinel"])

    def test_readonly_query_denies_mutation_at_database_boundary(self):
        self.make_current()
        before = observe(self.db)
        with readonly_database(self.db) as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("CREATE TABLE forbidden(x)")
            self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)
        self.assertEqual(observe(self.db), before)

    def test_connection_uses_readonly_immutable_uri_without_fallback(self):
        self.make_current()
        real_connect = sqlite3.connect
        calls = []

        def recording_connect(*args, **kwargs):
            calls.append((args, kwargs))
            return real_connect(*args, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=recording_connect):
            self.assertEqual(
                get_run_output_dir_readonly(self.db, run_id="READONLY_TEST"),
                str(self.run),
            )
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0][0].endswith("?mode=ro&immutable=1"))
        self.assertIs(calls[0][1].get("uri"), True)

    def test_duplicate_mapping_and_symlink_ancestor_refuse(self):
        self.make_current()
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                "INSERT INTO run VALUES(?, ?)",
                ("READONLY_TEST", str(self.run)),
            )
        before = observe(self.db)
        with self.assertRaisesRegex(ReadonlyDatabaseError, "READONLY_HISTORY_AMBIGUOUS_RUN"):
            get_run_output_dir_readonly(self.db, run_id="READONLY_TEST")
        self.assertEqual(observe(self.db), before)

        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ReadonlyDatabaseError, "READONLY_SYMLINK_REFUSED"):
            with readonly_database(alias / self.db.name):
                self.fail("symlink accepted")

    def test_committed_wal_refuses_before_sqlite_connection(self):
        keeper = sqlite3.connect(self.db)
        try:
            keeper.execute("PRAGMA journal_mode=WAL")
            keeper.execute("PRAGMA wal_autocheckpoint=0")
            keeper.execute("CREATE TABLE run(run_id TEXT, output_dir TEXT)")
            keeper.commit()
            self.assertGreater(Path(str(self.db) + "-wal").stat().st_size, 0)
            before = observe(self.db)
            with patch.object(
                sqlite3,
                "connect",
                side_effect=AssertionError("SQLite opened with required WAL"),
            ):
                with self.assertRaisesRegex(
                    ReadonlyDatabaseError,
                    "READONLY_UNCHECKPOINTED_WAL_OR_JOURNAL",
                ):
                    get_run_output_dir_readonly(self.db, run_id="R")
            self.assertEqual(observe(self.db), before)
        finally:
            keeper.close()

    def test_checkpointed_wal_with_existing_shm_is_preserved(self):
        keeper = sqlite3.connect(self.db)
        try:
            keeper.execute("PRAGMA journal_mode=WAL")
            keeper.execute("CREATE TABLE run(run_id TEXT, output_dir TEXT)")
            keeper.execute(
                "INSERT INTO run VALUES(?, ?)",
                ("READONLY_TEST", str(self.run)),
            )
            keeper.commit()
            self.assertEqual(keeper.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(), (0, 0, 0))
            self.assertTrue(Path(str(self.db) + "-shm").exists())
            before = observe(self.db)
            self.assertEqual(
                get_run_output_dir_readonly(self.db, run_id="READONLY_TEST"),
                str(self.run),
            )
            self.assertEqual(observe(self.db), before)
        finally:
            keeper.close()

    def test_hot_journal_refuses_without_recovery(self):
        self.make_current()
        Path(str(self.db) + "-journal").write_bytes(b"UNTRUSTED_ROLLBACK_STATE")
        before = observe(self.db)
        with self.assertRaisesRegex(
            ReadonlyDatabaseError,
            "READONLY_UNCHECKPOINTED_WAL_OR_JOURNAL",
        ):
            get_run_output_dir_readonly(self.db, run_id="READONLY_TEST")
        self.assertEqual(observe(self.db), before)

    def test_connection_cleanup_after_success_and_query_failure(self):
        self.make_current()
        with readonly_database(self.db) as successful:
            successful.execute("SELECT * FROM run").fetchall()
        with self.assertRaises(sqlite3.ProgrammingError):
            successful.execute("SELECT 1")

        with self.assertRaises(sqlite3.OperationalError):
            with readonly_database(self.db) as failed:
                failed.execute("SELECT * FROM absent_table").fetchall()
        with self.assertRaises(sqlite3.ProgrammingError):
            failed.execute("SELECT 1")

    def test_repeated_open_query_close_preserves_database(self):
        self.make_current()
        before = observe(self.db)
        for _ in range(20):
            self.assertEqual(
                get_run_output_dir_readonly(self.db, run_id="READONLY_TEST"),
                str(self.run),
            )
        self.assertEqual(observe(self.db), before)

    def test_existing_writable_lookup_retains_explicit_initialization(self):
        self.make_legacy()
        before = observe(self.db)
        self.assertEqual(get_run_output_dir(self.db, run_id="MISSING"), "")
        self.assertNotEqual(observe(self.db), before)
        with readonly_database(self.db) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertIn("run", tables)

    def test_native_history_consumer_and_projection_reads_are_readonly(self):
        self.make_current()
        run_db = self.run / "run_db.sqlite3"
        with sqlite3.connect(run_db) as connection:
            connection.execute("CREATE TABLE audit_sentinel(x TEXT)")
        before = (observe(self.db), observe(run_db))
        service = NativeExportService.for_run(self.run)
        self.assertEqual(service._read_primer3_rows(str(self.db), "READONLY_TEST"), [])
        self.assertEqual(service._read_candidate_scores(str(self.db), "READONLY_TEST"), ({}, False))
        self.assertEqual(service._read_display_subset_index(str(self.db), "READONLY_TEST"), {})
        self.assertEqual((observe(self.db), observe(run_db)), before)

    def test_native_consumer_reports_schema_and_root_binding_failures(self):
        self.make_legacy()
        before = observe(self.db)
        with self.assertRaisesRegex(
            ProvenanceError,
            "History/run root binding unavailable: READONLY_HISTORY_SCHEMA_UNAVAILABLE",
        ):
            NativeExportService.for_run(self.run)
        self.assertEqual(observe(self.db), before)

        self.db.unlink()
        self.make_current()
        other = self.root / "other"
        other.mkdir()
        (other / "run_context.json").write_bytes((self.run / "run_context.json").read_bytes())
        with self.assertRaisesRegex(ProvenanceError, "History/run root binding differs"):
            NativeExportService.for_run(other)

    def test_observed_concurrent_sidecar_mutation_is_detected(self):
        self.make_current()
        with self.assertRaisesRegex(
            ReadonlyDatabaseError,
            "READONLY_DATABASE_OR_SIDECAR_CHANGED",
        ):
            with readonly_database(self.db) as connection:
                connection.execute("SELECT * FROM run").fetchall()
                Path(str(self.db) + "-shm").write_bytes(b"CONCURRENT_COORDINATION_CHANGE")


if __name__ == "__main__":
    unittest.main()
