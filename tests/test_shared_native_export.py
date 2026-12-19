import unittest,subprocess,sys,json
from split_probe_designer.application.native_export import NativeExportService,DEFAULT_NATIVE_SETTINGS
class SharedNativeTests(unittest.TestCase):
 def test_service_import_has_no_gui_dependency(self):
  q=subprocess.run([sys.executable,'-B','-c',"import sys; from split_probe_designer.application.native_export import NativeExportService; assert not any(x.startswith('PyQt6') for x in sys.modules)"],capture_output=True,text=True)
  self.assertEqual(q.returncode,0,q.stderr)
 def test_historical_bytes_case_and_orientation_preserved(self):
  service=NativeExportService('','',{});rows=[dict(target_name='Unicode 日本語 name',candidate_id='opaque%7C',final_rank=1,tile_start_1based=2,tile_end_1based=53,p1_display_full='aaACGT',p2_display_full='TGCAaa')]
  text=service.format_native(rows,dict(include_candidate_id=True,include_target=True,include_rank=True,include_tile=True))
  self.assertEqual(text,'>Unicode 日本語 name|rank=1|candidate=opaque%7C|tile=2-53|P1\naaACGT\n>Unicode 日本語 name|rank=1|candidate=opaque%7C|tile=2-53|P2\nTGCAaa\n')
 def test_no_context_does_not_claim_verified_zero(self):
  self.assertIsNone(NativeExportService('','',{}).zero_outcome())

 def test_unqualified_historical_publication_never_claims_complete_verified(self):
  from split_probe_designer.provenance import ProvenanceError
  from pathlib import Path
  import tempfile
  with tempfile.TemporaryDirectory() as d:
   service=NativeExportService('','',{});destination=Path(d)/'native.fa';rows=[dict(target_name='legacy',candidate_id='C',p1_display_full='ACGT',p2_display_full='TGCA')]
   with self.assertRaises(ProvenanceError):service.publish_native(destination,rows)
   self.assertFalse(destination.exists());self.assertFalse(destination.with_suffix('.fa.provenance.json').exists())
