"""Synthetic preimage/transaction oracles; never an existing-user-DB test."""
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.db import asset_db as asset

class MigrationAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'legacy.sqlite3'
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE app_setting(setting_key TEXT PRIMARY KEY,setting_value TEXT NOT NULL,updated_at TEXT NOT NULL)')
            c.executemany('INSERT INTO app_setting VALUES(?,?,?)', [('design_half_len_min_nt','18','original'),('design_half_len_max_nt','23','original')])

    def state(self, db=None):
        db = db or self.db
        c = sqlite3.connect(db)
        try:
            return (c.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall(), c.execute('SELECT * FROM app_setting ORDER BY setting_key').fetchall())
        finally:
            c.close()

    def test_backup_refusal_preserves_exact_schema_and_bytes(self):
        before = (self.state(), self.db.read_bytes())
        report = asset.migrate_s1_v200_arm_defaults(self.db, _force_backup_error=True)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(before, (self.state(), self.db.read_bytes()))

    def test_midmigration_failure_rolls_back_schema_and_data_and_retries(self):
        before = self.state()
        failed = asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups', _inject_failure_after_changes=True)
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(before, self.state())
        first_backup = Path(failed['backup_path'])
        self.assertEqual(before, self.state(first_backup))
        backup_bytes = first_backup.read_bytes()
        ok = asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups')
        self.assertEqual(ok['status'], 'success')
        self.assertNotEqual(str(first_backup), ok['backup_path'])
        self.assertEqual(backup_bytes, first_backup.read_bytes())
        self.assertEqual(before, self.state(Path(ok['backup_path'])))
        self.assertEqual(asset.migrate_s1_v200_arm_defaults(self.db)['status'], 'already_applied')

    def test_schema_preparation_failure_rolls_back(self):
        before = self.state()
        with patch.object(asset, '_s1_create_migration_audit_schema', side_effect=sqlite3.OperationalError('injected schema failure')):
            report = asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups')
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(before, self.state())

    def test_interruption_rolls_back_and_preserves_preimage(self):
        before = self.state()
        with patch.object(asset, '_s1_apply_change', side_effect=KeyboardInterrupt('interrupted')):
            with self.assertRaises(KeyboardInterrupt):
                asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups')
        self.assertEqual(before, self.state())
        images = list((self.root/'backups').glob('*.sqlite3'))
        self.assertEqual(len(images), 1)
        self.assertEqual(before, self.state(images[0]))

    def test_backup_fsync_failure_prevents_all_schema_mutation(self):
        before = (self.state(), self.db.read_bytes())
        with patch.object(asset.os, 'fsync', side_effect=OSError('injected durable backup failure')):
            result = asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(before, (self.state(), self.db.read_bytes()))
        self.assertEqual(list((self.root/'backups').iterdir()), [])

    def test_wal_committed_preimage_is_in_backup(self):
        writer = sqlite3.connect(self.db)
        try:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO app_setting VALUES('wal_sentinel','committed','before')")
            writer.commit()
            before = self.state()
            self.assertGreater(Path(str(self.db)+'-wal').stat().st_size, 0)
            report = asset.migrate_s1_v200_arm_defaults(self.db, backup_dir=self.root/'backups')
            self.assertEqual(report['status'], 'success')
            self.assertEqual(before, self.state(Path(report['backup_path'])))
        finally:
            writer.close()

    def test_active_writer_refused_without_schema_mutation(self):
        before = self.state()
        writer = sqlite3.connect(self.db)
        writer.execute('BEGIN IMMEDIATE')
        original = asset.connect_asset_db
        def bounded(path):
            connection = original(path)
            connection.execute('PRAGMA busy_timeout=30')
            return connection
        try:
            with patch.object(asset, 'connect_asset_db', side_effect=bounded):
                result = asset.migrate_s1_v200_arm_defaults(self.db)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('locked', result['errors'][0]['message'])
            self.assertEqual(before, self.state())
        finally:
            writer.rollback()
            writer.close()

    def test_custom_settings_are_preserved_without_unneeded_schema_writes(self):
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE app_setting SET setting_value='21' WHERE setting_key='design_half_len_min_nt'")
        before = (self.state(), self.db.read_bytes())
        result = asset.migrate_s1_v200_arm_defaults(self.db)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['planned_changes'], [])
        self.assertEqual(before, (self.state(), self.db.read_bytes()))
