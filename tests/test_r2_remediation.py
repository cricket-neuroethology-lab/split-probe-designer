import copy
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from split_probe_designer import portable_snapshot as ps
try:
    from .portable_fixture import fixture, admit_test_catalog
except ImportError:
    from portable_fixture import fixture, admit_test_catalog


class JSONBoundaryTests(unittest.TestCase):
    def test_oversized_integer_refuses_with_exact_reason(self):
        with self.assertRaisesRegex(ps.SnapshotError, '^INTEGER_RANGE$'):
            ps.parse(b'{"x":'+b'9'*5000+b'}')

    def test_exact_integer_boundary_remains_valid(self):
        self.assertEqual(ps.parse(b'[9007199254740991,-9007199254740991,0]'),[9007199254740991,-9007199254740991,0])
        for value in (b'9007199254740992',b'-9007199254740992'):
            with self.subTest(value=value),self.assertRaisesRegex(ps.SnapshotError,'^INTEGER_RANGE$'):ps.parse(value)

    def test_depth_refuses_before_decoder_and_valid_strings_ignore_brackets(self):
        with patch.object(ps.json,'loads',side_effect=AssertionError('decoder reached')):
            with self.assertRaisesRegex(ps.SnapshotError,'^JSON_DEPTH_BUDGET$'):
                ps.parse(b'['*(ps.MAX_JSON_DEPTH+1)+b'0'+b']'*(ps.MAX_JSON_DEPTH+1))
        self.assertEqual(ps.parse(b'{"x":"[\\\"{]"}'),{'x':'["{]'})
        self.assertEqual(ps.parse(b'['*ps.MAX_JSON_DEPTH+b'0'+b']'*ps.MAX_JSON_DEPTH),[[0]] if ps.MAX_JSON_DEPTH==2 else json.loads(b'['*ps.MAX_JSON_DEPTH+b'0'+b']'*ps.MAX_JSON_DEPTH))

    def test_scalar_and_string_budgets(self):
        with patch.object(ps,'MAX_SCALARS',8):
            with self.assertRaisesRegex(ps.SnapshotError,'JSON_SCALAR_BUDGET'):ps.parse(b'[0,0,0,0,0,0,0,0,0,0]')
        with self.assertRaisesRegex(ps.SnapshotError,'JSON_STRING_BUDGET'):ps.parse(b'"'+b'a'*(ps.MAX_STRING+1)+b'"')

    def test_byte_budget_and_existing_strict_scalar_refusals(self):
        with patch.object(ps,'MAX_JSON',16):
            with self.assertRaisesRegex(ps.SnapshotError,'JSON_BUDGET'):ps.parse(b'"'+b'a'*17+b'"')
        for raw in (b'{"x":1,"x":2}',b'1.0',b'NaN',b'"\\ud800"',b'{]'):
            with self.subTest(raw=raw),self.assertRaises(ps.SnapshotError):ps.parse(raw)


class InventoryBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);(self.root/'objects').mkdir()

    def test_actual_shallow_wide_empty_directories_are_counted(self):
        for n in range(ps.MAX_DIRECTORIES+3):(self.root/'objects'/str(n)).mkdir()
        with patch.object(ps.os,'listdir',side_effect=AssertionError('unbounded listdir')):
            result=ps.diagnose_copy(self.root)
        self.assertEqual(result,dict(verdict='INVALID',reason='DIRECTORY_BUDGET'))

    def test_deep_tree_refuses_before_python_recursion(self):
        path=self.root/'objects'
        for _ in range(ps.MAX_DIRECTORY_DEPTH+2):path=path/'d';path.mkdir()
        self.assertEqual(ps.diagnose_copy(self.root),dict(verdict='INVALID',reason='DIRECTORY_DEPTH_BUDGET'))

    def test_legitimate_nested_copy_remains_explicit_tier_c(self):
        path=self.root/'objects/a/b';path.mkdir(parents=True);(path/'x').write_bytes(b'123')
        result=ps.diagnose_copy(self.root)
        self.assertEqual(result['verdict'],'COPY_DIAGNOSTIC_ONLY');self.assertEqual(result['observations'][0]['path'],'objects/a/b/x');self.assertEqual(result['original_authenticity'],'UNKNOWN')

    def test_entry_file_and_cumulative_byte_budgets_before_reads(self):
        for n in range(4):(self.root/'objects'/str(n)).write_bytes(b'123456789012')
        for key,limit,reason in [('MAX_ENTRIES',2,'ENTRY_BUDGET'),('MAX_FILES',1,'INVENTORY_BUDGET'),('MAX_TOTAL',16,'TOTAL_BUDGET')]:
            with self.subTest(key=key),patch.object(ps,key,limit),patch.object(ps,'_read',side_effect=AssertionError('payload read before budget')):
                self.assertEqual(ps.diagnose_copy(self.root),dict(verdict='INVALID',reason=reason))

    def test_symlink_loop_hardlink_and_fifo_refused_before_open(self):
        link=self.root/'objects/loop';link.symlink_to(self.root/'objects')
        self.assertEqual(ps.diagnose_copy(self.root)['verdict'],'INVALID');link.unlink()
        f=self.root/'objects/x';f.write_bytes(b'x');os.link(f,self.root/'objects/y')
        self.assertEqual(ps.diagnose_copy(self.root)['verdict'],'INVALID');(self.root/'objects/y').unlink();f.unlink()
        os.mkfifo(self.root/'objects/fifo')
        self.assertEqual(ps.diagnose_copy(self.root),dict(verdict='INVALID',reason='UNSAFE_MEMBER'))


