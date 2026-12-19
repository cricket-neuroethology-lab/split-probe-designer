import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from split_probe_designer import portable_snapshot as ps
from split_probe_designer.export import _publication as publication
try:
    from .portable_fixture import fixture, admit_test_catalog
except ImportError:
    from portable_fixture import fixture, admit_test_catalog

class CaptureAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.m, self.policy, self.freeze, _ = fixture(self.root / 'input')
        prepared = ps.prepare_test_capture(self.m, self.root / 'input', test_policy=self.policy, held_freeze=self.freeze)
        self.policy = admit_test_catalog(self.m, self.policy)
        self.prepared = ps.finalize_test_capture(prepared, test_policy=self.policy)
        self.out = self.root / 'out'
        self.out.mkdir()
        self.snapshot = self.out / self.m['payload']['snapshot_id']
    def publish(self):
        return ps.publish_test_capture(self.prepared, self.out, test_policy=self.policy)
    def assert_incomplete(self):
        self.assertFalse((self.snapshot / 'COMPLETE.json').exists())
        self.assertEqual(ps.verify_portable_snapshot(self.snapshot, test_policy=self.policy)['verdict'], 'INCOMPLETE')
    def test_happy_exact_inventory_single_link_and_refuse_retry(self):
        root = self.publish()
        self.assertEqual(ps.verify_portable_snapshot(root, test_policy=self.policy)['verdict'], 'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
        self.assertFalse((root / '.complete.pending').exists())
        self.assertEqual((root / 'COMPLETE.json').stat().st_nlink, 1)
        before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}
        with self.assertRaises(FileExistsError): self.publish()
        self.assertEqual(before, {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()})
    def fault_stage(self, stage, kind=OSError):
        def fault(actual):
            if actual == stage: raise kind('INJECTED_' + stage)
        with patch.object(ps, '_capture_publication_fault', side_effect=fault):
            with self.assertRaises(kind) as raised: self.publish()
        if stage in ('after_marker_temp_unlink', 'after_final_directory_sync'):
            self.assertIsInstance(raised.exception, ps.CapturePublicationOutcome)
            self.assertTrue(raised.exception.committed)
            self.assertEqual(raised.exception.durability, 'OS_SYNC_CONFIRMED' if stage == 'after_final_directory_sync' else 'UNCONFIRMED')
            self.assertEqual(ps.verify_portable_snapshot(self.snapshot, test_policy=self.policy)['verdict'], 'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
            self.assertEqual(ps.recover_test_capture(self.prepared, self.out, test_policy=self.policy), self.snapshot)
            self.assertEqual(ps.recover_test_capture(self.prepared, self.out, test_policy=self.policy), self.snapshot)
        else:
            self.assert_incomplete()
    def test_interrupt_after_payload(self): self.fault_stage('after_payload')
    def test_interrupt_after_marker_file_sync(self): self.fault_stage('after_marker_file_sync')
    def test_interrupt_before_link(self): self.fault_stage('before_marker_link')
    def test_interrupt_after_link(self): self.fault_stage('after_marker_link')
    def test_interrupt_after_marker_directory_sync(self): self.fault_stage('after_marker_directory_sync')
    def test_interrupt_after_pending_unlink(self): self.fault_stage('after_marker_temp_unlink')
    def test_interrupt_after_final_directory_sync(self): self.fault_stage('after_final_directory_sync')
    def test_keyboard_interrupt_rolls_back_owned_link(self): self.fault_stage('after_marker_link', KeyboardInterrupt)
    def marker_io_failure(self, stage):
        realopen, realwrite, realfsync = os.open, os.write, os.fsync
        markerfd = [None]
        def opened(name, *args, **kwargs):
            fd = realopen(name, *args, **kwargs)
            if name == '.complete.pending': markerfd[0] = fd
            return fd
        def written(fd, data):
            if fd == markerfd[0] and stage == 'write':
                realwrite(fd, data[:17])
                raise OSError('INDEPENDENT_PARTIAL_MARKER_WRITE')
            return realwrite(fd, data)
        def synced(fd):
            if fd == markerfd[0] and stage == 'fsync': raise OSError('INDEPENDENT_MARKER_FSYNC')
            return realfsync(fd)
        with patch.object(ps.os, 'open', side_effect=opened), patch.object(ps.os, 'write', side_effect=written), patch.object(ps.os, 'fsync', side_effect=synced):
            with self.assertRaises(OSError): self.publish()
        self.assert_incomplete()
    def test_real_partial_marker_write_never_exposes_final(self): self.marker_io_failure('write')
    def test_marker_fsync_failure_never_exposes_final(self): self.marker_io_failure('fsync')
    def test_directory_sync_failure_after_link_removes_owned_marker(self):
        real = os.fsync
        fail = [False]
        def fault(stage):
            if stage == 'after_marker_link': fail[0] = True
        def sync(fd):
            if fail[0]:
                fail[0] = False
                raise OSError('DIRECTORY_FSYNC')
            return real(fd)
        with patch.object(ps, '_capture_publication_fault', side_effect=fault), patch.object(ps.os, 'fsync', side_effect=sync):
            with self.assertRaisesRegex(OSError, 'DIRECTORY_FSYNC'): self.publish()
        self.assert_incomplete()
    def test_marker_collision_preserves_foreign_file(self):
        def collision(stage):
            if stage == 'before_marker_link': (self.snapshot / 'COMPLETE.json').write_bytes(b'foreign')
        with patch.object(ps, '_capture_publication_fault', side_effect=collision):
            with self.assertRaises(FileExistsError): self.publish()
        self.assertEqual((self.snapshot / 'COMPLETE.json').read_bytes(), b'foreign')
        self.assertEqual(ps.verify_portable_snapshot(self.snapshot, test_policy=self.policy)['verdict'], 'INVALID')
    def test_unsupported_link_fails_closed_without_rename_fallback(self):
        with patch.object(ps.os, 'link', side_effect=OSError('NO_LINK')), patch.object(ps.os, 'replace', side_effect=AssertionError('replacement fallback')):
            with self.assertRaisesRegex(OSError, 'NO_LINK'): self.publish()
        self.assert_incomplete()
    def test_short_writes_complete_without_truncation(self):
        real = os.write
        with patch.object(ps.os, 'write', side_effect=lambda fd, data: real(fd, data[:13])): root = self.publish()
        self.assertEqual(ps.verify_portable_snapshot(root, test_policy=self.policy)['verdict'], 'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
    def test_zero_write_refuses_without_final_marker(self):
        with patch.object(ps.os, 'write', return_value=0):
            with self.assertRaisesRegex(ps.SnapshotError, 'SHORT_WRITE'): self.publish()
        self.assert_incomplete()
    def test_two_concurrent_publishers_exactly_one_succeeds(self):
        def worker(_):
            try: self.publish(); return 'OK'
            except FileExistsError: return 'COLLISION'
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(worker, range(2)))
        self.assertCountEqual(results, ['OK', 'COLLISION'])
        self.assertEqual(ps.verify_portable_snapshot(self.snapshot, test_policy=self.policy)['verdict'], 'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
    def test_rollback_failure_is_explicit_and_pending_refuses(self):
        real = os.unlink
        def unlink(name, *a, **kw):
            if name == 'COMPLETE.json': raise OSError('CLEANUP_DENIED')
            return real(name, *a, **kw)
        def fault(stage):
            if stage == 'after_marker_link': raise OSError('ORIGINAL_FAILURE')
        with patch.object(ps, '_capture_publication_fault', side_effect=fault), patch.object(ps.os, 'unlink', side_effect=unlink):
            with self.assertRaisesRegex(ps.SnapshotError, 'PUBLICATION_CLEANUP_FAILED') as raised: self.publish()
        self.assertIn('ORIGINAL_FAILURE', str(raised.exception.__cause__))
        self.assertNotEqual(ps.verify_portable_snapshot(self.snapshot, test_policy=self.policy)['verdict'], 'TEST_PORTABLE_AUTHENTICATED_VERIFIED')

class PublicationConnectionOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.db = self.root / 'run_db.sqlite3'
        self.conn = sqlite3.connect(self.db)
    def assert_closed(self):
        with self.assertRaises(sqlite3.ProgrammingError): self.conn.execute('SELECT 1')
    def test_early_return_closes_connection_with_external_reference(self):
        with patch.object(publication.sqlite3, 'connect', return_value=self.conn): self.assertEqual(publication._traces(self.root), [])
        self.assert_closed()
    def test_query_exception_closes_connection_with_external_reference(self):
        self.conn.execute('CREATE TABLE provenance_export_trace(wrong)'); self.conn.commit()
        with patch.object(publication.sqlite3, 'connect', return_value=self.conn):
            with self.assertRaises(sqlite3.OperationalError): publication._traces(self.root)
        self.assert_closed()
    def test_empty_wal_sidecars_do_not_wait_for_gc_after_owned_scope(self):
        self.conn.execute('PRAGMA journal_mode=WAL'); self.conn.execute('CREATE TABLE x(y)'); self.conn.commit(); self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertTrue(Path(str(self.db) + '-shm').exists())
        with patch.object(publication.sqlite3, 'connect', return_value=self.conn): self.assertEqual(publication._traces(self.root), [])
        self.assert_closed()
        self.assertFalse(Path(str(self.db) + '-wal').exists()); self.assertFalse(Path(str(self.db) + '-shm').exists())

if __name__ == '__main__': unittest.main()

