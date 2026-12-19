import copy
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from split_probe_designer import portable_snapshot as ps
try:
    from .portable_fixture import fixture, admit_test_catalog
except ImportError:
    from portable_fixture import fixture, admit_test_catalog


class PortableSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.origin=self.base/'fixture'
        self.m,self.policy,self.freeze,self.lock=fixture(self.origin)
        self.out=self.base/'captures';self.out.mkdir()

    def prepare(self):
        return ps.prepare_test_capture(self.m,self.origin,test_policy=self.policy,held_freeze=self.freeze)

    def capture(self):
        self.policy=admit_test_catalog(self.m,self.policy)
        return ps.publish_test_capture(self.prepare(),self.out,test_policy=self.policy)

    def verify(self,root):return ps.verify_portable_snapshot(root,test_policy=self.policy)

    def rewrite(self,root,m,*,admit=False):
        m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,m['payload'])
        if admit:self.policy=admit_test_catalog(m,self.policy)
        raw=ps.canonical(m);(root/'manifest.json').write_bytes(raw)
        (root/'COMPLETE.json').write_bytes(ps.canonical(dict(format='SPD_SNAPSHOT_COMPLETE',version=ps.VERSION,snapshot_id=m['payload']['snapshot_id'],payload_domain_sha256=m['authentication']['payload_sha256'],manifest_bytes_sha256=ps.sha(raw),logical_file_count=len(m['payload']['logical_files']))))

    def test_frozen_capture_independent_catalog_and_readonly_verify(self):
        root=self.capture();before={str(p.relative_to(root)):(p.read_bytes(),p.stat().st_mtime_ns,p.stat().st_ctime_ns) for p in root.rglob('*') if p.is_file()}
        result=self.verify(root)
        self.assertEqual(result['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED');self.assertFalse(result['production_authenticated']);self.assertFalse(result['original_path_io'])
        self.assertEqual(before,{str(p.relative_to(root)):(p.read_bytes(),p.stat().st_mtime_ns,p.stat().st_ctime_ns) for p in root.rglob('*') if p.is_file()})

    def test_production_configuration_absent_refuses_before_io(self):
        self.assertEqual(ps.verify_portable_snapshot(Path('/NEVER_OPEN'))['verdict'],'BLOCKED_OWNER_CONFIGURATION')
        with self.assertRaises(ps.SnapshotError):ps.prepare_test_capture(self.m,Path('/NEVER_OPEN'))

    def test_prepare_does_not_admit_or_publish(self):
        self.prepare();self.assertEqual(list(self.out.iterdir()),[]);self.assertEqual(self.policy.catalog_bytes,b'')
        with self.assertRaises(ps.SnapshotError):ps.publish_test_capture(self.prepare(),self.out,test_policy=self.policy)
        self.assertEqual(list(self.out.iterdir()),[])

    def test_O01_uncheckpointed_wal_refused(self):
        self.m['payload']['database']['source_wal_state']='COMMITTED_WAL_PRESENT'
        self.m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,self.m['payload'])
        with self.assertRaises(ps.SnapshotError):self.prepare()

    def test_O02_missing_required_wal_not_silently_ignored(self):
        self.m['payload']['database']['source_wal_state']='UNKNOWN'
        self.m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,self.m['payload'])
        with self.assertRaises(ps.SnapshotError):self.prepare()

    def test_O03_modified_unlisted_wal_refused(self):
        (self.origin/'objects/run.sqlite3-wal').write_bytes(b'corrupt WAL')
        with self.assertRaises(ps.SnapshotError):self.prepare()

    def test_O04_active_writer_refused_even_with_db_only_snapshot(self):
        self.m['payload']['capture']['writer_state']='ACTIVE_DB_ONLY'
        self.m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,self.m['payload'])
        with self.assertRaises(ps.SnapshotError):self.prepare()

    def test_O05_no_freeze_context_refused(self):
        with self.assertRaises(ps.SnapshotError):ps.prepare_test_capture(self.m,self.origin,test_policy=self.policy)

    def test_O06_busy_unknown_epoch_refused(self):
        self.m['payload']['capture']['bundle_coherence']='DATABASE_ONLY'
        self.m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,self.m['payload'])
        with self.assertRaises(ps.SnapshotError):self.prepare()

    def test_O07_interrupted_marker_absent(self):
        root=self.capture();(root/'COMPLETE.json').unlink()
        self.assertEqual(self.verify(root)['verdict'],'INCOMPLETE')

    def test_O08_forged_manifest_all_self_hashes_no_external_anchor(self):
        root=self.capture();m=copy.deepcopy(self.m);m['payload']['original']['attempt_id']='FORGED';self.rewrite(root,m)
        self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O09_cross_run_receipt_with_rehashed_inventory(self):
        root=self.capture();m=copy.deepcopy(self.m);r=next(x for x in m['payload']['logical_files'] if x['role']=='RECEIPT');raw=ps.parse((root/r['logical_path']).read_bytes());raw['run_id']='OTHER_RUN';data=ps.canonical(raw);(root/r['logical_path']).write_bytes(data);r.update(size_bytes=len(data),sha256=ps.sha(data),original_sha256=ps.sha(data));self.rewrite(root,m,admit=True)
        self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O10_symlink_and_hardlink_refused(self):
        root=self.capture();p=root/'objects/probe.fasta';data=p.read_bytes();p.unlink();p.symlink_to(self.origin/'objects/probe.fasta');self.assertEqual(self.verify(root)['verdict'],'INVALID');p.unlink();p.write_bytes(data);os.link(p,self.base/'hardlink');self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O11_original_path_metadata_only_never_opened(self):
        root=self.capture()
        real_open=os.open
        def guarded(name,*a,**k):
            self.assertNotIn('TEST_HISTORY',str(name));self.assertNotIn('TEST_ORIGINAL',str(name));return real_open(name,*a,**k)
        with patch.object(os,'open',guarded):self.assertEqual(self.verify(root)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')

    def test_O12_consistent_unknown_source_refused(self):
        root=self.capture();self.policy=replace(self.policy,expected_source='f'*64)
        self.assertEqual(self.verify(root)['verdict'],'UNKNOWN_SOURCE')

    def test_O13_tampered_registry_pin_pair_refused(self):
        root=self.capture();m=copy.deepcopy(self.m);m['payload']['source']['qualified_pin_sha256']='f'*64;self.rewrite(root,m,admit=True)
        self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O14_replay_wrong_sequence_nonce_and_run(self):
        root=self.capture()
        for key,value in [('expected_sequence','2'),('expected_nonce','f'*64),('expected_run','OTHER')]:
            with self.subTest(key=key):self.assertEqual(ps.verify_portable_snapshot(root,test_policy=replace(self.policy,**{key:value}))['verdict'],'INVALID')

    def test_O15_mixed_epoch_domain_refused(self):
        root=self.capture();m=copy.deepcopy(self.m);r=next(x for x in m['payload']['logical_files'] if x['role']=='RUN_CONTEXT');raw=ps.parse((root/r['logical_path']).read_bytes());raw['epoch']='TEST_EPOCH_2';data=ps.canonical(raw);(root/r['logical_path']).write_bytes(data);r.update(size_bytes=len(data),sha256=ps.sha(data),original_sha256=ps.sha(data));m['payload']['original']['run_context_sha256']=ps.sha(data);self.rewrite(root,m,admit=True)
        self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O16_legacy_explicit_tier_c_no_upgrade(self):
        self.assertEqual(ps.diagnose_copy(self.origin)['verdict'],'COPY_DIAGNOSTIC_ONLY')
        self.assertEqual(self.verify(self.origin)['verdict'],'INCOMPLETE')

    def test_O17_unsupported_version_profile(self):
        root=self.capture();m=copy.deepcopy(self.m);m['version']='99';(root/'manifest.json').write_bytes(ps.canonical(m));self.assertEqual(self.verify(root)['verdict'],'UNSUPPORTED_VERSION')

    def test_O18_self_supplied_stale_revoked_catalog(self):
        root=self.capture()
        for changes in [dict(status='REVOKED'),dict(revocation_epoch='1'),dict(capture_sequence='0')]:
            e=ps.parse(self.policy.catalog_bytes);e.update(changes);b=ps.canonical(e);policy=replace(self.policy,catalog_bytes=b,catalog_pin=ps.sha(b));self.assertEqual(ps.verify_portable_snapshot(root,test_policy=policy)['verdict'],'INVALID')
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=replace(self.policy,require_latest=True))['verdict'],'INVALID')

    def test_O19_missing_extra_duplicate_role_and_traversal(self):
        root=self.capture();(root/'objects/extra').write_bytes(b'X');self.assertEqual(self.verify(root)['verdict'],'INVALID');(root/'objects/extra').unlink()
        for mutate in [lambda m:m['payload']['logical_files'][0].update(role='RECEIPT'),lambda m:m['payload']['logical_files'][0].update(logical_path='objects/../escape')]:
            m=copy.deepcopy(self.m);mutate(m);self.rewrite(root,m);self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O20_immutable_verified_bytes_survive_same_inode_tamper(self):
        root=self.capture();original=self.policy.domain_validator
        def racing(payload,images):
            (root/'objects/probe.fasta').write_bytes(b'REPLACED AFTER BYTES CAPTURED');original(payload,images)
        result=ps.verify_portable_snapshot(root,test_policy=replace(self.policy,domain_validator=racing))
        self.assertEqual(result['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
        self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_O21_history_substitution_no_original_db_io(self):
        root=self.capture();m=copy.deepcopy(self.m);m['payload']['original']['history_binding']['history_record_output_dir']='/OTHER';self.rewrite(root,m,admit=True);self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_short_write_interruption_retains_incomplete_no_retry(self):
        self.policy=admit_test_catalog(self.m,self.policy);prepared=self.prepare();real=os.write;calls=0
        def fail(fd,data):
            nonlocal calls
            calls+=1
            if calls==3:raise OSError('INJECTED_STORAGE_FAILURE')
            return real(fd,data)
        with patch.object(os,'write',fail):
            with self.assertRaises(OSError):ps.publish_test_capture(prepared,self.out,test_policy=self.policy)
        root=self.out/self.m['payload']['snapshot_id'];self.assertFalse((root/'COMPLETE.json').exists());self.assertEqual(self.verify(root)['verdict'],'INCOMPLETE')
        with self.assertRaises(FileExistsError):ps.publish_test_capture(prepared,self.out,test_policy=self.policy)

    def test_external_freeze_blocks_cooperative_concurrent_writer(self):
        attempted=threading.Event();committed=threading.Event();thread=None
        original=self.policy.domain_validator
        def callback(p,images):
            nonlocal thread
            def writer():
                attempted.set()
                with self.lock:committed.set()
            thread=threading.Thread(target=writer);thread.start();self.assertTrue(attempted.wait(1));self.assertFalse(committed.wait(.02));original(p,images)
        self.policy=replace(self.policy,domain_validator=callback)
        self.prepare();thread.join(2);self.assertTrue(committed.is_set())

    def test_noncooperative_capture_mutation_detected(self):
        original=self.policy.domain_validator
        def callback(p,images):
            original(p,images);(self.origin/'objects/probe.fasta').write_bytes(b'CHANGED')
        self.policy=replace(self.policy,domain_validator=callback)
        with self.assertRaisesRegex(ps.SnapshotError,'CAPTURE_CHANGED'):self.prepare()

    def test_empty_sqlite_integrity_ok_does_not_establish_domain(self):
        root=self.capture();m=copy.deepcopy(self.m);r=next(x for x in m['payload']['logical_files'] if x['role']=='ORIGINAL_RUN_DB');(root/r['logical_path']).write_bytes(b'');r.update(size_bytes=0,sha256=ps.sha(b''),original_sha256=ps.sha(b''));self.rewrite(root,m,admit=True);self.assertEqual(self.verify(root)['verdict'],'INVALID')

    def test_bounded_json_duplicate_float_unicode_utf16_and_calendar(self):
        for raw in [b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1.0}',b'{"x":"\\ud800"}']:
            with self.subTest(raw=raw),self.assertRaises(ps.SnapshotError):ps.parse(raw)
        self.assertEqual(ps.canonical({'\ue000':1,'\U00010000':2}),'{"\U00010000":2,"\ue000":1}'.encode())
        self.m['payload']['capture']['started_utc']='2026-02-30T00:00:00Z';self.m['authentication']['payload_sha256']=ps.domain_hash(ps.DOMAIN,self.m['payload'])
        with self.assertRaises(ps.SnapshotError):self.prepare()

