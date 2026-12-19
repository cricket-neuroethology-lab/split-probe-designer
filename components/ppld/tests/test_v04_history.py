from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from probe_plate_layout.gui import MainWindow, StorageManagementDialog
from probe_plate_layout.history import (HistorySchemaError, HistoryStore, _SCHEMA_V1,
                                        _SCHEMA_V2, snapshot_hash, snapshot_payload)
from probe_plate_layout.models import ContractError, ExportPlan, NamingPolicy
from probe_plate_layout.placement import build_plan
from probe_plate_layout.session import Session
from .helpers import source


APP = QApplication.instance() or QApplication([])


class V04HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ppld-v04-')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.a = source(self.root, ['Alpha', 'βeta'], 'a.fa', prefix='A')
        self.b = source(self.root, ['Gamma'], 'b.fa', prefix='B')
        self.layout = build_plan([self.a, self.b])
        self.store = HistoryStore(self.root / 'history.sqlite3')

    def test_save_only_is_explicit_atomic_and_deduplicated(self):
        before = set(self.root.iterdir())
        layout_id, created = self.store.save_layout(self.layout)
        self.assertTrue(created)
        self.assertEqual(set(self.root.iterdir()) - before, set())
        self.assertEqual(self.store.search(), [])
        self.assertEqual([row['layout_id'] for row in self.store.search_layouts()], [layout_id])
        repeated, created = self.store.save_layout(self.layout)
        self.assertEqual(repeated, layout_id)
        self.assertFalse(created)
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM exports').fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM history_audit WHERE action='SAVE'").fetchone()[0], 1)

    def test_edit_as_new_is_unsaved_then_self_contained_child(self):
        parent_id, _ = self.store.save_layout(self.layout)
        parent_payload = snapshot_payload(self.store.get_layout(parent_id)['layout'])
        Path(self.a.path).unlink()
        Path(self.b.path).unlink()
        session = Session()
        session.load_layout(self.store.get_layout(parent_id)['layout'], parent_id)
        self.assertEqual(len(self.store.search_layouts()), 1)
        session.naming = replace(session.naming, preserve_original=False, prefix='Child_')
        session.recompute()
        child_id, created = self.store.save_layout(session.plan, parent_layout_id=parent_id)
        self.assertTrue(created)
        child = self.store.get_layout(child_id)
        self.assertEqual(child['parent_layout_id'], parent_id)
        self.assertEqual(snapshot_payload(self.store.get_layout(parent_id)['layout']), parent_payload)
        self.assertTrue(all(a.output_name.startswith('Child_') for a in child['layout'].assignments))
        self.assertEqual([s.raw_bytes for s in child['layout'].sources],
                         [s.raw_bytes for s in self.layout.sources])

    def test_saved_layout_exports_twice_without_recomputation(self):
        layout_id, _ = self.store.save_layout(self.layout)
        Path(self.a.path).unlink()
        Path(self.b.path).unlink()
        first, _ = self.store.export_saved_layout(layout_id, self.root / 'one', ('csv',))
        second, _ = self.store.export_saved_layout(layout_id, self.root / 'two', ('tsv',))
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.get(first)['layout_id'], layout_id)
        self.assertEqual(self.store.get(second)['layout_id'], layout_id)
        self.assertEqual(len(self.store.search_layouts()), 1)
        self.assertEqual(len(self.store.search()), 2)

    def test_failed_working_export_never_creates_visible_layout(self):
        def fault(boundary):
            if boundary == 'after_preparing':
                raise OSError('injected failure')
        with self.assertRaises(OSError):
            self.store.export_current(self.root / 'failed', ExportPlan(self.layout, ('csv',)), fault=fault)
        self.assertEqual(self.store.search_layouts(), [])
        self.assertEqual(self.store.search(), [])

    def test_soft_delete_restore_and_external_files_unchanged(self):
        layout_id, _ = self.store.save_layout(self.layout)
        export_id, destination = self.store.export_saved_layout(layout_id, self.root / 'published', ('csv',))
        artifact_hashes = {p.name: p.read_bytes() for p in destination.iterdir()}
        self.store.soft_delete('EXPORT', export_id, reason='test')
        self.assertEqual(self.store.search(), [])
        self.assertTrue(destination.is_dir())
        self.store.restore('EXPORT', export_id)
        self.assertEqual([r['export_id'] for r in self.store.search()], [export_id])
        self.assertEqual({p.name: p.read_bytes() for p in destination.iterdir()}, artifact_hashes)
        self.store.soft_delete('LAYOUT', layout_id)
        self.assertEqual(self.store.search_layouts(), [])
        self.store.restore('LAYOUT', layout_id)
        self.assertEqual([r['layout_id'] for r in self.store.search_layouts()], [layout_id])

    def test_permanent_delete_dependency_guards_and_isolated_delete(self):
        parent_id, _ = self.store.save_layout(self.layout)
        changed = replace(self.layout, naming=NamingPolicy(preserve_original=False, prefix='child_'))
        from probe_plate_layout.placement import build_plan
        changed = build_plan(changed.sources, changed.policy, changed.naming, changed.overrides)
        child_id, _ = self.store.save_layout(changed, parent_layout_id=parent_id)
        self.store.soft_delete('LAYOUT', parent_id)
        with self.assertRaisesRegex(ContractError, 'child'):
            self.store.permanent_delete('LAYOUT', parent_id)
        isolated = build_plan([self.a])
        isolated_id, _ = self.store.save_layout(isolated)
        self.store.soft_delete('LAYOUT', isolated_id)
        self.store.permanent_delete('LAYOUT', isolated_id)
        with self.assertRaises(ContractError):
            self.store.get_layout(isolated_id, include_deleted=True)
        self.assertIsNotNone(self.store.get_layout(child_id))

    def test_export_permanent_delete_preserves_directory(self):
        layout_id, _ = self.store.save_layout(self.layout)
        export_id, destination = self.store.export_saved_layout(layout_id, self.root / 'published', ('csv',))
        self.store.soft_delete('EXPORT', export_id)
        self.store.permanent_delete('EXPORT', export_id)
        self.assertTrue((destination / 'Plate_01.csv').is_file())
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM exports WHERE export_id=?', (export_id,)).fetchone()[0], 0)

    def test_storage_metrics_backup_compact_and_audit(self):
        layout_id, _ = self.store.save_layout(self.layout)
        self.store.soft_delete('LAYOUT', layout_id)
        before = self.store.storage_metrics()
        backup, after = self.store.compact(self.root / 'precompact.sqlite3')
        self.assertTrue(backup.is_file())
        self.assertEqual(HistoryStore(backup).schema_version, 2)
        self.assertEqual(before['deleted_layouts'], after['deleted_layouts'])
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM history_audit WHERE action='COMPACT'").fetchone()[0], 1)

    def test_v1_migration_preserves_snapshot_and_ids_with_backup(self):
        legacy = self.root / 'legacy.sqlite3'
        con = sqlite3.connect(legacy)
        con.executescript(_SCHEMA_V1)
        payload = snapshot_payload(self.layout)
        payload['schema'] = 'PPLD_HISTORY_SNAPSHOT_V1'
        payload['schema_version'] = 1
        payload['algorithm_version'] = 'PPLD_PLACEMENT_V1'
        layout_id = 'legacy-layout'
        con.execute('INSERT INTO layouts VALUES (?,?,?,?,?,?,?)',
                    (layout_id, '2026-10-15T00:00:00Z', json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
                     snapshot_hash(payload), '0.3.1', 'PPLD_PLACEMENT_V1', 1))
        for order, item in enumerate(payload['sources']):
            con.execute('INSERT INTO history_sources VALUES (?,?,?,?,?,?)',
                        (layout_id, order, item['instance_id'], item['filename'], item['path'], item['sha256']))
            for record in item['records']:
                con.execute('INSERT OR IGNORE INTO history_targets VALUES (?,?)', (layout_id, record['target']))
        from probe_plate_layout.exporting import canonical_json
        from probe_plate_layout.fasta import sha256
        for order, item in enumerate(payload['assignments']):
            con.execute('INSERT INTO history_assignments VALUES (?,?,?,?,?,?,?,?)',
                        (layout_id, order, item['source_id'], item['candidate'], item['side'], item['plate'], item['well'],
                         sha256(canonical_json(item).encode())))
        con.execute("INSERT INTO exports(export_id,layout_id,created_at,completed_at,state,destination,formats_json,verification_status) VALUES (?,?,?,?,?,?,?,?)",
                    ('legacy-export', layout_id, '2026-10-15T00:00:00Z', '2026-10-15T00:00:01Z',
                     'COMPLETED', str(self.root / 'legacy-output'), '["csv"]', 'VERIFIED'))
        con.execute('PRAGMA user_version=1')
        con.commit()
        con.close()
        migrated = HistoryStore(legacy)
        self.assertEqual(migrated.schema_version, 2)
        self.assertTrue(migrated.migration_backup.is_file())
        self.assertEqual(migrated.get_layout(layout_id)['layout'].assignments, self.layout.assignments)
        self.assertEqual(HistoryStore(legacy).schema_version, 2)

    def test_v2_schema_collation_fk_timing_and_trigger_are_admitted_exactly(self):
        cases = {
            'collation': _SCHEMA_V2.replace(
                'UNIQUE(layout_id,plate,well)',
                'UNIQUE(layout_id,plate,well COLLATE NOCASE)'),
            'fk-timing': _SCHEMA_V2.replace(
                'parent_layout_id TEXT REFERENCES layouts(layout_id) DEFERRABLE INITIALLY DEFERRED',
                'parent_layout_id TEXT REFERENCES layouts(layout_id) NOT DEFERRABLE INITIALLY IMMEDIATE'),
            'trigger': _SCHEMA_V2.replace(
                "BEGIN SELECT RAISE(ABORT,'layout snapshot payload is immutable'); END;",
                'BEGIN SELECT 1; END;', 1),
        }
        for label, schema in cases.items():
            with self.subTest(label=label):
                path = self.root / f'bad-{label}.sqlite3'
                con = sqlite3.connect(path)
                con.executescript(schema)
                con.execute('PRAGMA user_version=2')
                con.commit()
                con.close()
                before = path.read_bytes()
                with self.assertRaises(HistorySchemaError):
                    HistoryStore(path)
                self.assertEqual(path.read_bytes(), before)

    def test_interrupted_migration_rolls_back_and_preserves_v1_backup(self):
        legacy = self.root / 'interrupted.sqlite3'
        con = sqlite3.connect(legacy)
        con.executescript(_SCHEMA_V1)
        con.execute('PRAGMA user_version=1')
        con.commit()
        con.close()
        import probe_plate_layout.history as history_module
        original = history_module._execute_script_transactional

        def interrupted(connection, script):
            original(connection, script)
            raise OSError('injected migration interruption')

        with patch.object(history_module, '_execute_script_transactional', interrupted), self.assertRaises(ContractError):
            HistoryStore(legacy)
        with sqlite3.connect(legacy) as check:
            self.assertEqual(check.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(check.execute("SELECT COUNT(*) FROM pragma_table_info('layouts') WHERE name='visible'").fetchone()[0], 0)
        backups = list(self.root.glob('interrupted.sqlite3.pre-v2-*.sqlite3'))
        self.assertEqual(len(backups), 1)

    def test_v1_live_wal_migration_keeps_committed_content(self):
        legacy = self.root / 'wal-v1.sqlite3'
        con = sqlite3.connect(legacy)
        con.executescript(_SCHEMA_V1)
        con.execute('PRAGMA user_version=1')
        con.commit()
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA wal_autocheckpoint=0')
        con.execute('CREATE TABLE wal_probe(value TEXT)')
        con.execute("INSERT INTO wal_probe VALUES ('committed')")
        con.commit()
        migrated = HistoryStore(legacy)
        self.assertEqual(migrated.schema_version, 2)
        with sqlite3.connect(legacy) as check:
            self.assertEqual(check.execute("SELECT value FROM wal_probe").fetchone()[0], 'committed')
        con.close()


class V04GuiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ppld-v04-gui-')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.source = source(self.root, ['A'], 'gui.fa')
        self.window = MainWindow(history_path=self.root / 'history.sqlite3')
        self.window.timer.stop()
        self.window.show()
        APP.processEvents()
        self.alerts = []
        self.window.alert = lambda *args: self.alerts.append(args)
        self.addCleanup(self.window.close)

    def test_save_open_edit_as_new_and_delete_restore_gui(self):
        self.window.import_paths([self.source.path])
        QTest.mouseClick(self.window.save_layout_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.layout_table.rowCount(), 1)
        self.assertEqual(self.window.history_table.rowCount(), 0)
        layout_id = self.window.history.search_layouts()[0]['layout_id']
        self.window.layout_table.selectRow(0)
        self.window.history_views.setCurrentIndex(0)
        self.window.open_history()
        self.assertEqual(self.window.history_entry['layout_id'], layout_id)
        self.window.edit_history_as_new()
        self.assertEqual(self.window.session.parent_layout_id, layout_id)
        self.assertEqual(len(self.window.history.search_layouts()), 1)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.window.history_views.setCurrentIndex(0)
            self.window.layout_table.selectRow(0)
            self.window.delete_history_item()
        self.assertEqual(self.window.layout_table.rowCount(), 0)
        dialog = StorageManagementDialog(self.window.history, self.window)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.items.rowCount(), 1)
        dialog.items.selectRow(0)
        dialog.restore_selected()
        self.window.refresh_history()
        self.assertEqual(self.window.layout_table.rowCount(), 1)


if __name__ == '__main__':
    unittest.main()
