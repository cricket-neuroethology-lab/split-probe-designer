import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.headless import execute,optimization_flags,package_identity,required_tool_names,validate_request,verify_completion,ProvenanceError
class HeadlessContractTests(unittest.TestCase):
 def test_engine_specific_tool_identity_contract(self):
  base={'scientific_selection_mode':'structure_aware_uncapped_v1','scoring':{}}
  for engine,expected in (
   ('viennarna',{'bowtie2','blastn','primer3_core','RNAfold'}),
   ('rnastructure',{'bowtie2','blastn','primer3_core','Fold','efn2'}),
   ('none',{'bowtie2','blastn','primer3_core'}),
  ):
   self.assertEqual(required_tool_names({**base,'full_probe_qc_engine':engine}),expected)
 def test_invalid_attempt_and_timeout_never_allocate(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'ATTEMPT'
   for attempt,timeout in [('..',600),('A',0),('A',float('inf'))]:
    result=execute({},p,attempt,timeout);self.assertEqual(result['status'],'BLOCKED');self.assertFalse(p.exists())
 def test_package_mismatch_refuses(self):
  with self.assertRaisesRegex(ValueError,'PACKAGE_RESOURCE_IDENTITY'):validate_request(dict(schema='SPD_HEADLESS_REQUEST_V1',package_sha256='0'*64))
 def test_missing_success_and_failure_never_zero(self):
  for label in ('RUNNING','FAILED_TECHNICAL','DEFERRED_TIMEOUT','CANCELLED','INCOMPLETE_EXPORT'):
   with self.subTest(label=label),self.assertRaises(ProvenanceError):verify_completion(dict(schema='SPD_HEADLESS_STATUS_V1',status=label,worker_exit=0,selected_count=0))
 def test_identity_contains_installed_services_and_resources(self):
  identity=package_identity();names={x[0] for x in identity['resources']};self.assertIn('application/preparation.py',names);self.assertIn('application/native_export.py',names);self.assertIn('db/asset_schema.sql',names);self.assertIn('export/idt_plate/cli.py',names)
 def test_optimization_contract_is_always_on_and_rejects_disable_request(self):
  flags=optimization_flags({})
  self.assertTrue(flags['tm_first_preblast']);self.assertTrue(flags['blast_query_dedup'])
  self.assertEqual(flags['contract'],'PRODUCT_ALWAYS_ON_V1')
  with self.assertRaisesRegex(ValueError,'OPTIMIZATION_CONTRACT_ALWAYS_ON'):
   optimization_flags({'experimental_optimization':{'tm_first_preblast':False,'blast_query_dedup':True}})
 def test_development_optimization_key_rejected_at_request_validation(self):
  request={'schema':'SPD_HEADLESS_REQUEST_V1','package_sha256':'bad','preparation':{'design_defaults':{'_spd_development_optimization_contract':'DEVELOPMENT_BASELINE_ONLY'}}}
  with self.assertRaisesRegex(ValueError,'UNAUTHORIZED_OPTIMIZATION_CONTRACT_KEY'):
   validate_request(request)
 def test_environment_optimization_override_rejected_before_workspace_allocation(self):
  with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'SPLIT_PROBE_EXPERIMENTAL_TM_FIRST':'0'}):
   p=Path(d)/'ATTEMPT'
   result=execute({'schema':'SPD_HEADLESS_REQUEST_V1','package_sha256':'bad'},p,'A',timeout=1)
   self.assertEqual(result['status'],'BLOCKED');self.assertFalse(p.exists())
