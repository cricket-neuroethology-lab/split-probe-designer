"""Registered adaptor propagation/compatibility tests; not biological qualification.

Synthetic registered DNA pairs exercise existing registry/GUI/preparation and
validated structure-record contracts. No genuine tool result or receipt is made.
"""
import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication,QWidget
from split_probe_designer.db import asset_db as db
from split_probe_designer.jobs import scientific_identity as si, structure_selection as ss,design_run_stub as worker
from split_probe_designer.application.preparation import PreparationRequest,prepare_run
from split_probe_designer.application.native_export import NativeExportService
from split_probe_designer.io.fasta_io import make_target_record
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel
from tests import test_r5_structure_selection as r5

class RegisteredAdaptorTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QApplication.instance()or QApplication([])
 def setUp(self):
  working=patch('split_probe_designer.ui.tabs.run_setup_tab.load_design_parameters_working_json',return_value={});working.start();self.addCleanup(working.stop)
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.asset=self.root/'assets.sqlite3';db.initialize_asset_db(self.asset)
  self.specs=[('ISHpalette_A161',si.FRAGMENTS),('SYNTHETIC_REGISTRY_UNIT_ONLY',('ACGTCGTAgt','tcGACTACGT'))]
  # Exact sequences supplied by the owner; registry/contract tests are not native folding qualification.
  self.specs += [('ISHpalette_'+name,frags)for name,frags in [('S23',('GGGTGGTCGaa','aaTCGAAGTCGTAT')),('S45',('CCTCCACGTaa','aaTCCATCTAAGCT')),('S41',('GCTCGACGTaa','aaTCCTTTGCAACA')),('S73',('CGGTCAGGTaa','aaGGCTAGTATGGA')),('S72',('CGGTGGAGTaa','aaGGCAAGTAGGAT'))]]
  for name,frags in self.specs:
   ids=[]
   for side,raw in zip(('5p','3p'),frags):ids.append(db.register_sequence_asset(self.asset,asset_id=name+'_'+side,asset_name=name+'_'+side,asset_kind='adaptor_'+side,raw_sequence=raw))
   db.register_adaptor_pair(self.asset,pair_id=name,pair_name=name,adaptor_5p_asset_id=ids[0],adaptor_3p_asset_id=ids[1])
 def context(self,name):
  pair=db.get_adaptor_pair_details(self.asset,name);ids=[pair['adaptor_5p_asset_id'],pair['adaptor_3p_asset_id']];assets=[db.get_sequence_asset_details(self.asset,x)for x in ids]
  return dict(run_id='r',asset_db_path=str(self.asset),design_defaults_snapshot=dict(primer3=dict(si.APPROVED)),selected_adaptor_pair_id=name,selected_adaptor_pair=pair,adaptor_5p_id=ids[0],adaptor_3p_id=ids[1],selected_sequence_assets=assets,adaptor_records=[dict(asset_id=x,probe_side=side,sequence=a['raw_sequence'])for x,side,a in zip(ids,('5p','3p'),assets)])
 def current(self,c):return si.context_identity(c,'r',schema=si.REGISTERED_SCHEMA)
 def capture(self,c):
  out=self.root/('capture'+str(len(list(self.root.glob('capture*')))));out.mkdir();(out/'targets.tsv').write_text('target_id\tsequence\nT\tACGT\n');(out/'run_context.json').write_text(json.dumps(c));return out,si.capture(out,c,'r')
 def test_a161_and_distinct_registered_pair_contracts(self):
  for name,frags in self.specs:
   with self.subTest(name=name):r=self.current(self.context(name));self.assertEqual(r['fragments'],list(frags));self.assertEqual(r['adaptor_contract']['pair_id'],name)
 def test_legacy_a161_contract_unchanged_and_other_pair_refused(self):
  c=self.context(self.specs[0][0]);self.assertNotIn('adaptor_contract',si.context_identity(c,'r'))
  with self.assertRaises(ss.StructureSelectionError):si.context_identity(self.context(self.specs[1][0]),'r')
 def test_actual_gui_selection_persists_and_reopens(self):
  parent=QWidget();parent.runtime_context=SimpleNamespace(asset_db_path=self.asset);panel=RunConfigSelectorPanel(parent)
  for name,_ in self.specs:
   index=panel.adaptor_pair_combo.findData(name);self.assertGreaterEqual(index,0);panel.adaptor_pair_combo.setCurrentIndex(index);self.assertEqual(db.get_selected_adaptor_pair_id(self.asset),name)
   reopened=RunConfigSelectorPanel(parent);self.assertEqual(reopened.adaptor_pair_combo.currentData(),name);reopened.close()
  panel.close();parent.close()
 def test_preparation_capture_reopen_and_worker_sequences(self):
  for n,(name,frags)in enumerate(self.specs):
   c=self.context(name);req=PreparationRequest((make_target_record('T','target','ACGT'*20),),{},dict(c['design_defaults_snapshot']),str(self.asset),str(self.root/'history.sqlite3'),adaptor_pair_id=name,adaptor_pair=c['selected_adaptor_pair'],adaptor_ids={'5p':c['adaptor_5p_id'],'3p':c['adaptor_3p_id']},adaptor_records=tuple(c['adaptor_records']),sequence_assets=tuple(c['selected_sequence_assets']))
   parent=self.root/('group'+str(n));parent.mkdir();prepared=prepare_run(req,parent/'r',run_id='r');reopened=json.loads((prepared.output_dir/'run_context.json').read_text());self.assertEqual(reopened['selected_adaptor_pair_id'],name)
   saved=si.capture(prepared.output_dir,reopened,'r');self.assertEqual(saved['schema'],si.REGISTERED_SCHEMA);self.assertEqual(json.loads((prepared.output_dir/'r5_scientific_identity.json').read_text()),saved)
   resolved=worker._selected_adaptor_sequences_for_primer3(reopened);self.assertEqual(resolved['adaptor_5p_sequence'],frags[0].upper());self.assertEqual(resolved['adaptor_3p_sequence'],frags[1].upper())
 def test_live_registry_mismatch_refused(self):
  c=self.context(self.specs[1][0]);db.set_adaptor_pair_enabled(self.asset,self.specs[1][0],False)
  with self.assertRaisesRegex(ss.StructureSelectionError,'registered pair'):self.capture(c)
 def test_live_sequence_change_refused(self):
  c=self.context(self.specs[1][0])
  with sqlite3.connect(self.asset)as conn:conn.execute('UPDATE sequence_asset SET normalized_sequence=? WHERE asset_id=?',('ACGT',c['adaptor_5p_id']))
  with self.assertRaisesRegex(ss.StructureSelectionError,'live registered asset'):self.capture(c)
 def test_disabled_wrong_orientation_and_typed_metadata_refused(self):
  for key,value in [('is_enabled',True),('is_enabled',0),('asset_kind','adaptor_3p'),('spacer_start_1based',True),('normalized_sequence','AAAA')]:
   c=self.context(self.specs[1][0]);c['selected_sequence_assets'][0][key]=value
   with self.subTest(key=key,value=value),self.assertRaises(ss.StructureSelectionError):self.current(c)
 def test_unsupported_terminal_spacer_and_non_dna_refused(self):
  for raw in ['ACgtAC','ACGT','ACGtaa','ACGNgt','acACgt']:
   c=self.context(self.specs[1][0]);c['selected_sequence_assets'][0]['raw_sequence']=raw
   with self.subTest(raw=raw),self.assertRaises(ss.StructureSelectionError):self.current(c)
 def test_pair_ids_sequences_and_unknown_schema_refused(self):
  for key,value in [('selected_adaptor_pair_id',''),('adaptor_5p_id','')]:
   c=self.context(self.specs[1][0]);c[key]=value
   with self.assertRaises(ss.StructureSelectionError):self.current(c)
  c=self.context(self.specs[1][0]);c['adaptor_records'].reverse()
  with self.assertRaises(ss.StructureSelectionError):self.current(c)
  with self.assertRaises(ss.StructureSelectionError):si.context_identity(self.context(self.specs[0][0]),'r',schema='FORGED')
 def evidence(self,reject=False):
  c=self.context(self.specs[1][0]);identity=self.current(c);contract=dict(r5.C,adaptor_contract=identity['adaptor_contract']);r=r5.row('C',1,52);r.update(adaptor_5p_asset_id=c['adaptor_5p_id'],adaptor_3p_asset_id=c['adaptor_3p_id']);r['left_augmented_seq']=identity['fragments'][0].upper()+r['left_probe_seq'];r['right_augmented_seq']=r['right_probe_seq']+identity['fragments'][1].upper()
  with patch.object(r5,'C',contract):ev=r5.evidence(r,reject)
  return c,contract,r,ev
 def test_dynamic_full_oligo_structure_accept_and_reject(self):
  for reject in [False,True]:
   c,contract,r,ev=self.evidence(reject);self.assertEqual(ss.validate_pair(ev,r,contract),'REJECT'if reject else'PASS')
 def test_wrong_registered_assembly_or_cached_pair_refused(self):
  for change in ['fragment','asset','sequence','cache']:
   c,contract,r,ev=self.evidence()
   if change=='fragment':contract['adaptor_contract']['fragments'][0]='ACGTaa'
   if change=='asset':r['adaptor_5p_asset_id']='FOREIGN'
   if change=='sequence':r['left_augmented_seq']='GGTACGCGAAA'+r['left_probe_seq']
   if change=='cache':ev['cache_key']='0'*64
   with self.subTest(change=change),self.assertRaises(ss.StructureSelectionError):ss.validate_pair(ev,r,contract)
 def test_new_pair_rejection_reselects_without_changing_objective(self):
  c,contract,r,ev=self.evidence(True);r2=copy.deepcopy(r);r2.update(candidate_id='D',anchor_id='DA',selection_score=80,subset_weight=80,subset_penalty=20)
  def evaluate(x):
   with patch.object(r5,'C',contract):return r5.evidence(x,x['candidate_id']=='C')
  final,outcomes,rounds=ss.lazy_select([r,r2],worker._weighted_interval_schedule_rows,evaluate,contract=contract);self.assertEqual([x['candidate_id']for x in final],['D']);self.assertEqual(len(rounds),2)
 def test_export_preserves_actual_oligo_not_a161_fallback(self):
  c,contract,r,ev=self.evidence();text=NativeExportService('','',{}).format_native([dict(r,final_rank=1,p1_display_full=r['left_augmented_seq'],p2_display_full=r['right_augmented_seq'])],dict(include_candidate_id=True,include_target=True,include_rank=True,include_tile=True));self.assertIn(r['left_augmented_seq'],text);self.assertIn(r['right_augmented_seq'],text);self.assertNotIn(si.FRAGMENTS[0].upper()+r['left_probe_seq'],text)

 def test_plate_csv_preserves_the_same_full_oligos(self):
  import csv
  from split_probe_designer.export.idt_plate import assign_wells,group_by_target,pair_oligos,parse_split_probe_fasta,write_idt_delimited
  c,contract,r,ev=self.evidence();text=NativeExportService('','',{}).format_native([dict(r,final_rank=1,p1_display_full=r['left_augmented_seq'],p2_display_full=r['right_augmented_seq'])],dict(include_candidate_id=True,include_target=True,include_rank=True,include_tile=True))
  oligos=parse_split_probe_fasta(text,source_fasta='selected.fa');pairs=pair_oligos(oligos,source_fasta='selected.fa');groups=group_by_target(pairs,source_fasta='selected.fa');assignments=assign_wells(groups);out=self.root/'plate';paths=write_idt_delimited(assignments,out,fmt='csv')
  with paths[0].open(newline='')as stream:sequences={row['Sequence']for row in csv.DictReader(stream)}
  self.assertEqual(sequences,{r['left_augmented_seq'],r['right_augmented_seq']})

 def test_registry_change_after_capture_does_not_change_frozen_execution(self):
  c,contract,r,ev=self.evidence();before=copy.deepcopy(contract['adaptor_contract']);
  with sqlite3.connect(self.asset)as conn:conn.execute('UPDATE sequence_asset SET raw_sequence=?, normalized_sequence=? WHERE asset_id=?',('TTTTTTTTaa','TTTTTTTTAA',c['adaptor_5p_id']))
  self.assertEqual(contract['adaptor_contract'],before);self.assertEqual(ss.validate_pair(ev,r,contract),'PASS')

 def test_real_viennarna_uses_selected_full_oligos(self):
  import shutil
  from split_probe_designer.full_probe_qc.viennarna_adapter import evaluate_single_impl,evaluate_pairwise_impl
  c,contract,r,ev=self.evidence();rnafold=shutil.which('RNAfold');rnaduplex=shutil.which('RNAduplex');self.assertTrue(rnafold);self.assertTrue(rnaduplex)
  config=dict(external_tool_paths={'RNAfold':rnafold,'RNAduplex':rnaduplex},temperature_c=37.0,single_warn_threshold=3.0,single_reject_threshold=8.0,timeout_seconds=30)
  for side,sequence in [('P1',r['left_augmented_seq']),('P2',r['right_augmented_seq'])]:
   result=evaluate_single_impl(probe_id='REAL::'+side,probe_seq_full=sequence,work_dir=self.root/'real-vienna',config=config);self.assertEqual(result['detail_json']['status'],'ok',result['summary']);self.assertEqual(result['detail_json']['probe_seq_full'],sequence)
  pair=evaluate_pairwise_impl(probe_id_a='REAL::P1',probe_seq_full_a=r['left_augmented_seq'],probe_id_b='REAL::P2',probe_seq_full_b=r['right_augmented_seq'],work_dir=self.root/'real-vienna',config=config);self.assertEqual(pair['detail_json']['status'],'ok',pair['summary']);self.assertEqual(pair['detail_json']['probe_seq_full_a'],r['left_augmented_seq']);self.assertEqual(pair['detail_json']['probe_seq_full_b'],r['right_augmented_seq'])

 def verification_fixture(self,name):
  c=self.context(name);root,saved=self.capture(c)
  (root/'result_stub.json').write_text(json.dumps(dict(run_id='r')))
  identity=dict(run_id='r',effective_parameters=c['design_defaults_snapshot'],primer3_chemistry=si.FIXED_CHEMISTRY,scientific_identity_contract=si.REGISTERED_SCHEMA)
  (root/'run_identity.json').write_text(json.dumps(identity))
  (root/'tool_invocations.json').write_text(json.dumps(dict(calls=[])))
  conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row;self.addCleanup(conn.close)
  for table in ('provenance_run_identity','provenance_candidate_trace','provenance_tool_identity','provenance_reference_identity','provenance_export_trace'):conn.execute('CREATE TABLE '+table+'(run_id TEXT)')
  conn.execute('CREATE TABLE r5_selection_contract(contract_json TEXT)');conn.execute('INSERT INTO r5_selection_contract VALUES (?)',(json.dumps(dict(identity_contract=si.REGISTERED_SCHEMA)),))
  conn.execute('CREATE TABLE r5_input_identity(run_id TEXT,schema TEXT,identity_json TEXT)');conn.execute('INSERT INTO r5_input_identity VALUES (?,?,?)',('r',si.REGISTERED_SCHEMA,ss.canonical(saved)))
  conn.execute('CREATE TABLE candidate_primer3_eval(candidate_id TEXT,adaptor_5p_asset_id TEXT,adaptor_3p_asset_id TEXT,left_probe_seq TEXT,right_probe_seq TEXT,left_augmented_seq TEXT,right_augmented_seq TEXT,screen_pass INTEGER)')
  conn.execute('INSERT INTO candidate_primer3_eval VALUES (?,?,?,?,?,?,?,?)',('C',c['adaptor_5p_id'],c['adaptor_3p_id'],'ACGT','TGCA',saved['fragments'][0].upper()+'ACGT','TGCA'+saved['fragments'][1].upper(),0))
  return root,conn,c
 def test_registered_identity_full_persisted_input_verification(self):
  for name,_ in self.specs:
   root,conn,c=self.verification_fixture(name);self.assertEqual(si.verify(root,conn,c,'r'),si.REGISTERED_SCHEMA)
 def test_registered_identity_downgrade_and_contract_mismatch_refused(self):
  for change in ['marker','capture','contract','assembly']:
   root,conn,c=self.verification_fixture(self.specs[1][0])
   if change=='marker':
    p=root/'run_identity.json';v=json.loads(p.read_text());v['scientific_identity_contract']=si.SCHEMA;p.write_text(json.dumps(v))
   elif change=='capture':conn.execute("UPDATE r5_input_identity SET schema='FORGED'")
   elif change=='contract':conn.execute('UPDATE r5_selection_contract SET contract_json=?',(json.dumps(dict(identity_contract=si.SCHEMA)),))
   else:conn.execute("UPDATE candidate_primer3_eval SET left_augmented_seq='GGTACGCGAAAACGT'")
   with self.subTest(change=change),self.assertRaises(ss.StructureSelectionError):si.verify(root,conn,c,'r')
 def test_malformed_run_identity_refuses_as_scientific_error(self):
  for value in [[],None,1,'wrong']:
   root,conn,c=self.verification_fixture(self.specs[1][0]);(root/'run_identity.json').write_text(json.dumps(value))
   with self.subTest(value=value),self.assertRaises(ss.StructureSelectionError):si.verify(root,conn,c,'r')

 def test_actual_gui_request_capture_and_headless_preparation_parity(self):
  from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
  name=self.specs[1][0];parent=QWidget();parent.runtime_context=SimpleNamespace(asset_db_path=self.asset,history_db_path=self.root/'history.sqlite3',asset_store_path=self.root,history_store_path=self.root)
  tab=RunSetupTab(parent);tab._targets=[make_target_record('T','target','ACGT'*20)]
  try:
   index=tab.run_config_panel.adaptor_pair_combo.findData(name);self.assertGreaterEqual(index,0);tab.run_config_panel.adaptor_pair_combo.setCurrentIndex(index)
   tab._write_design_run_files(self.root/'GUI',run_id='GUI',selector_state={},targets=tab._targets)
   c=json.loads((self.root/'GUI/run_context.json').read_text());saved=si.capture(self.root/'GUI',c,'GUI');self.assertEqual(saved['pair_id'],name);self.assertEqual(c['design_defaults_snapshot']['scientific_selection_mode'],ss.MODE)
   request=tab._prepared_run.request;prepared=prepare_run(request,self.root/'CLI',run_id='CLI');cli=si.capture(prepared.output_dir,prepared.context,'CLI')
   for k in ['pair_id','asset_ids','fragments','fragment_sha256','primer3','adaptor_contract']:self.assertEqual(saved[k],cli[k])
  finally:tab._status_poll_timer.stop();tab.close();parent.close()
 def test_gui_retains_unsupported_metadata_for_actionable_rejection(self):
  from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
  name='SYNTHETIC_UNSUPPORTED_UNIT_ONLY';p1=db.register_sequence_asset(self.asset,asset_name='unsupported',asset_kind='adaptor_5p',raw_sequence='ACGTACGT');p2=self.context(self.specs[0][0])['adaptor_3p_id'];db.register_adaptor_pair(self.asset,pair_name=name,pair_id=name,adaptor_5p_asset_id=p1,adaptor_3p_asset_id=p2);db.set_selected_adaptor_pair_id(self.asset,name)
  proxy=SimpleNamespace(_runtime_context=lambda:SimpleNamespace(asset_db_path=self.asset),_selected_adaptor_ids=lambda:{'5p':p1,'3p':p2})
  records=RunSetupTab._selected_sequence_asset_records(proxy);self.assertIsNone(records[0]['spacer_start_1based'])
  c=self.context(name);c['selected_sequence_assets']=records
  with self.assertRaisesRegex(ss.StructureSelectionError,'spacer'):self.current(c)
