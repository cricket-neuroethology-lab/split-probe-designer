import os,sqlite3,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from split_probe_designer import portable_snapshot as ps
try:
 from .portable_fixture import fixture,admit_test_catalog
except ImportError:
 from portable_fixture import fixture,admit_test_catalog
class CommitRecoveryTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name);self.m,self.policy,self.freeze,_=fixture(self.base/'input');p=ps.prepare_test_capture(self.m,self.base/'input',test_policy=self.policy,held_freeze=self.freeze);self.policy=admit_test_catalog(self.m,self.policy);self.p=ps.finalize_test_capture(p,test_policy=self.policy);self.out=self.base/'out';self.out.mkdir();self.root=self.out/self.m['payload']['snapshot_id']
 def publish(self):return ps.publish_test_capture(self.p,self.out,test_policy=self.policy)
 def recover(self,policy=None):return ps.recover_test_capture(self.p,self.out,test_policy=policy or self.policy)
 def valid(self):self.assertEqual(ps.verify_portable_snapshot(self.root,test_policy=self.policy)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED')
 def state(self):return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file() and not p.is_symlink()}
 def prepared_pending(self):
  def fault(stage):
   if stage=='after_marker_file_sync':raise OSError('PREPARED_NOT_LINKED')
  with patch.object(ps,'_capture_publication_fault',side_effect=fault):
   with self.assertRaises(OSError):self.publish()
  self.assertFalse((self.root/'COMPLETE.json').exists())
 def test_postcommit_error_has_explicit_committed_outcome_no_rollback(self):
  real=os.unlink;attempts=[]
  def unlink(name,*a,**kw):
   if name=='COMPLETE.json':attempts.append(name);raise PermissionError('ROLLBACK_DENIED')
   return real(name,*a,**kw)
  def fault(stage):
   if stage=='after_marker_temp_unlink':raise OSError('POSTCOMMIT')
  with patch.object(ps,'_capture_publication_fault',side_effect=fault),patch.object(ps.os,'unlink',side_effect=unlink):
   with self.assertRaises(ps.CapturePublicationOutcome) as caught:self.publish()
  self.assertTrue(caught.exception.committed);self.assertEqual(caught.exception.status,'COMMITTED_DURABILITY_UNCONFIRMED');self.assertEqual(caught.exception.snapshot_root,self.root);self.assertEqual(str(caught.exception.__cause__),'POSTCOMMIT');self.assertEqual(attempts,[]);self.valid();before=self.state();self.assertEqual(self.recover(),self.root);self.assertEqual(self.recover(),self.root);self.assertEqual(before,self.state())
 def test_unlink_commits_then_raises_does_not_roll_back_commit(self):
  real=os.unlink;rollbacks=[]
  def unlink(name,*a,**kw):
   if name=='COMPLETE.json':rollbacks.append(name)
   result=real(name,*a,**kw)
   if name=='.complete.pending':raise OSError('UNLINK_SUCCEEDED_THEN_EXCEPTION')
   return result
  with patch.object(ps.os,'unlink',side_effect=unlink):
   with self.assertRaises(ps.CapturePublicationOutcome) as c:self.publish()
  self.assertTrue(c.exception.committed);self.assertEqual(rollbacks,[]);self.valid();self.recover();self.valid()
 def test_postsync_error_distinguishes_os_acknowledged_durability(self):
  def fault(stage):
   if stage=='after_final_directory_sync':raise OSError('AFTER_DURABLE')
  with patch.object(ps,'_capture_publication_fault',side_effect=fault):
   with self.assertRaises(ps.CapturePublicationOutcome) as c:self.publish()
  self.assertEqual(c.exception.status,'COMMITTED_DURABLE');self.assertEqual(c.exception.durability,'OS_SYNC_CONFIRMED');self.valid()
 def test_recover_prepared_pending_without_rewriting_payload(self):
  self.prepared_pending();before={k:v for k,v in self.state().items() if k!='.complete.pending'};self.recover();self.valid();self.assertEqual(before,{k:v for k,v in self.state().items() if k!='COMPLETE.json'})
 def test_precommit_cleanup_denial_two_links_recovers(self):
  real=os.unlink
  def fault(stage):
   if stage=='after_marker_link':raise OSError('BEFORE_COMMIT')
  def unlink(name,*a,**kw):
   if name=='COMPLETE.json':raise PermissionError('DENIED')
   return real(name,*a,**kw)
  with patch.object(ps,'_capture_publication_fault',side_effect=fault),patch.object(ps.os,'unlink',side_effect=unlink):
   with self.assertRaisesRegex(ps.SnapshotError,'PUBLICATION_CLEANUP_FAILED'):self.publish()
  self.assertEqual((self.root/'COMPLETE.json').stat().st_nlink,2);self.assertNotEqual(ps.verify_portable_snapshot(self.root,test_policy=self.policy)['verdict'],'TEST_PORTABLE_AUTHENTICATED_VERIFIED');self.recover();self.valid();self.assertEqual((self.root/'COMPLETE.json').stat().st_nlink,1)
 def test_recovery_missing_root_does_not_create(self):
  with self.assertRaises(FileNotFoundError):self.recover()
  self.assertFalse(self.root.exists())
 def test_recovery_without_marker_refuses_before_mutation(self):
  def fault(stage):
   if stage=='after_payload':raise OSError('BEFORE_MARKER')
  with patch.object(ps,'_capture_publication_fault',side_effect=fault):
   with self.assertRaises(OSError):self.publish()
  before=self.state()
  with self.assertRaisesRegex(ps.SnapshotError,'RECOVERY_NO_COMPLETE_MARKER'):self.recover()
  self.assertEqual(before,self.state())
 def test_recovery_partial_marker_refuses_without_mutation(self):
  self.prepared_pending();(self.root/'.complete.pending').write_bytes(b'partial');before=self.state()
  with self.assertRaisesRegex(ps.SnapshotError,'RECOVERY_MARKER_SHAPE'):self.recover()
  self.assertEqual(before,self.state())
 def test_recovery_changed_payload_refuses_without_mutation(self):
  self.prepared_pending();(self.root/'objects/probe.fasta').write_bytes(b'corrupt');before=self.state()
  with self.assertRaises(ps.SnapshotError):self.recover()
  self.assertEqual(before,self.state());self.assertFalse((self.root/'COMPLETE.json').exists())
 def test_recovery_extra_member_refuses(self):
  self.prepared_pending();(self.root/'extra').write_text('extra');before=self.state()
  with self.assertRaisesRegex(ps.SnapshotError,'RECOVERY_EXACT_INVENTORY'):self.recover()
  self.assertEqual(before,self.state())
 def test_recovery_foreign_final_preserved(self):
  self.prepared_pending();(self.root/'COMPLETE.json').write_bytes((self.root/'.complete.pending').read_bytes());before=self.state()
  with self.assertRaises(ps.SnapshotError):self.recover()
  self.assertEqual(before,self.state())
 def test_recovery_symlink_marker_refuses_without_following(self):
  self.prepared_pending();target=self.base/'foreign';target.write_text('keep');(self.root/'.complete.pending').unlink();(self.root/'.complete.pending').symlink_to(target)
  with self.assertRaises(OSError):self.recover()
  self.assertEqual(target.read_text(),'keep');self.assertTrue((self.root/'.complete.pending').is_symlink())
 def test_recovery_wrong_catalog_policy_refuses_before_writes(self):
  self.prepared_pending();before=self.state()
  with self.assertRaises(ps.SnapshotError):self.recover(replace(self.policy,catalog_pin='f'*64))
  self.assertEqual(before,self.state())
 def test_recovery_after_commit_fsync_failure_reports_committed(self):
  self.publish();before=self.state()
  # All recovery bytes are validated; any fsync on already committed evidence
  # must report committed outcome rather than an ambiguous ordinary failure.
  real=ps.os.fsync
  def sync(fd):raise OSError('FSYNC_DENIED')
  with patch.object(ps.os,'fsync',side_effect=sync):
   with self.assertRaises(ps.CapturePublicationOutcome) as c:self.recover()
  self.assertTrue(c.exception.committed);self.assertEqual(before,self.state());self.valid()
 def test_concurrent_idempotent_recovery(self):
  self.prepared_pending()
  with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(lambda _:self.recover(),range(3)))
  self.assertEqual(results,[self.root]*3);self.valid()
if __name__=='__main__':unittest.main()

