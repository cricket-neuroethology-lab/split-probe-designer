"""Bounded regression for saved Ubuntu scientific implementation."""
import tempfile, unittest
from pathlib import Path
from split_probe_designer.full_probe_qc.structure_metrics import structure_metrics
from split_probe_designer.full_probe_qc.viennarna_adapter import _parse_single_record, _parse_duplex_energy_from_stdout
from split_probe_designer.jobs.design_run_stub import _parse_bowtie2_sam
class UbuntuScientificRestorationTests(unittest.TestCase):
 def test_nested_stem_and_invalid_balance(self):
  self.assertEqual(structure_metrics('((..))')['max_stem_bp'],2)
  self.assertEqual(structure_metrics('((..))((...))')['max_stem_bp'],2)
  with self.assertRaises(ValueError):structure_metrics('((...)')
 def test_sam_reference_length_indels_and_reject_bad_cigar(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'hit.sam';p.write_text('target\t0\tchr1\t100\t40\t5M2D5M\t*\t0\t0\tACGTACGTAC\t*\tNM:i:2\n')
   hits,_=_parse_bowtie2_sam(p);self.assertEqual(hits[0]['end_1based'],111)
   p.write_text('target\t0\tchr1\t100\t40\t5Mbad5M\t*\t0\t0\tACGTACGTAC\t*\n')
   with self.assertRaises(ValueError):_parse_bowtie2_sam(p)
 def test_vienna_record_identity_length_and_energy(self):
  self.assertEqual(_parse_single_record('>p\nACGU\n.... ( 0.00)\n',expected_id='p',expected_sequence='ACGT'),('....',0.0))
  with self.assertRaises(RuntimeError):_parse_single_record('>wrong\nACGU\n.... ( 0.00)\n',expected_id='p')
  with self.assertRaises(RuntimeError):_parse_single_record('>p\nACGU\n... ( 0.00)\n',expected_id='p')
  self.assertEqual(_parse_duplex_energy_from_stdout('..&.. 1,2 : 1,2 (-1.20)\n'),-1.2)
  with self.assertRaises(RuntimeError):_parse_duplex_energy_from_stdout('..&.. (-1.20)\n..&.. (-2.00)\n')
if __name__=='__main__':unittest.main()
