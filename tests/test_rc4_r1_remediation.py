"""Regression oracles for independent Phase A A-01 through A-06."""
import contextlib
import io
import json
import math
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.full_probe_qc import viennarna_adapter as v, rnastructure_adapter as r
from split_probe_designer.jobs import design_run_stub as engine
from split_probe_designer.jobs.structure_selection import validate_single, StructureSelectionError
from split_probe_designer.provenance import atomic_json, finalize_run, verify_run, record_export, file_identity
from split_probe_designer.export.plate_export.cli import main


class StructureTests(unittest.TestCase):
    def test_topological_stacks(self):
        for structure, expected in [('((..))((..))',2),('(((...)))',3),('((.(...)))',2),('((..(..)..))',2),('()()',1),('....',0),('',0)]:
            for adapter in (v,r):
                with self.subTest(structure=structure,adapter=adapter.__name__):
                    self.assertEqual(adapter._structure_metrics_from_dot_bracket(structure)['max_stem_bp'],expected)

    def test_bad_structures(self):
        for structure in ['(',')(', 'x', '(..)x', '(()']:
            for adapter in (v,r):
                with self.subTest(structure=structure),self.assertRaises(ValueError):
                    adapter._structure_metrics_from_dot_bracket(structure)

    def test_single_record(self):
        self.assertEqual(v._parse_single_record('>P1\nACGU\n(()) (-1.25)\n',expected_id='P1',expected_sequence='ACGT'),('(())',-1.25))

    def test_rnafold_rejections(self):
        valid='>P1\nACGT\n(()) (-1.00)\n'
        cases=['',valid+valid,'ACGT\n(()) (-1)\n',valid+'noise\n',valid.replace('ACGT','ACGX'),valid.replace('(())','((..))'),valid.replace('(())',')()('),valid.replace('-1.00','nan'),valid.replace('-1.00','inf'),valid.replace('-1.00','1e999'),valid.replace('>P1','>wrong'),valid.replace('ACGT','AAAA')]
        for stdout in cases:
            with self.subTest(stdout=stdout),self.assertRaises((RuntimeError,ValueError)):
                v._parse_single_record(stdout,expected_id='P1',expected_sequence='ACGT')

    def test_original_multirecord_production_and_verifier(self):
        seq='ACGTACGTACGT'
        single=f'>P1\n{seq}\n............ (-1.00)\n'
        multiple=f'>P1\n{seq}\n((((....)))) (-10.00)\n>unexpected\n{seq}\n............ (-1.00)\n'
        with tempfile.TemporaryDirectory() as tmp,patch.object(v,'_resolve_executable',return_value='/fake/RNAfold'):
            with patch.object(v,'_run_command',return_value=subprocess.CompletedProcess([],0,multiple,'')):
                refused=v.evaluate_single_impl(probe_id='P1',probe_seq_full=seq,work_dir=Path(tmp),config={})
            self.assertEqual(refused['detail_json']['status'],'error')
            contract=dict(executable='/fake/RNAfold',warn_threshold=3,reject_threshold=8)
            with self.assertRaises(StructureSelectionError):validate_single(refused,seq,contract)
            with patch.object(v,'_run_command',return_value=subprocess.CompletedProcess([],0,single,'')):
                good=v.evaluate_single_impl(probe_id='P1',probe_seq_full=seq,work_dir=Path(tmp),config={})
            self.assertEqual(validate_single(good,seq,contract),'PASS')
            good['detail_json']['stdout']=multiple
            with self.assertRaises(StructureSelectionError):validate_single(good,seq,contract)


