from __future__ import annotations
import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from split_probe_designer.jobs import annotation_integrity as a,structure_selection as s

class AnnotationTests(unittest.TestCase):
    def test_typed_finite_recursive_equality(self):
        for value in (None,True,'1',float('nan'),float('inf'),-1,101):
            with self.subTest(value=value),self.assertRaises(s.StructureSelectionError):a.equal(value,50.,'score')
        with self.assertRaises(s.StructureSelectionError):a.equal({'x':True},{'x':1},'weights')
        a.equal(50,50.,'score');a.equal(None,None,'not evaluated')
    def row(self):
        return dict(candidate_id='C',target_id='T',target_name='Target',rank_index=1,tile_start_1based=1,tile_end_1based=52,primer3_penalty=4.,left_probe_seq='A'*25,right_probe_seq='C'*25,left_augmented_seq='GGTACGCGAAA'+'A'*25,right_augmented_seq='C'*25+'AAAGGTAGGTGTAA')
    def settings(self):
        return dict(include_target=True,include_candidate_id=True,include_rank=True,include_tile=True,include_penalty=True,include_adapter=True,scope='all')
    def test_header_independent_literal_oracle(self):
        self.assertEqual(a.expected_header(self.row(),self.settings(),dict(selected_adaptor_pair_name='ISHpalette A161'),'P1',a.HEADER_CONTRACT),'>Target|rank=1|candidate=C|tile=1-52|penalty=4.0|adapter=ISHpalette A161|P1')
    def test_lossless_reserved_unicode_and_control_names(self):
        for value in ('a|b','a%7Cb','日本語','a\nb','a\rb','rank=2','name with spaces'):
            self.assertEqual(a.unescape(a.escape(value)),value)
            row=self.row();row['target_name']=value
            head=a.expected_header(row,self.settings(),{},'P2',a.HEADER_CONTRACT)
            self.assertEqual(head.split('|')[0][1:],a.escape(value.strip()))
    def test_legacy_ordinary_bytes_and_ambiguous_rejection(self):
        self.assertEqual(a.expected_header(self.row(),self.settings(),{},'P1'),a.expected_header(self.row(),self.settings(),{},'P1',a.HEADER_CONTRACT))
        row=self.row();row['target_name']='a|b'
        with self.assertRaises(s.StructureSelectionError):a.expected_header(row,self.settings(),{},'P1')
    def test_authorized_normalization_and_prefix(self):
        settings=self.settings();settings.update(use_normalized_target_name=True,normalized_target_name='Alias',prefix='p|')
        self.assertTrue(a.expected_header(self.row(),settings,{},'P1',a.HEADER_CONTRACT).startswith('>p%7CAlias|'))
    def test_selected_annotations(self):
        row=dict(target_id='T',eligible_for_ranking=1,score_contract_version='weighted_score_v1',selection_score=42.,primer3_penalty=4.)
        a.selected_rows([row],[row])
        for key,value in [('eligible_for_ranking',0),('score_contract_version','FORGED'),('target_id','X'),('primer3_penalty',5.)]:
            changed={**row,key:value}
            with self.assertRaises(s.StructureSelectionError):a.selected_rows([changed],[row])
    def database(self):
        conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row
        conn.execute('CREATE TABLE candidate_primer3_eval(candidate_id,target_id,primer3_penalty,left_probe_seq,right_probe_seq,left_augmented_seq,right_augmented_seq)')
        row=self.row();conn.execute('INSERT INTO candidate_primer3_eval VALUES(?,?,?,?,?,?,?)',tuple(row[k] for k in ('candidate_id','target_id','primer3_penalty','left_probe_seq','right_probe_seq','left_augmented_seq','right_augmented_seq')))
        conn.execute('CREATE TABLE display_candidate_subset(candidate_id,rank_index,tile_start_1based,tile_end_1based)');conn.execute("INSERT INTO display_candidate_subset VALUES('C',1,1,52)")
        conn.execute('CREATE TABLE target_input(target_id,target_name)');conn.execute("INSERT INTO target_input VALUES('T','Target')");return conn
    def test_native_pair_metadata_separate_from_checksum(self):
        conn=self.database();row=self.row();settings=self.settings()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run_context.json').write_text('{}')
            text=''.join(a.expected_header(row,settings,{},arm,a.HEADER_CONTRACT)+'\n'+row[key]+'\n' for arm,key in [('P1','left_augmented_seq'),('P2','right_augmented_seq')])
            a.native_bytes(root,conn,text.encode(),['C'],settings,a.HEADER_CONTRACT)
            for original,forged in [('Target','FALSE'),('rank=1','rank=999'),('tile=1-52','tile=2-53'),('candidate=C','candidate=X'),('|P1','|P2'),('adapter=Unknown','adapter=OTHER'),('GGTACGCGAAA','GGTACGCGAA')]:
                with self.subTest(forged=forged),self.assertRaises(s.StructureSelectionError):a.native_bytes(root,conn,text.replace(original,forged,1).encode(),['C'],settings,a.HEADER_CONTRACT)
            for ids in ([],['C','C'],['OTHER']):
                with self.assertRaises(s.StructureSelectionError):a.native_bytes(root,conn,text.encode(),ids,settings,a.HEADER_CONTRACT)
            # Internally consistent header pair still contradicts authority.
            with self.assertRaises(s.StructureSelectionError):a.native_bytes(root,conn,text.replace('tile=1-52','tile=9001-9052').encode(),['C'],settings,a.HEADER_CONTRACT)
        conn.close()
    def test_export_header_adapter_option_does_not_change_full_oligo_body(self):
        row=self.row();row.update(final_rank_display='1',p1_display_full=row['left_augmented_seq'],p2_display_full=row['right_augmented_seq'])
        settings=self.settings();settings['include_adapter']=False
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);sqlite3.connect(root/'run_db.sqlite3').close()
            proof={'run_status':'completed','scientific_database':'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'}
            with patch('split_probe_designer.provenance.verify_run',return_value=proof), patch.object(a,'authority',return_value={'C':self.row()}):
                s.validate_export_rows(root,[row],settings)
            (root/'run_context.json').write_text('{}')
            text=''.join(a.expected_header(row,settings,{},arm,a.HEADER_CONTRACT)+'\n'+row[key]+'\n' for arm,key in [('P1','left_augmented_seq'),('P2','right_augmented_seq')])
            conn=self.database()
            try:
                a.native_bytes(root,conn,text.encode(),['C'],settings,a.HEADER_CONTRACT)
            finally:
                conn.close()
