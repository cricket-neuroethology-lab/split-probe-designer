from dataclasses import replace
from pathlib import Path
import itertools
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from probe_plate_layout.exporting import verify_snapshot_bundle
from probe_plate_layout.history import HistoryStore, SCHEMA_VERSION
from probe_plate_layout.models import ContractError, ExportPlan, PlacementPolicy
from probe_plate_layout.placement import build_plan
from .helpers import source


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ppld-history-")
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.a = source(self.root, ["Alpha", "βeta"], "同名.fa", prefix="A")
        self.b = source(self.root, ["Alpha"], "second.fa", prefix="B")
        self.plan = ExportPlan(build_plan([self.a, self.b]))
        self.store = HistoryStore(self.root / "history.sqlite3")

    def test_export_saved_only_after_success_search_and_exact_snapshot(self):
        export_id, destination = self.store.export_current(self.root / "out", self.plan)
        self.assertEqual(self.store.schema_version, SCHEMA_VERSION)
        result = self.store.search(target="βeta", filename="同名")
        self.assertEqual([row["export_id"] for row in result], [export_id])
        entry = self.store.get(export_id)
        self.assertEqual(entry["layout"].assignments, self.plan.layout.assignments)
        self.assertEqual([s.records for s in entry["layout"].sources], [s.records for s in self.plan.layout.sources])
        self.assertEqual(entry["layout"].policy, self.plan.layout.policy)
        self.assertEqual(entry["layout"].naming, self.plan.layout.naming)
        self.assertTrue(self.store.verify_export(export_id))
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute("SELECT state FROM exports").fetchone()[0], "COMPLETED")
        self.assertTrue(verify_snapshot_bundle(destination, self.plan))

    def test_missing_original_sources_do_not_block_view_or_reexport(self):
        export_id, _ = self.store.export_current(self.root / "first", self.plan)
        Path(self.a.path).unlink()
        Path(self.b.path).unlink()
        second_id, destination = self.store.reexport(export_id, self.root / "second", ("csv", "tsv"))
        second = self.store.get(second_id)
        self.assertEqual(second["parent_export_id"], export_id)
        self.assertEqual(second["layout_id"], self.store.get(export_id)["layout_id"])
        self.assertEqual(second["layout"].assignments, self.plan.layout.assignments)
        self.assertTrue(verify_snapshot_bundle(destination, ExportPlan(second["layout"], ("csv", "tsv"))))

    def test_completed_rows_and_children_are_immutable(self):
        export_id, _ = self.store.export_current(self.root / "out", self.plan)
        layout_id = self.store.get(export_id)["layout_id"]
        for sql, values in [
            ("UPDATE exports SET destination='x' WHERE export_id=?", (export_id,)),
            ("DELETE FROM exports WHERE export_id=?", (export_id,)),
            ("UPDATE layouts SET snapshot_sha256='x' WHERE layout_id=?", (layout_id,)),
            ("DELETE FROM history_sources WHERE layout_id=?", (layout_id,)),
            ("UPDATE history_targets SET target='x' WHERE layout_id=?", (layout_id,)),
            ("DELETE FROM history_assignments WHERE layout_id=?", (layout_id,)),
        ]:
            with self.subTest(sql=sql), sqlite3.connect(self.store.path) as con, self.assertRaises(sqlite3.IntegrityError):
                con.execute("PRAGMA foreign_keys=ON")
                con.execute(sql, values)

    def test_snapshot_and_normalized_row_tampering_detected(self):
        cases = [
            ("sequence", "UPDATE layouts SET snapshot_json=replace(snapshot_json,'aaCG','AAAA') WHERE layout_id=?"),
            ("snapshot_hash", "UPDATE layouts SET snapshot_sha256=printf('%064d',0) WHERE layout_id=?"),
            ("source_hash", "UPDATE history_sources SET source_sha256=printf('%064d',0) WHERE layout_id=?"),
            ("assignment_hash", "UPDATE history_assignments SET assignment_sha256=printf('%064d',0) WHERE layout_id=?"),
        ]
        for label, sql in cases:
            with self.subTest(label=label):
                local = HistoryStore(self.root / f"{label}.sqlite3")
                export_id, _ = local.export_current(self.root / f"out-{label}", self.plan)
                layout_id = local.get(export_id)["layout_id"]
                with sqlite3.connect(local.path) as con:
                    con.execute("DROP TRIGGER immutable_layout_update") if label in {"sequence", "snapshot_hash"} else None
                    if label == "source_hash": con.execute("DROP TRIGGER immutable_source_update")
                    if label == "assignment_hash": con.execute("DROP TRIGGER immutable_assignment_update")
                    con.execute(sql, (layout_id,))
                with self.assertRaises(ContractError):
                    local.get(export_id)

    def test_export_byte_manifest_and_count_tampering_detected(self):
        export_id, destination = self.store.export_current(self.root / "out", self.plan)
        csv_path = destination / "Plate_01.csv"
        csv_path.write_text(csv_path.read_text().replace("aaCG", "AAAA", 1))
        with self.assertRaises(ContractError): self.store.verify_export(export_id)
        local = HistoryStore(self.root / "counts.sqlite3")
        eid, _ = local.export_current(self.root / "counts", self.plan)
        lid = local.get(eid)["layout_id"]
        with sqlite3.connect(local.path) as con:
            con.execute("DROP TRIGGER immutable_assignment_delete")
            con.execute("DELETE FROM history_assignments WHERE layout_id=? AND assignment_order=0", (lid,))
        with self.assertRaises(ContractError): local.get(eid)

    def test_fault_boundaries_and_recovery(self):
        expected = {"after_preparing": "FAILED", "after_publication": "COMPLETED",
                    "after_pending": "COMPLETED", "before_completed": "COMPLETED"}
        for boundary, state in expected.items():
            with self.subTest(boundary=boundary):
                local = HistoryStore(self.root / f"fault-{boundary}.sqlite3")
                def fault(actual):
                    if actual == boundary:
                        raise RuntimeError("injected " + actual)
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    local.export_current(self.root / ("dest-" + boundary), self.plan, fault=fault)
                result = local.recover()
                self.assertEqual(result[0][1], state)

    def test_failure_modes_never_claim_completed(self):
        existing = self.root / "exists"
        existing.mkdir()
        with self.assertRaises(ContractError): self.store.export_current(existing, self.plan)
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM exports").fetchone()[0], 0)
        with self.assertRaises(ContractError): self.store.export_current(self.root / "bad", ExportPlan(self.plan.layout, ("pdf",)))
        with sqlite3.connect(self.store.path) as con:
            self.assertNotEqual(con.execute("SELECT state FROM exports ORDER BY rowid DESC LIMIT 1").fetchone()[0], "COMPLETED")

    def test_backup_api_verification_and_no_overwrite(self):
        export_id, _ = self.store.export_current(self.root / "out", self.plan)
        backup = self.store.backup(self.root / "history-backup.sqlite3")
        restored = HistoryStore(backup)
        self.assertEqual(restored.get(export_id)["layout"].assignments, self.plan.layout.assignments)
        with self.assertRaises(ContractError): self.store.backup(backup)

    def test_all_eight_modes_unicode_duplicate_labels_reorder_and_multiplate(self):
        first_dir, second_dir = self.root / 'one', self.root / 'two'
        first_dir.mkdir(); second_dir.mkdir()
        first = source(first_dir, ['日本語', 'A'], 'duplicate.fa', prefix='一')
        second = source(second_dir, ['日本語'], 'duplicate.fa', prefix='二')
        first = replace(first, instance_id='duplicate-first')
        second = replace(second, instance_id='duplicate-second')
        for index, (orientation, allocation, spanning) in enumerate(itertools.product(
                ('Horizontal', 'Vertical'), ('Target-separated', 'Continuous'), ('Allow', 'Disallow'))):
            layout = build_plan([second, first], PlacementPolicy(orientation, allocation, spanning))
            local = HistoryStore(self.root / f'mode-{index}.sqlite3')
            export_id, _ = local.export_current(self.root / f'mode-out-{index}', ExportPlan(layout, ('csv',)))
            saved = local.get(export_id)['layout']
            self.assertEqual(saved.assignments, layout.assignments)
            self.assertEqual([s.instance_id for s in saved.sources], [second.instance_id, first.instance_id])
        many = source(self.root, ['多'] * 49, 'multiple-plates.fa')
        eid, _ = self.store.export_current(self.root / 'multiple-plates', ExportPlan(build_plan([many]), ('csv',)))
        self.assertEqual(len({a.plate for a in self.store.get(eid)['layout'].assignments}), 2)

    def test_concurrent_same_destination_and_publication_failures(self):
        outcomes = []
        def run():
            try:
                outcomes.append(('ok', self.store.export_current(self.root / 'race', self.plan)[0]))
            except Exception as exc:
                outcomes.append(('error', str(exc)))
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual([kind for kind, _ in outcomes].count('ok'), 1)
        self.assertEqual([kind for kind, _ in outcomes].count('error'), 1)
        with patch('probe_plate_layout.exporting._rename_exclusive', side_effect=OSError('injected rename failure')):
            with self.assertRaisesRegex(OSError, 'rename failure'):
                self.store.export_current(self.root / 'rename-fail', self.plan)
        with patch('probe_plate_layout.exporting._write_workbook', side_effect=OSError('injected disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.store.export_current(self.root / 'disk-full', self.plan)
        with sqlite3.connect(self.store.path) as con:
            states = [row[0] for row in con.execute("SELECT state FROM exports WHERE destination LIKE '%rename-fail' OR destination LIKE '%disk-full'")]
        self.assertEqual(states, ['FAILED', 'FAILED'])

    def test_target_index_tampering_and_coordinated_rehash_trust_limit(self):
        export_id, _ = self.store.export_current(self.root / 'out', self.plan)
        layout_id = self.store.get(export_id)['layout_id']
        with sqlite3.connect(self.store.path) as con:
            con.execute('DROP TRIGGER immutable_target_update')
            con.execute("UPDATE history_targets SET target='forged' WHERE layout_id=? AND target='Alpha'", (layout_id,))
        with self.assertRaises(ContractError): self.store.get(export_id)
        # A writer controlling snapshot, normalized rows and every self-contained
        # hash can manufacture internally consistent evidence. This documented
        # trust limit requires an external backup/hash anchor to detect.

    def test_invalid_assignment_cannot_enter_history(self):
        bad = replace(self.plan.layout.assignments[0], side="P2")
        layout = replace(self.plan.layout, assignments=(bad,) + self.plan.layout.assignments[1:])
        with self.assertRaises(ContractError): self.store.export_current(self.root / "invalid", ExportPlan(layout))
        self.assertEqual(self.store.search(), [])

    def test_corrupt_database_is_not_replaced_with_empty_history(self):
        path = self.root / 'corrupt.sqlite3'
        original = b'not a sqlite database\x00owner evidence'
        path.write_bytes(original)
        with self.assertRaisesRegex(ContractError, 'History database'):
            HistoryStore(path)
        self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
