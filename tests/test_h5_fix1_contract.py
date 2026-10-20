import unittest,tempfile,json,copy
from pathlib import Path
from split_probe_designer.io._owned_directory import validate_query_id,_validate_targets
from split_probe_designer.io.fasta_io import make_target_record
from split_probe_designer.jobs.annotation_integrity import canonical_export_order
from split_probe_designer.export._publication import _expected_marker,_IDENTITY
class H5Fix1Contracts(unittest.TestCase):
 def test_query_declared_grammar_and_display_separation(self):
  for value in ('Q','percent%7C','ID|pipe','rank=2','Q'*128):
   validate_query_id(value);_validate_targets([make_target_record(value,'Unicode 日本語 spaced display','ACGT')])
  for value in ('@Q','Q@','Q@X','Q X','Q\tX','Q\x00X','日本語','Q'*129,''):
   with self.subTest(value=value),self.assertRaises(ValueError):validate_query_id(value)
 def test_persisted_rank_not_caller_or_query_insertion_order(self):
  known={'A':{'rank_index':2},'B':{'rank_index':1},'C':{'rank_index':3}}
  canonical_export_order(known,['B','A','C']);canonical_export_order(known,['A','C'])
  for ids in (['C','A','B'],['A','B','C'],['B','C','A'],['B','B','C'],['UNKNOWN']):
   with self.subTest(ids=ids),self.assertRaises(ValueError):canonical_export_order(known,ids)
 def test_corrupted_persisted_ranks_are_never_repaired(self):
  for ranks in ([1,1],[1,3],[0,1],[True,2],[None,2]):
   known={str(i):{'rank_index':rank} for i,rank in enumerate(ranks)}
   with self.subTest(ranks=ranks),self.assertRaises(ValueError):canonical_export_order(known,list(known))
 def test_immutable_marker_seals_intent_not_mutable_progress(self):
  j=dict(identity_contract=_IDENTITY,id='a'*32,run_id='RUN',destination='/owned/native.fa',sha256='b'*64,parent_identity=[1,2],context_sha256='c'*64,ids=['B','A'],settings={'scope':'all'},stage='.stage',archive_preexisted=False,historical_traces=[],state='INTENT',stage_inode=None)
  marker=_expected_marker(Path('/owned/run'),j)
  for key,value in [('parent_identity',[0,0]),('run_id','OTHER'),('ids',['A','B']),('context_sha256','d'*64)]:
   changed=copy.deepcopy(j);changed[key]=value;self.assertNotEqual(marker,_expected_marker(Path('/owned/run'),changed))
  changed=copy.deepcopy(j);changed.update(state='COMMITTED',stage_inode=[3,4]);self.assertEqual(marker,_expected_marker(Path('/owned/run'),changed))
