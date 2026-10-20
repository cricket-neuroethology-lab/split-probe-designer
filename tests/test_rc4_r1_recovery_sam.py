"""SAM v1.6 mandatory domains before unmapped filtering; no oracle weakening."""
from pathlib import Path
import tempfile
import unittest

from split_probe_designer.jobs.design_run_stub import _parse_bowtie2_sam


class SamMandatoryFieldTests(unittest.TestCase):
    def parse(self, **changes):
        row = dict(qname='q__TILE', flag='4', rname='*', pos='0', mapq='0',
                   cigar='*', rnext='*', pnext='0', tlen='0', seq='ACGT', qual='*')
        row.update(changes)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.sam'
            path.write_text('\t'.join(row.values()) + '\n')
            return _parse_bowtie2_sam(path)

    def test_invalid_flags_before_unmapped_skip(self):
        for flag in ('-1', '-4', '65536', '65540', 'bad', ''):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                self.parse(flag=flag)

    def test_unmapped_mandatory_field_domains(self):
        for fields in [dict(qname=''), dict(qname='with space'), dict(qname='x'*255),
                       dict(pos='-1'), dict(pos=str(2**31)), dict(mapq='-1'), dict(mapq='256'),
                       dict(pnext='-1'), dict(pnext=str(2**31)), dict(tlen=str(-2**31)),
                       dict(tlen=str(2**31)), dict(rname='bad name'), dict(rnext='bad name'),
                       dict(cigar='10Mgarbage'), dict(cigar='10Q'), dict(seq='AC1T'),
                       dict(qual='!!!'), dict(qual='    '), dict(seq='*', qual='!!!!')]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.parse(**fields)

    def test_valid_unmapped_unlocated_and_placed(self):
        for fields in [{}, dict(seq='*'), dict(rname='chr1',pos='100',mapq='255',cigar='4M'),
                       dict(flag='20'), dict(flag='65535'),
                       dict(rname='chr1',pos='2147483647',pnext='2147483647',tlen='-2147483647')]:
            with self.subTest(fields=fields):
                hits, summary = self.parse(**fields)
                self.assertEqual(hits, [])
                self.assertEqual(summary['total_hits'], 0)

    def test_mapped_location_required_by_bowtie2_consumer(self):
        for fields in [dict(flag='0'),dict(flag='16',rname='chr1',cigar='4M')]:
            with self.subTest(fields=fields),self.assertRaises(ValueError):self.parse(**fields)

    def test_reverse_and_reference_consuming_operations(self):
        hits,_=self.parse(flag='16',rname='chr1',pos='100',mapq='42',
                          cigar='1H1S2M1I1=1X2D3N1P1S1H',seq='ACGTACG')
        self.assertEqual(hits[0]['strand'],'-')
        self.assertEqual(hits[0]['query_consumed_length'],7)
        self.assertEqual(hits[0]['end_1based'],108)

    def test_missing_mandatory_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'short.sam';path.write_text('q\t4\t*\n')
            with self.assertRaises(ValueError):_parse_bowtie2_sam(path)
