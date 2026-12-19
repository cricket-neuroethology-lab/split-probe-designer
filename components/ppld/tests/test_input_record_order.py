"""Owner's 2026-10-18 input-order contract; real disposable history/export oracles."""
import csv,hashlib,json,os,sqlite3,tempfile,unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from probe_plate_layout.fasta import load_source
from probe_plate_layout.models import ContractError,ExportPlan,PlacementPolicy,NamingPolicy,SourceOptions
from probe_plate_layout.placement import build_plan,validate_geometry
from probe_plate_layout.history import HistoryStore,_layout_from_payload,snapshot_payload
from probe_plate_layout.exporting import verify_snapshot_bundle

class InputRecordOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='ppld-order-');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.store=HistoryStore(self.root/'history.sqlite3')
    def source(self,rows,name='input.fa'):
        f=self.root/name
        f.write_text(''.join('>'+target+'|candidate='+candidate+'|'+side+'\n'+('aaCG'if side=='P1'else'TTgg')+'\n'for target,candidate,side in rows),encoding='utf-8')
        return load_source(f,name)
    def pairs(self,target,count,reverse=False,prefix='C'):
        return [(target,prefix+str(i),side)for i in range(count)for side in (('P2','P1')if reverse else('P1','P2'))]
    def exact(self,plan,sources):
        expected=[(s.instance_id,r.ordinal,r.original_name,r.sequence)for s in sources for r in s.records]
        self.assertEqual([(a.source_id,a.record_ordinal,a.original_name,a.sequence)for a in plan.assignments],expected);validate_geometry(plan)
    def case(self,ident,sources,plan,export=None):
        directory=os.environ.get('PPLD_ORDER_CASES')
        if not directory:return
        Path(directory).mkdir(parents=True,exist_ok=True)
        if export is None:
            _, folder = self.store.export_current(self.root / ('case_' + ident), ExportPlan(plan, ('csv',)))
            export = {}
            for plate in dict.fromkeys(a.plate for a in plan.assignments):
                with (folder / (plate + '.csv')).open(newline='',encoding='utf-8') as handle:
                    rows = list(csv.reader(handle))
                wanted = [[a.plate,a.well,a.output_name,a.sequence] for a in plan.assignments if a.plate == plate]
                self.assertEqual(rows, [['Plate','Well','Name','Sequence']] + wanted)
                export[plate] = rows[1:]
        data=dict(case=ident,input_order=[dict(source=s.instance_id,ordinal=r.ordinal,target=r.target,candidate=r.candidate,side=r.side,sequence=r.sequence)for s in sources for r in s.records],gene_blocks=[dict(source=s.instance_id,blocks=[dict(target=b.target,candidates=[x.candidate for x in b.pairs])for b in s.runs])for s in sources],mode=plan.policy.__dict__,assignments=[a.__dict__ for a in plan.assignments],export_order=export,expected='Exact input order, unchanged sequences/names, existing pair geometry, no backward new pair-slot allocation',actual='PASS')
        (Path(directory)/(ident+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2))
    def test_R01_P1_before_P2(self):
        s=self.source(self.pairs('A',3));p=build_plan([s],PlacementPolicy(allocation='Continuous'));self.exact(p,[s]);self.case('C01',[s],p)
    def test_R02_P2_before_P1(self):
        s=self.source(self.pairs('A',3,True));p=build_plan([s],PlacementPolicy(allocation='Continuous'));self.exact(p,[s]);self.assertEqual([a.side for a in p.assignments[:2]],['P2','P1']);self.assertEqual([a.well for a in p.assignments[:2]],['B1','A1']);self.case('C05',[s],p)
    def test_R03_mixed_role_order(self):
        s=self.source(self.pairs('A',2)+self.pairs('A',2,True,'X'));self.exact(build_plan([s]),[s])
    def test_R04_multiple_genes_share_plate(self):
        s=self.source(self.pairs('A',2,True)+self.pairs('B',2,False,'B'));p=build_plan([s],PlacementPolicy(allocation='Continuous'));self.exact(p,[s]);self.assertEqual({a.plate for a in p.assignments},{'Plate_01'});self.assertEqual([a.target for a in p.assignments],['A']*4+['B']*4);self.case('C03',[s],p)
    def test_R05_multiple_FASTAs(self):
        b=self.source(self.pairs('B',2,True),'z.fa');a=self.source(self.pairs('A',2),'a.fa');self.exact(build_plan([b,a]),[b,a])
    def test_R06_same_gene_different_FASTAs(self):
        a=self.source(self.pairs('Same',2,True),'a.fa');b=self.source(self.pairs('Same',2,False,'B'),'b.fa');p=build_plan([a,b],PlacementPolicy(allocation='Continuous'));self.exact(p,[a,b]);self.assertEqual([x.source_id for x in p.assignments],[a.instance_id]*4+[b.instance_id]*4);self.case('C06',[a,b],p)
    def reject(self,rows):
        with self.assertRaises(ContractError):self.source(rows)
    def test_R07_missing_P1(self):self.reject([('A','C','P2')])
    def test_R08_missing_P2(self):
        self.reject([('A','C','P1')]);d=os.environ.get('PPLD_ORDER_CASES')
        if d:
            Path(d).mkdir(parents=True,exist_ok=True);(Path(d)/'C07.json').write_text(json.dumps(dict(input_order=['A|C|P1'],gene_blocks=['A'],mode='Continuous',assignments=[],export_order=[],expected='Reject incomplete pair',actual='REJECTED_PASS')))
    def test_R09_duplicate_P1(self):self.reject([('A','C','P1'),('A','C','P1'),('A','C','P2')])
    def test_R10_duplicate_P2(self):self.reject([('A','C','P1'),('A','C','P2'),('A','C','P2')])
    def test_R11_plate_spanning(self):
        s=self.source(self.pairs('A',49,True));p=build_plan([s],PlacementPolicy(allocation='Continuous'));self.exact(p,[s]);self.assertEqual({a.plate for a in p.assignments},{'Plate_01','Plate_02'});self.case('C02',[s],p)
    def test_R12_no_backfill(self):
        sources=[self.source(self.pairs(t,n,True),t+'.fa')for t,n in [('A',40),('B',13),('C',1)]];p=build_plan(sources,PlacementPolicy('Horizontal','Continuous','Disallow'));self.exact(p,sources);self.assertEqual({a.plate for a in p.assignments if a.source_id!='A.fa'},{'Plate_02'});self.assertEqual([a.well for a in p.assignments if a.source_id=='C.fa'],['D2','C2']);self.case('C08',sources,p)
    def test_R13_continuous_gene_blocks_multiplate(self):
        s=self.source(self.pairs('A',35,True)+self.pairs('B',35,False,'B'));p=build_plan([s],PlacementPolicy(allocation='Continuous'));self.exact(p,[s]);self.assertEqual([a.target for a in p.assignments],['A']*70+['B']*70);self.case('C04',[s],p)
    def test_R14_export_row_order(self):
        s=self.source(self.pairs('A',3,True)+self.pairs('B',2,False,'B'));p=build_plan([s],PlacementPolicy(allocation='Continuous'));eid,folder=self.store.export_current(self.root/'export',ExportPlan(p));observed={}
        for plate in dict.fromkeys(a.plate for a in p.assignments):
            want=[[a.plate,a.well,a.output_name,a.sequence]for a in p.assignments if a.plate==plate]
            for suffix,delimiter in [('csv',','),('tsv','\t')]:
                with (folder/(plate+'.'+suffix)).open(newline='',encoding='utf-8')as f:rows=list(csv.reader(f,delimiter=delimiter))
                self.assertEqual(rows,[['Plate','Well','Name','Sequence']]+want);observed[suffix]=rows[1:]
            from openpyxl import load_workbook
            wb=load_workbook(folder/'probe_plates.xlsx',read_only=True,data_only=True)
            try:self.assertEqual([list(x)for x in wb[plate].values],[['Plate','Well','Name','Sequence']]+want)
            finally:wb.close()
        self.assertTrue(self.store.verify_export(eid));self.case('C11',[s],p,observed)
    def test_R15_manual_save_layout(self):
        s=self.source(self.pairs('A',3,True));p=build_plan([s]);lid,_=self.store.save_layout(p);self.assertEqual(self.store.search(),[]);self.assertEqual(self.store.get_layout(lid)['layout'].assignments,p.assignments)
        with sqlite3.connect(self.store.path)as con:self.assertEqual(con.execute('SELECT origin FROM layouts WHERE layout_id=?',(lid,)).fetchone()[0],'EXPLICIT');self.assertEqual(con.execute('SELECT count(*) FROM exports').fetchone()[0],0)
        self.case('C10',[s],p)
    def test_R16_success_export_history(self):
        s=self.source(self.pairs('A',2,True));p=build_plan([s]);eid,_=self.store.export_current(self.root/'success',ExportPlan(p,('csv',)));record=self.store.get(eid);self.assertEqual(record['state'],'COMPLETED');self.assertEqual(record['verification_status'],'VERIFIED');self.assertEqual(record['layout'].assignments,p.assignments)
    def test_R17_failed_export_history(self):
        s=self.source(self.pairs('A',2,True));p=build_plan([s])
        def fail(boundary):
            if boundary=='after_preparing':raise RuntimeError('injected')
        with self.assertRaises(RuntimeError):self.store.export_current(self.root/'failed',ExportPlan(p,('csv',)),fault=fail)
        self.assertEqual(self.store.search(),[]);self.assertEqual(self.store.search_layouts(),[]);self.assertFalse((self.root/'failed').exists())
    def test_R18_reload_and_determinism(self):
        s=self.source(self.pairs('A',3,True));p=build_plan([s]);self.assertEqual(p,build_plan([s]));self.case('C09',[s],p);lid,_=self.store.save_layout(p);Path(s.path).unlink();again=HistoryStore(self.store.path)
        with patch('probe_plate_layout.placement.build_plan',side_effect=AssertionError('recomputed')):
            self.assertEqual(again.get_layout(lid)['layout'].assignments,p.assignments);eid,_=again.export_saved_layout(lid,self.root/'reload');self.assertTrue(again.verify_export(eid))
    def test_R19_soft_delete(self):
        s=self.source(self.pairs('A',2));lid,_=self.store.save_layout(build_plan([s]));self.store.soft_delete('LAYOUT',lid);self.assertEqual(self.store.search_layouts(),[]);self.store.restore('LAYOUT',lid);self.assertEqual(len(self.store.search_layouts()),1)
    def test_R20_permanent_delete_dependencies(self):
        s=self.source(self.pairs('A',2));parent,_=self.store.save_layout(build_plan([s]));self.store.save_layout(build_plan([s],naming=NamingPolicy(preserve_original=False,prefix='child_')),parent_layout_id=parent);self.store.soft_delete('LAYOUT',parent)
        with self.assertRaises(ContractError):self.store.permanent_delete('LAYOUT',parent)
    def test_R21_Unicode(self):
        s=self.source(self.pairs('遺伝子α',2,True));p=build_plan([s],naming=NamingPolicy(preserve_original=False,prefix='種β_'));eid,folder=self.store.export_current(self.root/'出力α',ExportPlan(p,('csv',)));self.assertTrue(self.store.verify_export(eid));self.assertTrue(all(a.output_name.startswith('種β_遺伝子α')for a in p.assignments));self.case('C12',[s],p)
    def test_R22_SPD_QA32(self):
        root=Path(__file__).parent/'fixtures/record_order';sources=[load_source(f,f.stem)for f in sorted(root.glob('*.fa'))];self.assertEqual(len(sources),2)
        for orientation in ['Horizontal','Vertical']:
            p=build_plan(sources,PlacementPolicy(orientation,'Continuous','Allow'));self.exact(p,sources);eid,_=self.store.export_current(self.root/orientation,ExportPlan(p));self.assertTrue(self.store.verify_export(eid));self.assertEqual(len(p.assignments),16)
    def legacy_layout(self, key):
        # Exact layout row from a real F2-generated disposable fixture. No event
        # receipt/inode is forged or rebound when constructing this private DB.
        fixture=json.loads((Path(__file__).parent/'fixtures/record_order/legacy_f2_layouts.json').read_text())[key];row=fixture['layout']
        with sqlite3.connect(self.store.path) as con:
            columns=','.join(row);marks=','.join('?' for _ in row)
            con.execute('INSERT INTO layouts ('+columns+') VALUES ('+marks+')',tuple(row.values()))
            for table,records in fixture['indexes'].items():
                for record in records:
                    con.execute('INSERT INTO '+table+' ('+','.join(record)+') VALUES ('+','.join('?' for _ in record)+')',tuple(record.values()))
        return row['layout_id'],self.store.get_layout(row['layout_id'])['layout']
    def test_S01_F2_snapshot_and_reexport_compatibility(self):
        lid,layout=self.legacy_layout('p2first');self.assertEqual(layout.algorithm_version,'PPLD_PLACEMENT_V1');self.assertEqual([a.record_ordinal for a in layout.assignments],[1,0,2,3])
        eid,_=self.store.export_saved_layout(lid,self.root/'legacy_again');self.assertTrue(self.store.verify_export(eid));again,_=self.store.reexport(eid,self.root/'legacy_twice');self.assertTrue(self.store.verify_export(again));self.assertEqual(self.store.get(again)['layout'].assignments,layout.assignments)
        with self.assertRaises(ContractError):self.store.save_layout(layout)
    def test_S02_algorithm_and_ordinal_tamper_rejected(self):
        s=self.source(self.pairs('A',2,True));p=build_plan([s]);payload=snapshot_payload(p);payload['algorithm_version']='unknown'
        with self.assertRaises(ContractError):_layout_from_payload(payload)
        bad=replace(p,assignments=(p.assignments[1],p.assignments[0])+p.assignments[2:])
        with self.assertRaises(ContractError):self.store.save_layout(bad)
    def test_S03_same_gene_interleaved_pairs(self):
        s=self.source([('A','C1','P2'),('A','C2','P1'),('A','C1','P1'),('A','C2','P2')]);self.exact(build_plan([s]),[s])

    def test_S04_cross_gene_interleave_rejected_new_only(self):
        s=self.source([('A','C1','P1'),('B','C2','P1'),('A','C1','P2'),('B','C2','P2')])
        with self.assertRaisesRegex(ContractError,'crosses gene blocks'):build_plan([s])
        # Repeated gene labels with complete independent blocks remain valid.
        s=self.source(self.pairs('A',1)+self.pairs('B',1,True,'B')+self.pairs('A',1,True,'X'),'blocks.fa')
        self.exact(build_plan([s],PlacementPolicy(allocation='Continuous')),[s])

    def test_S05_cross_gene_F2_history_remains_readable(self):
        lid,layout=self.legacy_layout('crossgene');self.assertEqual([a.record_ordinal for a in layout.assignments],[0,2,1,3]);eid,_=self.store.export_saved_layout(lid,self.root/'cross_again');self.assertTrue(self.store.verify_export(eid));again,_=self.store.reexport(eid,self.root/'cross_twice');self.assertTrue(self.store.verify_export(again))
        current=replace(layout,algorithm_version='PPLD_PLACEMENT_INPUT_ORDER_V2',assignments=tuple(sorted(layout.assignments,key=lambda a:a.record_ordinal)))
        with self.assertRaisesRegex(ContractError,'crosses gene blocks'):self.store.save_layout(current)
