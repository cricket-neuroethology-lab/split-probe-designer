from pathlib import Path
import tempfile,unittest,concurrent.futures,json
from split_probe_designer.application.preparation import PreparationRequest,prepare_run,register_prepared_run
from split_probe_designer.io.fasta_io import make_target_record
from split_probe_designer.db.history_db import initialize_history_db,get_run_output_dir
class SharedPreparationTests(unittest.TestCase):
 def request(self,parent):
  return PreparationRequest((make_target_record('A%7C','Unicode 日本語 name','ACGT'),),{'selected_genome_id':'FIXTURE','bowtie2_ready':True,'blast_ready':True}, {},str(parent/'assets.sqlite'),str(parent/'history.sqlite'),display_name='fixture',preview_text='preview')
 def test_independent_json_snapshot(self):
  value={'scoring':{'x':1}};request=PreparationRequest((),{},value,'','');value['scoring']['x']=9;self.assertEqual(request.design_defaults['scoring']['x'],1)
 def test_same_and_different_id_atomic(self):
  for names in [('SAME','SAME'),('A','B')]:
   with tempfile.TemporaryDirectory() as d:
    parent=Path(d);req=self.request(parent)
    def call(name):
     try:prepare_run(req,parent/name,run_id=name);return 'OK'
     except FileExistsError:return 'COLLISION'
    with concurrent.futures.ThreadPoolExecutor(2) as pool:answers=list(pool.map(call,names))
    self.assertEqual(answers.count('OK'),1 if names[0]==names[1] else 2)
 def test_registration_ownership_and_history(self):
  with tempfile.TemporaryDirectory() as d:
   parent=Path(d);req=self.request(parent);initialize_history_db(req.history_db_path);prepared=prepare_run(req,parent/'A',run_id='A');register_prepared_run(prepared);self.assertTrue(Path(get_run_output_dir(req.history_db_path,run_id='A')).samefile(parent/'A'))
   (parent/'A').rename(parent/'ORIGINAL');(parent/'A').mkdir()
   with self.assertRaises(RuntimeError):register_prepared_run(prepared)
   self.assertTrue((parent/'ORIGINAL/targets.tsv').exists())
 def test_missing_parent_fails_before_allocation(self):
  with tempfile.TemporaryDirectory() as d:
   parent=Path(d);req=self.request(parent)
   missing_parent=parent/'missing'
   with self.assertRaises(FileNotFoundError):prepare_run(req,missing_parent/'A',run_id='A')
   self.assertFalse(missing_parent.exists())
 def test_invalid_query_no_allocation(self):
  with tempfile.TemporaryDirectory() as d:
   parent=Path(d);req=PreparationRequest((make_target_record('bad space','name','ACGT'),),{},{},'','')
   with self.assertRaises(ValueError):prepare_run(req,parent/'A',run_id='A')
   self.assertFalse((parent/'A').exists())
 def test_rejects_fasta_grammar_query_ids_before_allocation(self):
  for query_id in ('>Q','A>B','A@B','A'*129):
   with self.subTest(query_id=query_id),tempfile.TemporaryDirectory() as d:
    parent=Path(d);req=PreparationRequest((make_target_record(query_id,'name','ACGT'),),{},{},'','')
    with self.assertRaises(ValueError):prepare_run(req,parent/'A',run_id='A')
    self.assertFalse((parent/'A').exists())
