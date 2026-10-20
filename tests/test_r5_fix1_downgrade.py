from pathlib import Path
import json,sqlite3,tempfile,unittest,hashlib
from split_probe_designer.provenance import finalize_run,verify_run,ProvenanceError

class DowngradeTests(unittest.TestCase):
 def test_reserved_R5_marker_cannot_be_verified_as_legacy_unknown(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'run_db.sqlite3') as c:c.execute('CREATE TABLE r5_input_identity(run_id TEXT)')
   with self.assertRaises(ProvenanceError):finalize_run(root,run_id='R',status='completed')
 def test_legacy_minimal_selection_schema_keeps_original_assurance(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'run_db.sqlite3') as c:c.execute('CREATE TABLE display_candidate_subset(candidate_id TEXT)')
   finalize_run(root,run_id='R',status='completed');proof=verify_run(root)
   self.assertEqual(proof['status'],'VERIFIED')
   self.assertEqual(proof['scientific_database'],'LEGACY_PARENT_UNKNOWN')
 def test_selected_R5_reason_cannot_downgrade_after_markers_deleted(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'run_db.sqlite3') as c:
    c.execute('CREATE TABLE display_candidate_subset(candidate_id TEXT,selection_reason TEXT)')
    c.execute("INSERT INTO display_candidate_subset VALUES ('C','structure_aware_uncapped_v1')")
   with self.assertRaises(ProvenanceError):finalize_run(root,run_id='R',status='completed')

class PreDatabaseReplayTests(unittest.TestCase):
 def context(self,root,mode='structure_aware_uncapped_v1'):
  (root/'run_context.json').write_text(json.dumps({'design_defaults_snapshot':{'scientific_selection_mode':mode}}))
 def ledger(self,root):
  return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
 def test_pristine_pending_input_starts(self):
  from split_probe_designer.jobs.structure_selection import existing_run_guard
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);self.context(root);(root/'worker_status.json').write_text('{"status":"pending"}')
   self.assertIsNone(existing_run_guard(root,'R'))
 def test_aborted_failed_preDB_identity_is_immutable(self):
  from split_probe_designer.jobs.structure_selection import existing_run_guard
  for kind in ('aborted','failed','running','identity','pending_finalization'):
   with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
    root=Path(d);self.context(root)
    if kind=='identity':(root/'run_identity.json').write_text('{"run_id":"R"}')
    elif kind=='pending_finalization':(root/'.provenance').mkdir();(root/'.provenance/finalization_pending.json').write_text('{}')
    else:(root/'worker_status.json').write_text(json.dumps({'status':kind}))
    before=self.ledger(root);self.assertEqual(existing_run_guard(root,'R'),1);self.assertEqual(self.ledger(root),before)
 def test_malformed_existing_attempt_preserved(self):
  from split_probe_designer.jobs.structure_selection import existing_run_guard
  for text in ('[]','{broken'):
   with self.subTest(text=text),tempfile.TemporaryDirectory() as d:
    root=Path(d);(root/'run_context.json').write_text(text);(root/'run_identity.json').write_text('{}');before=self.ledger(root)
    self.assertEqual(existing_run_guard(root,'R'),1);self.assertEqual(self.ledger(root),before)
 def test_legacy_preDB_contract_unchanged(self):
  from split_probe_designer.jobs.structure_selection import existing_run_guard
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);self.context(root,'legacy_rc2');(root/'worker_status.json').write_text('{"status":"failed"}')
   self.assertIsNone(existing_run_guard(root,'R'))

 def test_existing_database_missing_manifest_preserved(self):
  from split_probe_designer.jobs.structure_selection import existing_run_guard
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);self.context(root)
   with sqlite3.connect(root/'run_db.sqlite3') as c:c.execute('CREATE TABLE ordinary_data(x INTEGER)')
   before=self.ledger(root)
   self.assertEqual(existing_run_guard(root,'R'),1);self.assertEqual(self.ledger(root),before)
