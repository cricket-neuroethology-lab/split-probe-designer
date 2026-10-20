from pathlib import Path
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from probe_plate_layout.exporting import OWNERSHIP_FILE, _rename_exclusive, canonical_json
from probe_plate_layout.fasta import sha256
from probe_plate_layout.history import (EVENT_RECORD_SCHEMA, PREPARATION_SCHEMA,
                                         HistoryStore)
from probe_plate_layout.models import ContractError, ExportPlan
from probe_plate_layout.placement import build_plan
from .helpers import source


class ExportOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ppld-owner-")
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.source = source(self.root, ["Alpha", "βeta"], "ownership.fa", prefix="owner")
        self.plan = ExportPlan(build_plan([self.source]), ("csv", "tsv", "xlsx"))
        self.store = HistoryStore(self.root / "history.sqlite3")

    def rows(self):
        with sqlite3.connect(self.store.path) as con:
            con.row_factory = sqlite3.Row
            return [dict(row) for row in con.execute("SELECT * FROM exports ORDER BY rowid")]

    def interrupted(self, name="published"):
        def fault(boundary):
            if boundary == "after_publication":
                raise RuntimeError("simulated completion interruption")
        with self.assertRaisesRegex(RuntimeError, "completion interruption"):
            self.store.export_current(self.root / name, self.plan, fault=fault)
        return self.root / name, self.rows()[-1]

    def test_t01_t05_collision_recovery_idempotence_and_distinct_destination(self):
        first, _ = self.store.export_current(self.root / "one", self.plan)
        with self.assertRaisesRegex(ContractError, "already exists"):
            self.store.export_current(self.root / "one", self.plan)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.store.recover(), [])
        self.assertEqual(self.store.recover(), [])
        second, _ = self.store.export_current(self.root / "two", self.plan)
        self.assertNotEqual(first, second)
        self.assertEqual([row["state"] for row in self.rows()], ["COMPLETED", "COMPLETED"])

    def test_t06_t07_event_cannot_adopt_identical_foreign_artifacts(self):
        first, first_path = self.store.export_current(self.root / "first", self.plan)
        first_row = self.rows()[0]
        destination = self.root / "foreign-copy"
        shutil.copytree(first_path, destination)
        event_id = "b" * 32
        preparation = {"schema": PREPARATION_SCHEMA, "event_id": event_id,
                       "layout_sha256": json.loads(first_row["artifacts_json"])["layout_sha256"],
                       "destination": str(destination), "reservation_nonce": "c" * 32}
        with sqlite3.connect(self.store.path) as con:
            con.execute("INSERT INTO exports(export_id,layout_id,created_at,state,destination,formats_json,artifacts_json) VALUES (?,?,?,?,?,?,?)",
                        (event_id, first_row["layout_id"], first_row["created_at"], "PREPARING",
                         str(destination), first_row["formats_json"], canonical_json(preparation)))
        result = self.store.recover()
        self.assertIn((event_id, "RECOVERY_REQUIRED"), result)
        self.assertEqual(len(self.store.search()), 1)
        self.assertEqual(self.store.search()[0]["export_id"], first)

    def test_t08_t09_forged_marker_and_modified_event_id_are_rejected(self):
        destination, row = self.interrupted()
        marker = json.loads((destination / OWNERSHIP_FILE).read_text())
        marker["event_id"] = "f" * 32
        (destination / OWNERSHIP_FILE).write_text(canonical_json(marker) + "\n")
        self.assertEqual(self.store.recover()[0][1], "RECOVERY_REQUIRED")
        self.assertEqual(self.store.search(), [])

    def test_t10_destination_identity_and_external_replacement_are_rejected(self):
        destination, row = self.interrupted()
        original = self.root / "original"
        destination.rename(original)
        shutil.copytree(original, destination)
        self.assertEqual(self.store.recover()[0][1], "RECOVERY_REQUIRED")
        self.assertEqual(self.store.search(), [])

    def test_t11_resealed_manifest_cannot_false_complete(self):
        destination, row = self.interrupted()
        csv_path = destination / "Plate_01.csv"
        csv_path.write_text(csv_path.read_text().replace("aaCG", "AAAA", 1))
        manifest_path = destination / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["artifacts"]["Plate_01.csv"] = sha256(csv_path.read_bytes())
        manifest_path.write_text(canonical_json(manifest) + "\n")
        self.assertEqual(self.store.recover()[0][1], "RECOVERY_REQUIRED")
        self.assertEqual(self.store.search(), [])

    def test_t12_t14_crash_boundaries_require_owned_publication(self):
        for boundary, expected in (("after_preparing", "FAILED"),
                                   ("after_publication", "COMPLETED"),
                                   ("after_pending", "COMPLETED"),
                                   ("before_completed", "COMPLETED")):
            local = HistoryStore(self.root / f"{boundary}.sqlite3")
            def fault(actual, wanted=boundary):
                if actual == wanted:
                    raise RuntimeError(wanted)
            with self.assertRaises(RuntimeError):
                local.export_current(self.root / f"out-{boundary}", self.plan, fault=fault)
            self.assertEqual(local.recover()[0][1], expected)
            count = len(local.search())
            self.assertEqual(count, 0 if expected == "FAILED" else 1)
            self.assertEqual(local.recover(), [])

    def test_t16_concurrent_attempts_have_one_owner(self):
        outcomes = []
        barrier = threading.Barrier(2)
        def run():
            barrier.wait()
            try:
                outcomes.append(("ok", self.store.export_current(self.root / "race", self.plan)[0]))
            except Exception as exc:
                outcomes.append(("error", str(exc)))
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sum(kind == "ok" for kind, _ in outcomes), 1)
        self.assertEqual(len(self.store.search()), 1)
        self.assertEqual(len(self.rows()), 1)

    def test_noncooperating_destination_creation_at_publish_fails_closed(self):
        destination = self.root / "external-race"
        def collide(source_path, destination_path):
            Path(destination_path).mkdir()
            return _rename_exclusive(source_path, destination_path)
        with patch("probe_plate_layout.exporting._rename_exclusive", side_effect=collide):
            with self.assertRaisesRegex(ContractError, "appeared during publication"):
                self.store.export_current(destination, self.plan)
        self.assertEqual(self.store.search(), [])
        self.assertEqual(self.store.recover()[0][1], "RECOVERY_REQUIRED")

    def test_duplicate_event_id_is_rejected_without_publication(self):
        class Fixed:
            def __init__(self, value): self.hex = value
        values = [Fixed("a" * 32), Fixed("1" * 32), Fixed("b" * 32)]
        with patch("probe_plate_layout.history.uuid.uuid4", side_effect=values):
            first, _ = self.store.export_current(self.root / "first", self.plan)
        self.assertEqual(first, "a" * 32)
        values = [Fixed("a" * 32), Fixed("2" * 32), Fixed("3" * 32)]
        with patch("probe_plate_layout.history.uuid.uuid4", side_effect=values):
            with self.assertRaisesRegex(ContractError, "identity or database constraint"):
                self.store.export_current(self.root / "duplicate-id", self.plan)
        self.assertFalse((self.root / "duplicate-id").exists())
        self.assertFalse((self.root / ".duplicate-id.ppld-lock").exists())

    def test_t17_symlink_destination_and_stale_reservation_fail_closed(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.root / "link"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ContractError):
            self.store.export_current(link, self.plan)
        lock = self.root / ".stale.ppld-lock"
        lock.write_text("stale")
        with self.assertRaisesRegex(ContractError, "already preparing"):
            self.store.export_current(self.root / "stale", self.plan)
        self.assertEqual(self.rows(), [])

    def test_t19_t21_immutability_reexport_and_backup(self):
        export_id, _ = self.store.export_current(self.root / "first", self.plan)
        entry = self.store.get(export_id)
        second_id, _ = self.store.reexport(export_id, self.root / "second")
        self.assertEqual(self.store.get(second_id)["layout"].assignments, entry["layout"].assignments)
        with sqlite3.connect(self.store.path) as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute("UPDATE exports SET destination='changed' WHERE export_id=?", (export_id,))
        backup = self.store.backup(self.root / "backup.sqlite3")
        restored = HistoryStore(backup)
        self.assertTrue(restored.verify_export(export_id))


if __name__ == "__main__":
    unittest.main()
