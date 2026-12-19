from dataclasses import replace
from pathlib import Path
import errno, itertools, os, sqlite3, subprocess, sys, tempfile, unittest
from unittest.mock import patch
import probe_plate_layout.history as h
from probe_plate_layout.exporting import export_snapshot_bundle, verify_snapshot_bundle
from probe_plate_layout.history import HistoryStore
from probe_plate_layout.models import ContractError, ExportPlan, PlacementPolicy, SourceOptions, NamingPolicy
from probe_plate_layout.placement import build_plan
from .helpers import source

class SnapshotIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.a=source(self.root,['A']*13+['B']*2,'a.fa',reverse=True);self.b=source(self.root,['A']*33,'b.fa');self.plan=build_plan([self.a,self.b]);self.store=HistoryStore(self.root/'history.db')
    def reject(self,plan):
        with self.assertRaises(ContractError):self.store.save_layout(plan)
        with sqlite3.connect(self.store.path) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM layouts').fetchone()[0],0);self.assertEqual(con.execute('SELECT count(*) FROM exports').fetchone()[0],0)
        with self.assertRaises(ContractError):export_snapshot_bundle(self.root/'invalid',ExportPlan(plan,('csv',)))
        self.assertFalse((self.root/'invalid').exists())
        with self.assertRaises(ContractError):verify_snapshot_bundle(self.root/'absent',ExportPlan(plan,('csv',)))
    def test_eight_modes_sparse_spanning_overrides_no_recompute(self):
        for n,mode in enumerate(itertools.product(('Horizontal','Vertical'),('Continuous','Target-separated'),('Allow','Disallow'))):
            p=build_plan([self.a,self.b],PlacementPolicy(*mode));ident,_=self.store.save_layout(p)
            with patch('probe_plate_layout.placement.build_plan',side_effect=AssertionError('recomputed')):
                self.assertEqual(self.store.get_layout(ident)['layout'].assignments,p.assignments);event,_=self.store.export_saved_layout(ident,self.root/str(n),('csv',));self.assertTrue(self.store.verify_export(event))
        p=build_plan([self.a,self.b],PlacementPolicy('Vertical','Target-separated','Allow'),overrides=(SourceOptions(self.b.instance_id,'Disallow',NamingPolicy(preserve_original=False,prefix='X_')),));self.store.save_layout(p)
    def test_invalid_geometry_cross_plate_canonicality(self):
        for kw in ({'well':'H12'},{'plate':'Plate_02'},{'well':'B01'},{'plate':'Plate_00'},{'plate':'Plate_001'},{'well':'A13'}):
            with self.subTest(kw=kw):
                a=list(self.plan.assignments);a[1]=replace(a[1],**kw);self.reject(replace(self.plan,assignments=tuple(a)))
    def test_duplicate_output_names_within_and_across_sources(self):
        for i in (1,len(self.a.records)):
            a=list(self.plan.assignments);a[i]=replace(a[i],output_name=a[0].output_name);self.reject(replace(self.plan,assignments=tuple(a)))
        # Canonical individual names collide across independently identified files.
        b=source(self.root,['A']*13+['B']*2,'duplicate.fa',prefix='a.fa',reverse=True)
        from probe_plate_layout.snapshot_validation import validate_snapshot
        a=self.plan.assignments[:len(self.a.records)]
        # Use the independently generated second-source slots, preserving its geometry.
        named=build_plan([self.a,b],naming=NamingPolicy(preserve_original=False,prefix='N_'),overrides=(SourceOptions(b.instance_id,naming=NamingPolicy(preserve_original=False,prefix='Other_')),))
        items=tuple(replace(x,output_name=x.output_name.replace('Other_','N_',1)) for x in named.assignments)
        self.reject(replace(named,overrides=(),assignments=items))
    def test_identity_arm_order_counts_settings_backfill(self):
        a=self.plan.assignments;plans=[replace(self.plan,assignments=a[:-1]),replace(self.plan,assignments=a+(a[0],)),replace(self.plan,assignments=(a[1],a[0])+a[2:])]
        for kw in ({'source_id':'unknown'},{'side':'P2' if a[1].side == 'P1' else 'P1'},{'sequence':'ACGT'},{'target':'other'},{'candidate':'other'},{'well':a[0].well},{'output_name':'different'}):
            items=list(a);items[1]=replace(items[1],**kw);plans.append(replace(self.plan,assignments=tuple(items)))
        plans += [replace(self.plan,policy=PlacementPolicy('invalid')),replace(self.plan,overrides=(SourceOptions('missing'),)),replace(self.plan,sources=(self.a,self.a)),replace(self.plan,sources=(replace(self.a,sha256='0'*64),self.b))]
        for p in plans:
            with self.subTest(assignments=len(p.assignments)):self.reject(p)
    def test_pre_fix_historical_row_rejected_without_repair_or_event(self):
        items=list(self.plan.assignments);items[1]=replace(items[1],plate='Plate_99',well='H12')
        # Fixture models legacy API admission; no SQL hashes or triggers are rewritten.
        with patch.object(h,'_validate_layout_snapshot',return_value=None):ident,_=self.store.save_layout(replace(self.plan,assignments=tuple(items)))
        before=self.store.path.read_bytes()
        with self.assertRaises(ContractError):self.store.get_layout(ident)
        with self.assertRaises(ContractError):self.store.export_saved_layout(ident,self.root/'bad-history')
        self.assertEqual(self.store.path.read_bytes(),before)
        with sqlite3.connect(self.store.path) as con:self.assertEqual(con.execute('SELECT count(*) FROM exports').fetchone()[0],0)

class BackupPublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.store=HistoryStore(self.root/'history.db');self.dest=self.root/'backup.db'
    def clean(self):self.assertEqual(list(self.root.glob('.ppld-history-backup-*')),[])
    def test_live_wal_integrity_restore(self):
        c=sqlite3.connect(self.store.path);self.addCleanup(c.close);c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA wal_autocheckpoint=0');c.execute("INSERT INTO history_audit(entity_type,entity_id,action,occurred_at,details_json) VALUES ('DATABASE','wal','COMPACT','now','{}')");c.commit();self.store.backup(self.dest)
        with sqlite3.connect(self.dest) as target:self.assertEqual(target.execute('PRAGMA integrity_check').fetchone()[0],'ok');self.assertEqual(target.execute('SELECT entity_id FROM history_audit').fetchone()[0],'wal')
        self.assertEqual(HistoryStore(self.dest).schema_version,2);self.clean()
    def test_existing_file_symlink_directory_reserved_companions(self):
        actor=self.root/'actor';actor.write_bytes(b'actor')
        for kind in ('file','symlink','directory','dangling'):
            p=self.root/kind
            if kind=='file':p.write_bytes(b'actor')
            elif kind=='directory':p.mkdir()
            else:p.symlink_to(actor if kind=='symlink' else self.root/'missing')
            with self.assertRaises(ContractError):self.store.backup(p)
            self.assertEqual(actor.read_bytes(),b'actor')
        for p in (self.store.path,Path(str(self.store.path)+'-wal'),Path(str(self.store.path)+'-shm')):
            with self.assertRaises(ContractError):self.store.backup(p)
        self.clean()
    def test_concurrent_actor_preserved_and_db_unchanged(self):
        original=os.link
        def collide(src,dst,**kw):Path(dst).write_bytes(b'concurrent actor');return original(src,dst,**kw)
        before=self.store.path.read_bytes()
        with patch.object(h.os,'link',side_effect=collide):
            with self.assertRaises(ContractError):self.store.backup(self.dest)
        self.assertEqual(self.dest.read_bytes(),b'concurrent actor');self.assertEqual(self.store.path.read_bytes(),before);self.clean()
    def test_unsupported_cross_device_permissions_fsync_fail_closed(self):
        for error in (errno.EXDEV,errno.EOPNOTSUPP,errno.EACCES):
            with self.subTest(error=error),patch.object(h.os,'link',side_effect=OSError(error,'injected')):
                with self.assertRaises(ContractError):self.store.backup(self.dest)
            self.assertFalse(self.dest.exists());self.clean()
        with patch.object(h.os,'fsync',side_effect=OSError('injected fsync')):
            with self.assertRaises(ContractError):self.store.backup(self.dest)
        self.assertFalse(self.dest.exists());self.clean()
    def test_two_real_processes_at_most_one_publication(self):
        code="""import sys,time,os
from pathlib import Path
from probe_plate_layout.history import HistoryStore
from probe_plate_layout.models import ContractError
import probe_plate_layout.history as h
st=HistoryStore(sys.argv[1]);link=os.link
def publish(src,dst,**kw):
 Path(sys.argv[3]+sys.argv[4]).write_text('ready')
 deadline=time.monotonic()+10
 while len(list(Path(sys.argv[3]).parent.glob('ready-*')))<2:
  if time.monotonic()>deadline:raise RuntimeError('barrier timeout')
  time.sleep(.01)
 return link(src,dst,**kw)
h.os.link=publish
try:st.backup(sys.argv[2])
except ContractError:sys.exit(23)
"""
        env=dict(os.environ,PYTHONPATH=str(Path(h.__file__).parents[1]),PYTHONDONTWRITEBYTECODE='1');ps=[subprocess.Popen([sys.executable,'-B','-c',code,str(self.store.path),str(self.dest),str(self.root/'ready-'),str(i)],env=env) for i in range(2)];self.assertEqual(sorted(p.wait(timeout=20) for p in ps),[0,23]);self.assertEqual(HistoryStore(self.dest).schema_version,2);self.clean()
    def test_real_crash_before_publication(self):
        code="import os,sys;from probe_plate_layout.history import HistoryStore;import probe_plate_layout.history as h;h.os.link=lambda *a,**k:os._exit(71);HistoryStore(sys.argv[1]).backup(sys.argv[2])";env=dict(os.environ,PYTHONPATH=str(Path(h.__file__).parents[1]),PYTHONDONTWRITEBYTECODE='1');p=subprocess.run([sys.executable,'-B','-c',code,str(self.store.path),str(self.dest)],env=env,timeout=10);self.assertEqual(p.returncode,71);self.assertFalse(self.dest.exists());stages=list(self.root.glob('.ppld-history-backup-*'));self.assertEqual(len(stages),1)
        with sqlite3.connect(stages[0]) as c:self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_staging_permission_failure_is_controlled(self):
        with patch.object(h.tempfile,'mkstemp',side_effect=PermissionError('injected denied')):
            with self.assertRaises(ContractError):self.store.backup(self.dest)
        self.assertFalse(self.dest.exists());self.clean()

    def test_concurrent_symlink_and_directory_preserved(self):
        actor=self.root/'actor';actor.write_bytes(b'actor')
        original=os.link
        for kind in ('symlink','directory'):
            dest=self.root/kind
            def collide(src,dst,**kw):
                if kind=='symlink':Path(dst).symlink_to(actor)
                else:Path(dst).mkdir()
                return original(src,dst,**kw)
            with patch.object(h.os,'link',side_effect=collide):
                with self.assertRaises(ContractError):self.store.backup(dest)
            self.assertTrue(dest.is_symlink() if kind=='symlink' else dest.is_dir());self.assertEqual(actor.read_bytes(),b'actor');self.clean()

    def test_wal_shm_failure_preservation_and_owned_cleanup(self):
        from .b07_support import run_backup_probe, assert_product_contract, PERMITTED
        result = run_backup_probe(self.root / 'f2-contract')
        assert_product_contract(self, result, PERMITTED)

    def test_unowned_replaced_stage_preserved(self):
        # Allocate the actor inode first: unlink/recreate could reuse the owned inode.
        actor = self.root / 'actor-stage'
        actor.write_bytes(b'external replacement')
        def replace_stage(src, dst, **kw):
            os.replace(actor, src)
            raise PermissionError('injected')
        with patch.object(h.os, 'link', side_effect=replace_stage):
            with self.assertRaises(ContractError):
                self.store.backup(self.dest)
        stages = list(self.root.glob('.ppld-history-backup-*'))
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0].read_bytes(), b'external replacement')
        self.assertFalse(self.dest.exists())
