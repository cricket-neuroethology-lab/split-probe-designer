from pathlib import Path
import hashlib
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QMessageBox

from probe_plate_layout.gui import MainWindow
from probe_plate_layout.history import (HistorySchemaError, HistoryStore,
                                         _SCHEMA_V1,
                                         _foreign_key_ddl_signature)


APP = QApplication.instance() or QApplication([])


class SchemaValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ppld-schema-")
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def create_schema(self, name="history.sqlite3", sql=_SCHEMA_V1, version=1):
        path = self.root / name
        with sqlite3.connect(path) as con:
            if sql:
                con.executescript(sql)
            con.execute(f"PRAGMA user_version={version}")
        return path

    @staticmethod
    def file_state(path):
        values = {}
        for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
            if candidate.exists():
                values[candidate.name] = hashlib.sha256(candidate.read_bytes()).hexdigest()
        return values

    def rejected(self, path, code):
        before = self.file_state(path)
        with self.assertRaises(HistorySchemaError) as caught:
            HistoryStore(path)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.file_state(path), before)
        return caught.exception

    def test_n01_missing_table_v1_rejected_without_mutation(self):
        path = self.create_schema(sql="")
        error = self.rejected(path, "MISSING_TABLE")
        self.assertEqual(error.object_name, "layouts")

    def test_n02_missing_required_column(self):
        altered = _SCHEMA_V1.replace(" verification_status TEXT, error TEXT", " verification_status TEXT")
        self.rejected(self.create_schema(sql=altered), "COLUMN_MISMATCH")

    def test_n03_altered_unique_constraint(self):
        altered = _SCHEMA_V1.replace(" UNIQUE(layout_id,plate,well), UNIQUE(layout_id,source_id,candidate,side)",
                                     " UNIQUE(layout_id,source_id,candidate,side)")
        self.rejected(self.create_schema(sql=altered), "CONSTRAINT_MISMATCH")

    def test_altered_check_and_foreign_key_semantics(self):
        altered_check = _SCHEMA_V1.replace("CHECK(source_order>=0)", "CHECK(source_order>=-1)")
        self.rejected(self.create_schema("altered-check.sqlite3", altered_check), "CHECK_MISMATCH")
        altered_fk = _SCHEMA_V1.replace("REFERENCES layouts(layout_id)",
                                        "REFERENCES layouts(created_at)", 1)
        self.rejected(self.create_schema("altered-fk.sqlite3", altered_fk), "FOREIGN_KEY_MISMATCH")

    def test_n04_missing_and_altered_trigger(self):
        missing = self.create_schema("missing-trigger.sqlite3")
        with sqlite3.connect(missing) as con:
            con.execute("DROP TRIGGER immutable_completed_export_update")
        self.rejected(missing, "TRIGGER_MISMATCH")
        altered = self.create_schema("altered-trigger.sqlite3")
        with sqlite3.connect(altered) as con:
            con.execute("DROP TRIGGER immutable_completed_export_update")
            con.execute("CREATE TRIGGER immutable_completed_export_update BEFORE UPDATE ON exports BEGIN SELECT 1; END")
        self.rejected(altered, "TRIGGER_MISMATCH")

    def test_n05_missing_and_altered_required_index(self):
        missing = self.create_schema("missing-index.sqlite3")
        with sqlite3.connect(missing) as con:
            con.execute("DROP INDEX idx_exports_completed")
        self.rejected(missing, "INDEX_MISMATCH")
        altered = self.create_schema("altered-index.sqlite3")
        with sqlite3.connect(altered) as con:
            con.execute("DROP INDEX idx_exports_completed")
            con.execute("CREATE INDEX idx_exports_completed ON exports(destination)")
        self.rejected(altered, "INDEX_MISMATCH")

    def test_equivalent_trigger_formatting_is_accepted(self):
        path = self.create_schema()
        with sqlite3.connect(path) as con:
            con.execute("DROP TRIGGER immutable_completed_export_update")
            con.execute("""CREATE TRIGGER "immutable_completed_export_update"
                BEFORE UPDATE ON "exports" WHEN OLD."state" = 'COMPLETED'
                BEGIN SELECT RAISE(ABORT, 'completed export is immutable'); END""")
        self.assertEqual(HistoryStore(path).schema_version, 2)

    def test_n06_n08_wrong_version_zero_byte_and_non_sqlite(self):
        self.rejected(self.create_schema("future.sqlite3", version=99), "UNSUPPORTED_SCHEMA_VERSION")
        zero = self.root / "zero.sqlite3"
        zero.touch()
        self.rejected(zero, "EXISTING_UNINITIALIZED")
        garbage = self.root / "garbage.sqlite3"
        garbage.write_bytes(b"not a sqlite database")
        self.rejected(garbage, "MALFORMED_SQLITE")

    def test_n09_invalid_foreign_key_rows(self):
        path = self.create_schema()
        with sqlite3.connect(path) as con:
            con.execute("PRAGMA foreign_keys=OFF")
            con.execute("INSERT INTO history_targets VALUES ('missing-layout','target')")
        self.rejected(path, "FOREIGN_KEY_VIOLATION")

    def test_n10_corrupt_sqlite_pages(self):
        path = self.create_schema()
        data = bytearray(path.read_bytes())
        data[100:220] = b"X" * 120
        path.write_bytes(data)
        self.rejected(path, "MALFORMED_SQLITE")

    def test_n11_unreadable_database_when_permissions_enforced(self):
        path = self.create_schema()
        path.chmod(0)
        try:
            with self.assertRaises(HistorySchemaError) as caught:
                HistoryStore(path)
            self.assertEqual(caught.exception.code, "DATABASE_UNREADABLE")
        finally:
            path.chmod(0o600)

    def test_n12_recovery_cannot_run_after_schema_rejection(self):
        path = self.create_schema(sql="")
        before = self.file_state(path)
        with self.assertRaises(HistorySchemaError):
            HistoryStore(path)
        self.assertEqual(self.file_state(path), before)
        self.assertFalse(Path(str(path) + "-wal").exists())
        self.assertFalse(Path(str(path) + "-shm").exists())

    def test_n13_repeated_gui_startup_is_controlled_and_nonmutating(self):
        path = self.create_schema(sql="")
        before = self.file_state(path)
        dialogs = []
        with patch.object(QMessageBox, "critical", side_effect=lambda *args: dialogs.append(args)):
            windows = [MainWindow(history_path=path), MainWindow(history_path=path)]
            APP.processEvents()
        for window in windows:
            self.addCleanup(window.close)
            window.timer.stop()
            self.assertIsNone(window.history)
            self.assertIn("MISSING_TABLE", window.history_error)
            self.assertFalse(window.export_button.isEnabled())
            self.assertFalse(window.history_search_button.isEnabled())
        self.assertEqual(len(dialogs), 2)
        self.assertIn(str(path), dialogs[0][2])
        self.assertIn("No repair, migration, deletion, or replacement", dialogs[0][2])
        self.assertEqual(self.file_state(path), before)

    def test_n14_n15_valid_existing_and_absent_database(self):
        absent = self.root / "absent.sqlite3"
        created = HistoryStore(absent)
        self.assertEqual(created.schema_version, 2)
        self.assertEqual(created.search(), [])
        reopened = HistoryStore(absent)
        self.assertEqual(reopened.schema_version, 2)
        backup = reopened.backup(self.root / "backup.sqlite3")
        self.assertEqual(HistoryStore(backup).schema_version, 2)

    def test_wal_database_is_validated_without_source_mutation(self):
        path = self.root / "wal.sqlite3"
        HistoryStore(path)
        writer = sqlite3.connect(path)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE qualification_wal_probe(value TEXT)")
        writer.execute("INSERT INTO qualification_wal_probe VALUES ('committed-in-wal')")
        writer.commit()
        before = self.file_state(path)
        admitted = HistoryStore(path)
        self.assertEqual(self.file_state(path), before)
        self.assertEqual(admitted.schema_version, 2)

    def test_unique_collation_and_key_order_are_part_of_contract(self):
        nocase = _SCHEMA_V1.replace(
            "UNIQUE(layout_id,plate,well)",
            "UNIQUE(layout_id,plate,well COLLATE NOCASE)")
        self.rejected(self.create_schema("unique-nocase.sqlite3", nocase), "CONSTRAINT_MISMATCH")
        reordered = _SCHEMA_V1.replace(
            "UNIQUE(layout_id,plate,well)",
            "UNIQUE(layout_id,well,plate)")
        self.rejected(self.create_schema("unique-order.sqlite3", reordered), "CONSTRAINT_MISMATCH")

    def test_canonical_unique_keys_have_explicit_binary_runtime_semantics(self):
        path = self.create_schema("unique-applicability.sqlite3")
        with sqlite3.connect(path) as con:
            collations = []
            for table in ("layouts", "exports", "history_sources", "history_targets", "history_assignments"):
                for index in con.execute(f'PRAGMA index_list("{table}")'):
                    if index[2]:
                        collations.extend(row[4] for row in con.execute(
                            f'PRAGMA index_xinfo("{index[1]}")') if row[5])
        self.assertTrue(collations)
        self.assertEqual(set(collations), {"BINARY"})

    def test_fk_deferrability_and_referential_actions_are_part_of_contract(self):
        variants = {
            "deferrable": " DEFERRABLE",
            "deferred": " DEFERRABLE INITIALLY DEFERRED",
            "immediate": " DEFERRABLE INITIALLY IMMEDIATE",
            "delete": " ON DELETE CASCADE",
            "update": " ON UPDATE CASCADE",
        }
        needle = "layout_id TEXT NOT NULL REFERENCES layouts(layout_id), parent_export_id"
        for label, clause in variants.items():
            with self.subTest(label=label):
                altered = _SCHEMA_V1.replace(
                    needle,
                    "layout_id TEXT NOT NULL REFERENCES layouts(layout_id)" + clause + ", parent_export_id",
                    1)
                self.rejected(self.create_schema(f"fk-{label}.sqlite3", altered), "FOREIGN_KEY_MISMATCH")

    def test_fk_parser_accepts_formatting_quotes_and_multiple_constraints(self):
        plain = """CREATE TABLE child(
            a TEXT REFERENCES parent(id),
            b TEXT,
            FOREIGN KEY(b) REFERENCES other(id) ON UPDATE CASCADE
                DEFERRABLE INITIALLY DEFERRED
        )"""
        quoted = """CREATE TABLE [child](
            [a] TEXT REFERENCES \"parent\"(`id`), [b] TEXT,
            CONSTRAINT \"fk-b\" FOREIGN KEY([b]) REFERENCES [other]([id])
              DEFERRABLE INITIALLY DEFERRED ON UPDATE CASCADE
        )"""
        self.assertEqual(_foreign_key_ddl_signature(plain),
                         _foreign_key_ddl_signature(quoted))

    def test_equivalent_quoted_fk_identifiers_are_admitted(self):
        quoted = _SCHEMA_V1.replace(
            "layout_id TEXT NOT NULL REFERENCES layouts(layout_id), parent_export_id",
            '"layout_id" TEXT NOT NULL REFERENCES "layouts"("layout_id"), parent_export_id',
            1)
        self.assertEqual(HistoryStore(self.create_schema("quoted-fk.sqlite3", quoted)).schema_version, 2)

    def test_replacement_after_final_admission_sample_is_controlled_in_gui(self):
        path = self.create_schema("toctou.sqlite3")
        replacement = self.create_schema("replacement.sqlite3", sql="")
        preserved = self.root / "validated-original.sqlite3"
        before_replacement = self.file_state(replacement)
        original = HistoryStore._source_identity
        calls = 0

        def replace_after_sample(store):
            nonlocal calls
            value = original(store)
            calls += 1
            if calls == 3:
                path.rename(preserved)
                os.replace(replacement, path)
            return value

        dialogs = []
        with patch.object(HistoryStore, "_source_identity", replace_after_sample), \
                patch.object(QMessageBox, "critical", side_effect=lambda *args: dialogs.append(args)):
            window = MainWindow(history_path=path)
            APP.processEvents()
        self.addCleanup(window.close)
        window.timer.stop()
        self.assertEqual(calls, 3)
        self.assertIsNone(window.history)
        self.assertIn("DATABASE_REPLACED", window.history_error)
        self.assertFalse(window.export_button.isEnabled())
        self.assertFalse(window.history_search_button.isEnabled())
        self.assertEqual(self.file_state(path), {path.name: before_replacement[replacement.name]})
        self.assertEqual(len(dialogs), 1)

    def test_replacement_before_recovery_and_repeated_replacements_fail_closed(self):
        path = self.create_schema("admitted.sqlite3")
        store = HistoryStore(path)
        for ordinal in range(2):
            replacement = self.create_schema(f"bad-{ordinal}.sqlite3", sql="")
            before = self.file_state(replacement)
            os.replace(replacement, path)
            with self.assertRaises(HistorySchemaError) as caught:
                store.recover()
            self.assertEqual(caught.exception.code, "DATABASE_REPLACED")
            self.assertEqual(self.file_state(path), {path.name: before[replacement.name]})
            self.assertFalse(Path(str(path) + "-wal").exists())
            self.assertFalse(Path(str(path) + "-shm").exists())


if __name__ == "__main__":
    unittest.main()