class SamTests(unittest.TestCase):
    def parse(self,cigar,sequence_length,flag=0,pos=100,mapq=42):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'hit.sam'
            p.write_text('\t'.join(['q__TILE',str(flag),'chr1',str(pos),str(mapq),cigar,'*','0','0','A'*sequence_length,'*','NM:i:0'])+'\n')
            return engine._parse_bowtie2_sam(p)[0][0]

    def test_query_reference_and_reverse(self):
        for cigar,length,end in [('5S10M5S',20,109),('10M2D10M',20,121),('10M2I10M',22,119),('3H2S4=1X3I2D5N2M1P2S4H',14,113),('1M',1,100)]:
            for flag in (0,16):
                with self.subTest(cigar=cigar,flag=flag):
                    row=self.parse(cigar,length,flag)
                    self.assertEqual(row['end_1based'],end)
                    self.assertEqual(row['query_consumed_length'],length)
                    self.assertEqual(row['position_0based'],99)
                    self.assertEqual(row['strand'],'-' if flag==16 else '+')

    def test_bad_cigar_and_domains(self):
        for cigar in ['*','','0M','10Mgarbage','-1M','10M1','2M2H2M','2M1S2M','3I','3D']:
            with self.subTest(cigar=cigar),self.assertRaises(ValueError):self.parse(cigar,4)
        for args in [('4M',3),('4M',4,0,0),('4M',4,0,2147483647),('4M',4,0,1,256),('4M',4,-1)]:
            with self.subTest(args=args),self.assertRaises(ValueError):self.parse(*args)
        self.assertEqual(self.parse('1M',1,pos=1)['position_0based'],0)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.ws=Path(self.tmp.name);self.run=self.ws/'run';self.run.mkdir()
        atomic_json(self.run/'run_context.json',dict(run_id='r',design_defaults_snapshot={}))

    def native(self,name='native',candidate='C1'):
        path=self.ws/(name+'.fa');path.write_text(f'>target|candidate={candidate}|P1\nACGT\n>target|candidate={candidate}|P2\nTGCA\n')
        record_export(path.with_suffix('.fa.provenance.json'),dict(export_sha256=file_identity(path)['sha256'],run_id='r',source_candidate_ids=[candidate],publication_root=str(self.run)))
        return path

    def export(self,path,stem='plate'):
        out=io.StringIO();err=io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            code=main([str(path),'--format','csv','--output',str(self.ws/stem)])
        return code,out.getvalue(),err.getvalue()

    def files(self):
        return {str(p.relative_to(self.ws)):p.read_bytes() for p in self.ws.rglob('*') if p.is_file()}

    def test_failed_status_refuses_before_visible_write(self):
        for status in ('failed','running','aborted'):
            with self.subTest(status=status):
                finalize_run(self.run,run_id='r',status=status)
                path=self.native()
                code,out,err=self.export(path,stem=status)
                self.assertEqual(code,1);self.assertNotIn('Wrote',out)
                self.assertEqual(verify_run(self.run)['run_status'],status)
                self.assertFalse(list(self.ws.glob(status+'*')))

    def test_completed_legacy_preserved_and_collision_refuses(self):
        finalize_run(self.run,run_id='r',status='completed');path=self.native()
        code,out,err=self.export(path);self.assertEqual(code,0,err)
        proof=verify_run(self.run)
        self.assertEqual(proof['run_status'],'completed');self.assertEqual(proof['scientific_database'],'LEGACY_PARENT_UNKNOWN')
        second=self.native('second','C2');before=self.files()
        code,out,err=self.export(second)
        self.assertEqual(code,1);self.assertNotIn('Wrote',out)
        self.assertEqual(before,self.files())
        self.assertEqual(verify_run(self.run)['run_status'],'completed')

    def test_registration_database_failure_rolls_back_and_preserves_prior(self):
        finalize_run(self.run,run_id='r',status='completed');path=self.native()
        self.assertEqual(self.export(path)[0],0)
        original=self.files()
        with patch('split_probe_designer.provenance.finalize_run',side_effect=sqlite3.OperationalError('injected DB failure')):
            code,out,err=self.export(path,'new')
        self.assertEqual(code,1);self.assertNotIn('Wrote',out)
        for p,data in original.items():self.assertEqual((self.ws/p).read_bytes(),data,p)
        self.assertFalse(list(self.ws.glob('new*')))
        self.assertEqual(verify_run(self.run)['run_status'],'completed')

    def test_filesystem_failure_removes_only_new_files(self):
        finalize_run(self.run,run_id='r',status='completed');path=self.native()
        real_link=os.link;counter=[0]
        def fail_link(*args,**kwargs):
            counter[0]+=1
            if counter[0]==2:raise OSError('injected publish failure')
            return real_link(*args,**kwargs)
        with patch('split_probe_designer.export.plate_transaction.os.link',side_effect=fail_link):
            code,out,err=self.export(path)
        self.assertEqual(code,1);self.assertNotIn('Wrote',out)
        self.assertFalse(list(self.ws.glob('plate*')))
        self.assertEqual(verify_run(self.run)['run_status'],'completed')

    def test_direct_registration_idempotent(self):
        from split_probe_designer.export.plate_order_integrity import register_plate_export
        finalize_run(self.run,run_id='r',status='completed');path=self.native();self.assertEqual(self.export(path)[0],0)
        before=self.files();register_plate_export(self.ws/'plate.provenance.json');self.assertEqual(before,self.files())

    def test_pending_interruption_is_not_verified(self):
        from split_probe_designer.export.plate_transaction import pending_for
        from split_probe_designer.export.plate_order_integrity import verify_plate_export,PlateOrderIntegrityError
        finalize_run(self.run,run_id='r',status='completed');path=self.native();self.assertEqual(self.export(path)[0],0)
        pending=pending_for(self.ws/'plate.provenance.json');pending.parent.mkdir(exist_ok=True);pending.write_text('{}')
        with self.assertRaises(PlateOrderIntegrityError):verify_plate_export(self.ws/'plate.provenance.json')
        self.assertEqual(self.export(path)[0],1)


class CompatibilityTests(unittest.TestCase):
    def test_python_support_metadata(self):
        import tomllib
        project=tomllib.loads((Path(__file__).parents[1]/'pyproject.toml').read_text())['project']
        self.assertEqual(project['requires-python'],'>=3.10')
        self.assertIn("tomli>=2; python_version < '3.11'",project['dependencies'])
