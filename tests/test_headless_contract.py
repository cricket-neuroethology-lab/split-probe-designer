import json,tempfile,unittest
from pathlib import Path
from split_probe_designer.headless import execute,package_identity,validate_request,verify_completion,ProvenanceError
class HeadlessContractTests(unittest.TestCase):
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