class TrustFixture(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.origin=self.root/'input'
        self.m,self.policy,self.freeze,self.lock=fixture(self.origin);self.out=self.root/'published';self.out.mkdir()

    def prepare(self):return ps.prepare_test_capture(self.m,self.origin,test_policy=self.policy,held_freeze=self.freeze)
    def capture(self):
        self.policy=admit_test_catalog(self.m,self.policy)
        return ps.publish_test_capture(self.prepare(),self.out,test_policy=self.policy)

    def rewrite(self,root,doc):
        raw=ps.canonical(doc);(root/'manifest.json').write_bytes(raw)
        (root/'COMPLETE.json').write_bytes(ps.canonical(dict(format='SPD_SNAPSHOT_COMPLETE',version=ps.VERSION,snapshot_id=doc['payload']['snapshot_id'],payload_domain_sha256=doc['authentication']['payload_sha256'],manifest_bytes_sha256=ps.sha(raw),logical_file_count=len(doc['payload']['logical_files']))))


class MissingMemberTests(TrustFixture):
    def test_missing_declared_file_is_incomplete(self):
        root=self.capture();(root/'objects/probe.fasta').unlink()
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['reason'],'MISSING_DECLARED_MEMBER')
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'INCOMPLETE')

    def test_extra_and_changed_bytes_remain_invalid(self):
        root=self.capture();f=root/'objects/extra';f.write_bytes(b'x')
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['reason'],'EXACT_INVENTORY');f.unlink()
        (root/'objects/probe.fasta').write_bytes(b'>pair1\nTGCATGCA\n')
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'INVALID')

    def test_public_verifier_oversized_integer_structured(self):
        root=self.capture();(root/'manifest.json').write_bytes(b'{"x":'+b'9'*5000+b'}')
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy),dict(verdict='INVALID',reason='INTEGER_RANGE',production_authenticated=False))


class CatalogGateTests(TrustFixture):
    def gate(self,changes,reason):
        root=self.capture();self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
        entry=ps.parse(self.policy.catalog_bytes);entry.update(changes);raw=ps.canonical(entry)
        doc=copy.deepcopy(self.m);doc['authentication']['catalog_entry_sha256']=ps.sha(raw);self.rewrite(root,doc)
        result=ps.verify_portable_snapshot(root,test_policy=replace(self.policy,catalog_bytes=raw,catalog_pin=ps.sha(raw)))
        self.assertEqual(result['verdict'],'INVALID');self.assertEqual(result['reason'],reason)

    def test_active_valid_baseline_is_not_rejected(self):
        root=self.capture();self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
    def test_revoked_reaches_status_gate(self):self.gate(dict(status='REVOKED'),'CATALOG_AUTHORIZATION_REVOCATION')
    def test_revocation_epoch_reaches_epoch_gate(self):self.gate(dict(revocation_epoch='1'),'CATALOG_AUTHORIZATION_REVOCATION')
    def test_stale_sequence_reaches_sequence_gate(self):self.gate(dict(capture_sequence='0'),'CATALOG_AUTHORIZATION_REVOCATION')
    def test_wrong_catalog_entry_reaches_identity_gate(self):self.gate(dict(entry_id=str(uuid.uuid4())),'CATALOG_CAPTURE')
    def test_unauthorized_authority_reaches_authority_gate(self):self.gate(dict(authority_id='TEST_UNAUTHORIZED'),'CATALOG_AUTHORIZATION_REVOCATION')
    def test_wrong_source_reaches_original_source_gate(self):self.gate(dict(source_sha256='f'*64),'CATALOG_ORIGINAL_SOURCE')
    def test_wrong_pin_reaches_pin_gate(self):
        root=self.capture();result=ps.verify_portable_snapshot(root,test_policy=replace(self.policy,catalog_pin='f'*64));self.assertEqual(result['reason'],'EXTERNAL_CATALOG_PIN')
    def test_offline_latestness_explicitly_refused(self):
        root=self.capture();result=ps.verify_portable_snapshot(root,test_policy=replace(self.policy,require_latest=True));self.assertEqual(result['reason'],'OFFLINE_LATEST_UNPROVABLE')


