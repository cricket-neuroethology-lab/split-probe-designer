from __future__ import annotations
import json,sqlite3,tempfile,unittest,hashlib,os
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.export import _publication as p
from split_probe_designer import provenance as v

TEXT='>Name|candidate=C|P1\nACGT\n>Name|candidate=C|P2\nTGCA\n'
SETTINGS={'scope':'all','include_candidate_id':True,'include_target':True,'include_adapter':False}

class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.parent=Path(self.tmp.name);self.root=self.parent/'run';self.root.mkdir(mode=0o700);self.dest=self.parent/'native.fa';(self.root/'run_context.json').write_text(json.dumps({'run_id':'RUN'}))
        c=sqlite3.connect(self.root/'run_db.sqlite3');c.execute('CREATE TABLE provenance_export_trace(run_id,export_id,export_type,export_path,export_sha256,source_candidate_ids_json,transform_contract_version,adaptor_identity_json,plate_manifest_sha256,created_at_utc)');c.execute('CREATE TABLE candidate_primer3_eval(candidate_id,target_id,left_augmented_seq,right_augmented_seq,left_probe_seq,right_probe_seq,primer3_penalty)')
        c.execute('INSERT INTO candidate_primer3_eval VALUES (?,?,?,?,?,?,?)',('C','T','ACGT','TGCA','ACGT','TGCA',0))
        c.execute('CREATE TABLE display_candidate_subset(candidate_id,rank_index,tile_start_1based,tile_end_1based)')
        c.execute('INSERT INTO display_candidate_subset VALUES (?,?,?,?)',('C',1,1,4))
        c.execute('CREATE TABLE target_input(target_id,target_name)');c.execute('INSERT INTO target_input VALUES (?,?)',('T','Name'))
        c.commit();c.close()
        # This fixture isolates publication logic. Scientific authority is mocked
        # only here; separate real-run crash tests execute the full F5/F6 oracle.
        self.proof={'status':'VERIFIED','run_status':'completed','run_id':'RUN','scientific_database':'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'}
        self.mock=patch.object(v,'_verify_run_science',return_value=self.proof);self.mock.start();self.addCleanup(self.mock.stop)
    def register(self,dest,rows,settings,text):
        sha=hashlib.sha256(dest.read_bytes()).hexdigest();fields=p._publication_fields(self.root);ids=[x['candidate_id'] for x in rows];archive=self.root/('r5_native_export_'+sha+'.fa')
        if not archive.exists():archive.write_bytes(dest.read_bytes())
        c=sqlite3.connect(self.root/'run_db.sqlite3');c.execute('DELETE FROM provenance_export_trace WHERE export_id=?',(str(dest),));c.execute('INSERT INTO provenance_export_trace VALUES(?,?,?,?,?,?,?,?,?,?)',('RUN',str(dest),'FASTA',str(dest),sha,json.dumps(sorted(ids)),'F6_EXPORT_PROVENANCE_V1/R5PUB:'+fields['publication_id'],'{}','','test'));c.commit();c.close()
        v.finalize_run(self.root,run_id='RUN',status='completed')
        payload={'run_id':'RUN','export_sha256':sha,'source_candidate_ids':sorted(ids),'source_candidate_ids_in_export_order':ids,'settings':settings,**fields}
        v.record_export(dest.with_suffix(dest.suffix+'.provenance.json'),payload)
    def publish(self):return p._publish(self.root,self.dest,['C'],SETTINGS,TEXT,self.register)
    def test_happy_repeat_no_duplicate(self):
        self.publish();self.assertEqual(v.verify_run(self.root)['export_publication'],'VERIFIED_DURABLE_PUBLICATION');before=(self.root/'run_db.sqlite3').read_bytes();self.publish();p._recover(self.root,self.register);self.assertEqual(before,(self.root/'run_db.sqlite3').read_bytes())
    def test_pending_refuses_both_run_and_idt_then_recovers(self):
        with patch.object(p,'_fault',side_effect=lambda s:(_ for _ in ()).throw(RuntimeError('crash')) if s=='after_final_publication' else None):
            with self.assertRaises(RuntimeError):self.publish()
        with self.assertRaisesRegex(v.ProvenanceError,'incomplete publication'):v.verify_run(self.root)
        with self.assertRaisesRegex(v.ProvenanceError,'incomplete'):v.export_source_identity(self.dest)
        p._recover(self.root,self.register);self.assertEqual(v.export_source_identity(self.dest)['run_id'],'RUN')
    def test_equal_bytes_foreign_inode_never_adopted(self):
        with patch.object(p,'_fault',side_effect=lambda s:(_ for _ in ()).throw(RuntimeError('crash')) if s=='after_final_publication' else None):
            with self.assertRaises(RuntimeError):self.publish()
        foreign=self.parent/'foreign';foreign.write_text(TEXT);os.replace(foreign,self.dest);before=self.dest.lstat().st_ino
        with self.assertRaisesRegex(v.ProvenanceError,'collision/substitution'):p._recover(self.root,self.register)
        self.assertEqual(before,self.dest.lstat().st_ino);self.assertEqual(self.dest.read_text(),TEXT)
    def test_existing_valid_file_and_sibling_not_overwritten(self):
        self.dest.write_text('existing');sibling=self.parent/'KEEP';sibling.write_text('keep')
        with self.assertRaisesRegex(v.ProvenanceError,'pre-existing'):self.publish()
        self.assertEqual(self.dest.read_text(),'existing');self.assertEqual(sibling.read_text(),'keep')
    def test_corrupt_journal_fails_without_db_mutation(self):
        with patch.object(p,'_fault',side_effect=lambda s:(_ for _ in ()).throw(RuntimeError('crash')) if s=='before_native_write' else None):
            with self.assertRaises(RuntimeError):self.publish()
        j=next((self.root/p._FOLDER).glob('*.json'));j.write_text('{}');before=(self.root/'run_db.sqlite3').read_bytes()
        with self.assertRaisesRegex(v.ProvenanceError,'journal'):p._recover(self.root,self.register)
        self.assertEqual(before,(self.root/'run_db.sqlite3').read_bytes())
    def test_sidecar_and_marker_identity_substitution_reject(self):
        self.publish();marker=p._marker(self.dest);m=json.loads(marker.read_text());m['id']='0'*32;marker.write_text(json.dumps(m))
        with self.assertRaises(v.ProvenanceError):v.export_source_identity(self.dest)
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)
    def test_missing_journal_does_not_downgrade_to_history(self):
        self.publish();next((self.root/p._FOLDER).glob('*.json')).unlink()
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)
    def test_duplicate_lease_fails_closed(self):
        with p._lease(self.root):
            with self.assertRaisesRegex(v.ProvenanceError,'active'):self.publish()
    def test_zero_never_creates_positive_export(self):
        with self.assertRaisesRegex(v.ProvenanceError,'ZERO_NO_EXPORT'):p._publish(self.root,self.dest,[],SETTINGS,'',self.register)
        self.assertFalse(self.dest.exists());self.assertFalse((self.root/p._FOLDER).exists())
    def test_repeated_recovery_fault_preserves_committed_export(self):
        self.publish();before=self.dest.read_bytes()
        with patch.object(p,'_fault',side_effect=lambda s:(_ for _ in ()).throw(RuntimeError('retry interrupted')) if s=='during_repeated_recovery' else None):
            with self.assertRaises(RuntimeError):p._recover(self.root,self.register)
        self.assertEqual(self.dest.read_bytes(),before);self.assertEqual(v.verify_run(self.root)['export_publication'],'VERIFIED_DURABLE_PUBLICATION')

    def test_committed_state_cannot_reenter_pending(self):
        self.publish();j=next((self.root/p._FOLDER).glob('*.json'));saved=json.loads(j.read_text());saved['state']='STAGED';j.write_text(json.dumps(saved));before=self.dest.read_bytes()
        with self.assertRaises(v.ProvenanceError):p._recover(self.root,self.register)
        self.assertEqual(before,self.dest.read_bytes())
    def test_immutable_commit_receipt_closing_window_recovers_without_db_write(self):
        with patch.object(p,'_fault',side_effect=lambda x:(_ for _ in ()).throw(RuntimeError('crash')) if x=='after_commit_receipt_before_journal' else None):
            with self.assertRaises(RuntimeError):self.publish()
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)
        before=(self.root/'run_db.sqlite3').read_bytes();native=self.dest.read_bytes();p._recover(self.root,self.register)
        self.assertEqual(before,(self.root/'run_db.sqlite3').read_bytes());self.assertEqual(native,self.dest.read_bytes());self.assertEqual(v.verify_run(self.root)['export_publication'],'VERIFIED_DURABLE_PUBLICATION')
    def test_missing_commit_receipt_never_downgrades_to_legacy(self):
        self.publish();j=next((self.root/p._FOLDER).glob('*.json'));saved=json.loads(j.read_text());p._commit_receipt(self.root,saved).unlink()
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)
        with self.assertRaises(v.ProvenanceError):p._recover(self.root,self.register)
