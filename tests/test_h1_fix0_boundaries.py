from __future__ import annotations
import json,sqlite3,tempfile,types,unittest,threading,concurrent.futures
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.ui.tabs import run_setup_tab as setup,results_tab as results
from split_probe_designer.jobs import structure_selection as selection,annotation_integrity as annotation
from tests.test_r5_fix2_annotation_integrity import AnnotationTests

class CollisionTests(unittest.TestCase):
    def fake(self, root):
        runtime=types.SimpleNamespace(asset_db_path=root/'asset.sqlite',history_db_path=root/'history.sqlite')
        t=types.SimpleNamespace(_batch_active=False,_targets=[],_runtime_context=lambda:runtime,
            _can_run_design=lambda:True,_selector_requirement_state=lambda:{},_collect_preflight_errors=lambda:[],
            _make_design_run_id=lambda:'COLLISION',_run_output_root=lambda:root,
            _resource_snapshot_display_name=lambda *a:'fixture',_resource_snapshot_notes=lambda *a:'fixture',
            _design_run_defaults_snapshot=lambda:{},_selected_adaptor_pair_id=lambda:'',
            _selected_adaptor_pair_details=lambda:{},_selected_adaptor_records=lambda:[],
            _selected_adaptor_ids=lambda:{},_selected_sequence_asset_records=lambda:[],_collect_preview_text=lambda:'preview')
        for name in ('_update_stop_run_button_state','_set_runtime_status_for_records','_refresh_target_table',
                     '_reload_adaptor_pair_selector','_set_summary_text','refresh_validation_summary','_poll_run_status'):
            setattr(t,name,lambda *a,**kw:None)
        t._write_design_run_files=types.MethodType(setup.RunSetupTab._write_design_run_files,t)
        return t
    def test_collisions_never_delete_existing_paths(self):
        for kind in ('empty','nonempty','symlink','dangling','file'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                root=Path(d);out=root/'COLLISION';sibling=root/'sibling';sibling.mkdir();(sibling/'KEEP').write_text('keep')
                if kind in ('empty','nonempty'):out.mkdir()
                if kind=='nonempty':(out/'KEEP').write_text('keep')
                elif kind=='symlink':out.symlink_to(sibling,target_is_directory=True)
                elif kind=='dangling':out.symlink_to(root/'absent',target_is_directory=True)
                elif kind=='file':out.write_text('keep')
                before=out.lstat();t=self.fake(root)
                with patch.object(setup,'list_target_annotations',return_value=[]),patch.object(setup.QMessageBox,'critical'),patch.object(setup,'create_design_run_skeleton') as history:
                    setup.RunSetupTab._run_design(t)
                after=out.lstat();self.assertEqual((before.st_ino,before.st_mode),(after.st_ino,after.st_mode));self.assertEqual((sibling/'KEEP').read_text(),'keep');history.assert_not_called()
                if kind=='nonempty':self.assertEqual((out/'KEEP').read_text(),'keep')
    def test_concurrent_allocation_one_winner_no_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'COLLISION';barrier=threading.Barrier(2)
            def run():
                t=self.fake(root);barrier.wait()
                try:t._write_design_run_files(out,run_id='COLLISION',selector_state={},targets=[]);return 'created'
                except FileExistsError:return 'collision'
            with patch.object(setup,'list_target_annotations',return_value=[]),concurrent.futures.ThreadPoolExecutor(2) as pool:
                answers=list(pool.map(lambda _:run(),range(2)))
            self.assertEqual(sorted(answers),['collision','created']);self.assertTrue((out/'targets.fasta').exists())
    def test_failed_new_preparation_preserves_evidence_and_sibling(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'KEEP').write_text('keep');t=self.fake(root)
            with patch.object(setup,'list_target_annotations',return_value=[]),patch.object(setup,'create_design_run_skeleton',side_effect=RuntimeError('injected history failure')),patch.object(setup.QMessageBox,'critical'):
                setup.RunSetupTab._run_design(t)
            self.assertTrue((root/'COLLISION/run_context.json').exists());self.assertEqual((root/'KEEP').read_text(),'keep')

class ArchiveEscapeTests(unittest.TestCase):
    def verify(self,cid,tamper=False,include_adapter=True):
        helper=AnnotationTests();conn=helper.database();row=helper.row();row['candidate_id']=cid
        conn.execute('UPDATE candidate_primer3_eval SET candidate_id=?',(cid,));conn.execute('UPDATE display_candidate_subset SET candidate_id=?',(cid,));settings=helper.settings();settings['include_adapter']=include_adapter
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run_context.json').write_text('{}')
            data=''.join(annotation.expected_header(row,settings,{},arm,annotation.HEADER_CONTRACT)+'\n'+row[key]+'\n' for arm,key in [('P1','left_augmented_seq'),('P2','right_augmented_seq')]).encode()
            if tamper:data=data.replace(b'candidate='+annotation.escape(cid).encode(),b'candidate=FORGED',1)
            dest=root/'native.fa';dest.write_bytes(data)
            import hashlib
            sha=hashlib.sha256(data).hexdigest();payload=dict(run_id='r',export_sha256=sha,source_candidate_ids_in_export_order=[cid],settings=settings,header_contract=annotation.HEADER_CONTRACT)
            selection.archive_native_export(root,conn,dest,payload)
            conn.execute('CREATE TABLE provenance_export_trace(run_id,export_id,export_type,export_sha256,source_candidate_ids_json)')
            conn.execute('INSERT INTO provenance_export_trace VALUES(?,?,?,?,?)',('r',str(dest),'FASTA',sha,json.dumps([cid])))
            selection.verify_native_exports(root,conn,'r',{cid})
        conn.close()
    def test_reserved_ids_full_archive_integrity(self):
        for cid in ('C','a%b','a|b','a=b','a b','日本語','a\rb','a\nb','rank=2','a%7Cb'):
            with self.subTest(cid=cid):self.verify(cid)
    def test_tampered_candidate_fails_for_authority_reason(self):
        with self.assertRaisesRegex(selection.StructureSelectionError,'native header'):self.verify('a|b',True)
    def test_adapter_header_option_off_preserves_full_oligo_archive(self):
        self.verify('C',include_adapter=False)

class ZeroPolicyTests(unittest.TestCase):
    def fixture(self,root):
        conn=sqlite3.connect(root/'run_db.sqlite3');conn.execute('CREATE TABLE display_candidate_subset(candidate_id)');conn.commit();conn.close()
        t=types.SimpleNamespace(_history_db_path=str(root/'history.sqlite'),_run_id='r')
        proof=dict(status='VERIFIED',run_id='r',run_status='completed',retained_search_evidence='VERIFIED',scientific_database='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1',annotation_integrity_scope='FIX2_CAPTURED_TARGET_MAPPING_AND_RECOMPUTED_ANNOTATIONS')
        return t,proof
    def test_verified_zero_is_explicitly_not_export_success(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);t,proof=self.fixture(root)
            with patch.object(results,'get_run_output_dir',return_value=str(root)),patch.object(results,'verify_run',return_value=proof):v=results.ResultsTab._verified_zero_no_export(t)
            self.assertEqual(v['status'],'VERIFIED_ZERO_NO_EXPORT');self.assertFalse(v['export_success'])
    def test_aborted_failed_missing_legacy_tampered_never_zero(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);t,proof=self.fixture(root)
            for key,bad in [('status','LEGACY_NOT_RECORDED'),('run_status','aborted'),('run_status','failed'),('run_id','other'),('retained_search_evidence','LEGACY_ORIGIN_UNKNOWN'),('scientific_database','NOT_APPLICABLE_FAILED_RUN'),('annotation_integrity_scope','HISTORICAL_TARGET_NAMES_DB_ONLY_NOT_INDEPENDENTLY_CAPTURED')]:
                with self.subTest(key=key,bad=bad),patch.object(results,'get_run_output_dir',return_value=str(root)),patch.object(results,'verify_run',return_value={**proof,key:bad}):self.assertIsNone(results.ResultsTab._verified_zero_no_export(t))
            with patch.object(results,'get_run_output_dir',return_value=str(root)),patch.object(results,'verify_run',side_effect=ValueError('tampered')):self.assertIsNone(results.ResultsTab._verified_zero_no_export(t))
    def test_nonzero_selected_is_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);t,proof=self.fixture(root);c=sqlite3.connect(root/'run_db.sqlite3');c.execute("INSERT INTO display_candidate_subset VALUES('C')");c.commit();c.close()
            with patch.object(results,'get_run_output_dir',return_value=str(root)),patch.object(results,'verify_run',return_value=proof):self.assertIsNone(results.ResultsTab._verified_zero_no_export(t))