class FinalizationTests(TrustFixture):
    def test_prepare_then_external_admission_then_named_finalize_publish(self):
        prepared=self.prepare();payload=ps.parse(prepared.manifest_bytes)['payload'];self.assertEqual(self.policy.catalog_bytes,b'');self.assertEqual(list(self.out.iterdir()),[])
        self.policy=admit_test_catalog(self.m,self.policy)
        final=ps.finalize_test_capture(prepared,test_policy=self.policy)
        self.assertEqual(ps.canonical(payload),ps.canonical(ps.parse(final.manifest_bytes)['payload']));self.assertIs(final.images,prepared.images)
        self.assertEqual(ps.parse(prepared.manifest_bytes)['authentication']['catalog_entry_sha256'],'0'*64)
        root=ps.publish_test_capture(final,self.out,test_policy=self.policy)
        self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
        self.assertEqual(ps.finalize_test_capture(final,test_policy=self.policy),final)
        with self.assertRaises(FileExistsError):ps.publish_test_capture(final,self.out,test_policy=self.policy)

    def test_finalize_without_independent_admission_refuses(self):
        prepared=self.prepare()
        with self.assertRaisesRegex(ps.SnapshotError,'EXTERNAL_CATALOG_PIN'):ps.finalize_test_capture(prepared,test_policy=self.policy)
        self.assertEqual(list(self.out.iterdir()),[])

    def test_tampered_payload_or_images_refused(self):
        prepared=self.prepare();self.policy=admit_test_catalog(self.m,self.policy)
        doc=ps.parse(prepared.manifest_bytes);doc['payload']['original']['run_id']='OTHER'
        with self.assertRaises(ps.SnapshotError):ps.finalize_test_capture(replace(prepared,manifest_bytes=ps.canonical(doc)),test_policy=self.policy)
        images=tuple((path,b'changed' if path.endswith('probe.fasta') else data) for path,data in prepared.images)
        with self.assertRaisesRegex(ps.SnapshotError,'CONTENT_HASH'):ps.finalize_test_capture(replace(prepared,images=images),test_policy=self.policy)

    def test_replay_and_already_bound_catalog_rebind_refused(self):
        prepared=self.prepare();self.policy=admit_test_catalog(self.m,self.policy);final=ps.finalize_test_capture(prepared,test_policy=self.policy)
        with self.assertRaisesRegex(ps.SnapshotError,'REPLAY_BINDING'):ps.finalize_test_capture(final,test_policy=replace(self.policy,expected_sequence='2'))
        e=ps.parse(self.policy.catalog_bytes);e['received_utc']='2026-01-01T00:00:03Z';raw=ps.canonical(e)
        with self.assertRaisesRegex(ps.SnapshotError,'CATALOG_REBIND_REFUSED'):ps.finalize_test_capture(final,test_policy=replace(self.policy,catalog_bytes=raw,catalog_pin=ps.sha(raw)))

    def test_publication_fsync_failure_leaves_no_completion(self):
        prepared=self.prepare();self.policy=admit_test_catalog(self.m,self.policy);final=ps.finalize_test_capture(prepared,test_policy=self.policy)
        with patch.object(ps.os,'fsync',side_effect=OSError('INJECTED_FSYNC_FAILURE')):
            with self.assertRaisesRegex(OSError,'INJECTED_FSYNC_FAILURE'):ps.publish_test_capture(final,self.out,test_policy=self.policy)
        root=self.out/self.m['payload']['snapshot_id'];self.assertFalse((root/'COMPLETE.json').exists());self.assertEqual(ps.verify_portable_snapshot(root,test_policy=self.policy)['verdict'],'INCOMPLETE')
