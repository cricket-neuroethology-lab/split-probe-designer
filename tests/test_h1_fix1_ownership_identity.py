from __future__ import annotations
import json,os,tempfile,threading,concurrent.futures,unittest
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.io import _owned_directory as owned
from split_probe_designer.export.idt_plate import parse_split_probe_fasta,IdtPlateContractError
from split_probe_designer.jobs.annotation_integrity import HEADER_CONTRACT,escape

class OwnershipTests(unittest.TestCase):
    def test_existing_empty_populated_symlink_file_dangling(self):
        for kind in ('empty','populated','symlink','file','dangling'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                root=Path(d);path=root/'RUN';sibling=root/'KEEP';sibling.mkdir();(sibling/'sentinel').write_text('keep')
                if kind in ('empty','populated'):path.mkdir()
                if kind=='populated':(path/'data').write_text('keep')
                elif kind=='symlink':path.symlink_to(sibling)
                elif kind=='file':path.write_text('keep')
                elif kind=='dangling':path.symlink_to(root/'absent')
                before=path.lstat()
                with self.assertRaises((FileExistsError,OSError)):
                    with owned._RunDirectory(path,'RUN'):pass
                self.assertEqual(before.st_ino,path.lstat().st_ino);self.assertEqual((sibling/'sentinel').read_text(),'keep')
    def test_parent_escape_invalid_run_id(self):
        with tempfile.TemporaryDirectory() as d:
            for run,path in (('../bad',Path(d)/'../bad'),('RUN',Path(d)/'OTHER'),('',Path(d)/'RUN')):
                with self.subTest(run=run),self.assertRaises(ValueError):owned._RunDirectory(path,run)
    def test_parent_substitution_no_write_to_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            outer=Path(d);root=outer/'root';root.mkdir(mode=0o700);path=root/'RUN'
            def attack(stage):
                if stage=='after_allocate':root.rename(outer/'owned_moved');root.mkdir(mode=0o700);(root/'KEEP').write_text('keep')
            with patch.object(owned,'_phase',side_effect=attack),self.assertRaisesRegex(RuntimeError,'parent ownership'):
                with owned._RunDirectory(path,'RUN') as owner:owner.write('run_context.json','{}')
            self.assertEqual((root/'KEEP').read_text(),'keep');self.assertFalse((root/'RUN').exists())
    def test_symlink_race_after_allocation_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/'RUN';sibling=root/'sibling';sibling.mkdir();(sibling/'run_context.json').write_text('keep')
            def attack(stage):
                if stage=='after_allocate':path.rename(root/'owned_moved');path.symlink_to(sibling)
            with patch.object(owned,'_phase',side_effect=attack),self.assertRaisesRegex(RuntimeError,'directory ownership'):
                with owned._RunDirectory(path,'RUN') as owner:owner.write('run_context.json','{}')
            self.assertEqual((sibling/'run_context.json').read_text(),'keep')
    def test_swap_after_check_writes_only_owned_descriptor(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/'RUN'
            def attack(stage):
                if stage=='before_write:run_context.json':path.rename(root/'owned_moved');path.mkdir();(path/'run_context.json').write_text('keep')
            with patch.object(owned,'_phase',side_effect=attack),self.assertRaisesRegex(RuntimeError,'directory ownership'):
                with owned._RunDirectory(path,'RUN') as owner:owner.write('run_context.json','new owned bytes')
            self.assertEqual((path/'run_context.json').read_text(),'keep');self.assertEqual((root/'owned_moved/run_context.json').read_text(),'new owned bytes')
    def test_interrupted_preparation_no_cleanup_repeated_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/'RUN'
            with patch('os.rmdir',side_effect=AssertionError('cleanup forbidden')):
                with self.assertRaisesRegex(RuntimeError,'interruption'):
                    with owned._RunDirectory(path,'RUN') as owner:
                        owner.write('run_context.json','evidence');raise RuntimeError('interruption')
            self.assertEqual((path/'run_context.json').read_text(),'evidence');self.assertEqual(json.loads((path/'.preparation_owner.json').read_text())['state'],'CREATED')
            with self.assertRaises(FileExistsError):
                with owned._RunDirectory(path,'RUN'):pass
    def test_concurrent_same_and_different_id(self):
        for names in (('SAME','SAME'),('ONE','TWO')):
            with self.subTest(names=names),tempfile.TemporaryDirectory() as d:
                root=Path(d);barrier=threading.Barrier(2)
                def prepare(name):
                    barrier.wait()
                    try:
                        with owned._RunDirectory(root/name,name) as owner:owner.write('run_context.json',name);binding=owner.finish()
                        owned._validate_binding(root/name,binding);return 'OK'
                    except FileExistsError:return 'COLLISION'
                with concurrent.futures.ThreadPoolExecutor(2) as pool:answers=list(pool.map(prepare,names))
                self.assertEqual(answers.count('OK'),1 if names[0]==names[1] else 2)
    def test_target_controls_empty_duplicates_long_reject(self):
        from types import SimpleNamespace
        for value in ('','has space','tab\tID','line\nID','cr\rID','日本語','@header','x'*129):
            with self.subTest(value=value),self.assertRaises(ValueError):owned._validate_targets([SimpleNamespace(target_id=value,target_name='Name')])
        with self.assertRaises(ValueError):owned._validate_targets([SimpleNamespace(target_id='ID',target_name='A'),SimpleNamespace(target_id='ID',target_name='B')])

class CanonicalIdtTests(unittest.TestCase):
    def data(self,value):return '>Name|candidate='+value+'|P1\nACGT\n>Name|candidate='+value+'|P2\nTGCA\n'
    def test_canonical_roundtrip_distinct_ids(self):
        values=['a|b','a%7Cb','a%b','日本語','rank=2','long'+'x'*100]
        parsed=[parse_split_probe_fasta(self.data(escape(x)),source_fasta='fixture',header_contract=HEADER_CONTRACT)[0].candidate_id for x in values]
        self.assertEqual(parsed,values);self.assertEqual(len(set(parsed)),len(values))
    def test_historical_percent_tokens_do_not_decode(self):
        self.assertEqual(parse_split_probe_fasta(self.data('a%7Cb'),source_fasta='historical')[0].candidate_id,'a%7Cb')
    def test_noncanonical_and_controls_refuse(self):
        for value in ('a%7cb','a%2Fb','a%','a%0Ab'):
            with self.subTest(value=value),self.assertRaises(IdtPlateContractError):parse_split_probe_fasta(self.data(value),source_fasta='fixture',header_contract=HEADER_CONTRACT)
