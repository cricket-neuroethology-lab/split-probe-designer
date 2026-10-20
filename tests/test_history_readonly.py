import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer.db.history_db import get_run_output_dir, get_run_output_dir_readonly
from split_probe_designer.db.readonly import readonly_database, ReadonlyDatabaseError
from split_probe_designer.application.native_export import NativeExportService
from split_probe_designer.provenance import ProvenanceError


def observe(path):
    result={}
    for suffix in ('','-wal','-shm','-journal'):
        p=Path(str(path)+suffix)
        if p.exists():
            s=p.lstat();result[suffix]=(hashlib.sha256(p.read_bytes()).hexdigest(),s.st_dev,s.st_ino,s.st_nlink,s.st_size,s.st_mode,s.st_uid,s.st_gid,s.st_mtime_ns,s.st_ctime_ns)
        else:result[suffix]=None
    return result


class ReadonlyHistoryTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.db=self.root/'history with space 日本語.sqlite3';self.run=self.root/'run';self.run.mkdir()
        (self.run/'run_context.json').write_text(json.dumps(dict(run_id='READONLY_TEST',history_db_path=str(self.db))))

    def legacy(self):
        c=sqlite3.connect(self.db)
        try:c.execute('CREATE TABLE audit_sentinel(x TEXT)');c.commit()
        finally:c.close()

    def current(self):
        c=sqlite3.connect(self.db)
        try:
            c.execute('CREATE TABLE run(run_id TEXT,output_dir TEXT)');c.execute('INSERT INTO run VALUES(?,?)',('READONLY_TEST',str(self.run)));c.commit()
        finally:c.close()

    def test_legacy_for_run_refuses_without_schema_content_or_metadata_changes(self):
        self.legacy();before=observe(self.db)
        with self.assertRaisesRegex(ProvenanceError,'History/run root binding unavailable: READONLY_HISTORY_SCHEMA_UNAVAILABLE'):NativeExportService.for_run(self.run)
        self.assertEqual(observe(self.db),before)
        with readonly_database(self.db) as c:self.assertEqual([r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")],['audit_sentinel'])

    def test_missing_history_does_not_create_file_or_parent(self):
        missing=self.root/'absent parent/history.sqlite3'
        with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_DATABASE_MISSING'):get_run_output_dir_readonly(missing,run_id='R')
        self.assertFalse(missing.parent.exists())

    def test_modern_mapping_and_three_projection_reads_preserve_every_byte(self):
        self.current();run_db=self.run/'run_db.sqlite3';c=sqlite3.connect(run_db)
        try:c.execute('CREATE TABLE audit_sentinel(x TEXT)');c.commit()
        finally:c.close()
        before=(observe(self.db),observe(run_db));service=NativeExportService.for_run(self.run)
        self.assertEqual(get_run_output_dir_readonly(self.db,run_id='READONLY_TEST'),str(self.run))
        self.assertEqual(service._read_primer3_rows(str(self.db),'READONLY_TEST'),[])
        self.assertEqual(service._read_candidate_scores(str(self.db),'READONLY_TEST'),({},False))
        self.assertEqual(service._read_display_subset_index(str(self.db),'READONLY_TEST'),{})
        self.assertEqual((observe(self.db),observe(run_db)),before)

    def test_committed_wal_refuses_before_sqlite_connection_without_shm_change(self):
        keeper=sqlite3.connect(self.db)
        try:
            keeper.execute('PRAGMA journal_mode=WAL');keeper.execute('PRAGMA wal_autocheckpoint=0');keeper.execute('CREATE TABLE run(run_id TEXT,output_dir TEXT)');keeper.commit()
            self.assertGreater(Path(str(self.db)+'-wal').stat().st_size,0);before=observe(self.db)
            with patch.object(sqlite3,'connect',side_effect=AssertionError('SQLite opened with required WAL')):
                with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_UNCHECKPOINTED_WAL_OR_JOURNAL'):get_run_output_dir_readonly(self.db,run_id='R')
            self.assertEqual(observe(self.db),before)
        finally:keeper.close()

    def test_checkpointed_wal_with_existing_shm_remains_unchanged(self):
        keeper=sqlite3.connect(self.db)
        try:
            keeper.execute('PRAGMA journal_mode=WAL');keeper.execute('CREATE TABLE run(run_id TEXT,output_dir TEXT)');keeper.execute('INSERT INTO run VALUES(?,?)',('READONLY_TEST',str(self.run)));keeper.commit()
            self.assertEqual(keeper.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone(),(0,0,0))
            self.assertTrue(Path(str(self.db)+'-shm').exists());before=observe(self.db)
            self.assertEqual(get_run_output_dir_readonly(self.db,run_id='READONLY_TEST'),str(self.run))
            self.assertEqual(observe(self.db),before)
        finally:keeper.close()

    def test_hot_journal_refuses_without_recovery(self):
        self.current();Path(str(self.db)+'-journal').write_bytes(b'UNTRUSTED_ROLLBACK_STATE');before=observe(self.db)
        with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_UNCHECKPOINTED_WAL_OR_JOURNAL'):get_run_output_dir_readonly(self.db,run_id='READONLY_TEST')
        self.assertEqual(observe(self.db),before)

    def test_ordinary_write_lookup_retains_explicit_initialization(self):
        self.legacy();before=observe(self.db)
        self.assertEqual(get_run_output_dir(self.db,run_id='MISSING'),'');self.assertNotEqual(observe(self.db),before)
        with readonly_database(self.db) as c:self.assertIn('run',[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")])

    def test_readonly_query_cannot_mutate_and_wrong_root_still_refuses(self):
        self.current();before=observe(self.db)
        with readonly_database(self.db) as c:
            with self.assertRaises(sqlite3.OperationalError):c.execute('CREATE TABLE forbidden(x)')
        self.assertEqual(observe(self.db),before)
        other=self.root/'other';other.mkdir();(other/'run_context.json').write_bytes((self.run/'run_context.json').read_bytes())
        with self.assertRaisesRegex(ProvenanceError,'History/run root binding differs'):NativeExportService.for_run(other)
        self.assertEqual(observe(self.db),before)

    def test_duplicate_mapping_and_symlink_ancestor_refuse(self):
        self.current();c=sqlite3.connect(self.db)
        try:c.execute('INSERT INTO run VALUES(?,?)',('READONLY_TEST',str(self.run)));c.commit()
        finally:c.close()
        before=observe(self.db)
        with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_HISTORY_AMBIGUOUS_RUN'):get_run_output_dir_readonly(self.db,run_id='READONLY_TEST')
        self.assertEqual(observe(self.db),before)
        link=self.root/'alias';link.symlink_to(self.root,target_is_directory=True)
        with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_SYMLINK_REFUSED'):
            with readonly_database(link/self.db.name):self.fail('symlink accepted')

    def test_observed_concurrent_mutation_is_detected_before_result_returns(self):
        self.current()
        with self.assertRaisesRegex(ReadonlyDatabaseError,'READONLY_DATABASE_OR_SIDECAR_CHANGED'):
            with readonly_database(self.db) as c:
                c.execute('SELECT * FROM run').fetchall();Path(str(self.db)+'-shm').write_bytes(b'CONCURRENT_COORDINATION_CHANGE')
