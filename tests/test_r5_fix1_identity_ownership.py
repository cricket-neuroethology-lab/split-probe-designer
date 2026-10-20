from __future__ import annotations
import copy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from split_probe_designer.jobs import scientific_identity as identity
from split_probe_designer.jobs.structure_selection import StructureSelectionError
from split_probe_designer.process_ownership import run_owned,terminate_tree

def context():
    assets=[]
    for i,(side,seq) in enumerate(zip(('5p','3p'),identity.FRAGMENTS)):
        assets.append(dict(asset_id='asset'+str(i),asset_kind='adaptor_'+side,raw_sequence=seq,
             normalized_sequence=seq.upper(),spacer_seq='AA',spacer_start_1based=(10,1)[i],
             spacer_end_1based=(11,2)[i],validation_status='valid',is_enabled=1))
    return dict(run_id='r',design_defaults_snapshot=dict(primer3=dict(identity.APPROVED)),
        selected_adaptor_pair_id='ISHpalette_A161',adaptor_5p_id='asset0',adaptor_3p_id='asset1',
        adaptor_records=[dict(asset_id='asset'+str(i),probe_side=side,sequence=identity.FRAGMENTS[i])
                         for i,side in enumerate(('5p','3p'))],selected_sequence_assets=assets)

class IdentityTests(unittest.TestCase):
    def test_malformed_context_and_snapshot(self):
        from split_probe_designer.jobs.structure_selection import enabled
        for value in (None,[],{'design_defaults_snapshot':None},{'design_defaults_snapshot':[]}):
            with self.assertRaises(StructureSelectionError):enabled(value)
        for value in (None,[],{'design_defaults_snapshot':None}):
            with self.assertRaises(StructureSelectionError):identity.context_identity(value,'r')
    def test_positive_author_contract(self):
        self.assertEqual(identity.context_identity(context(),'r')['fragments'],list(identity.FRAGMENTS))
    def test_all_chemistry_fields_tamper_missing_wrong_type(self):
        for key in identity.APPROVED:
            for x in (None,True,'50',float('nan'),float('inf'),500):
                v=context();v['design_defaults_snapshot']['primer3'][key]=x
                with self.subTest(key=key,x=x),self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
            v=context();del v['design_defaults_snapshot']['primer3'][key]
            with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
    def test_integer_chemistry_enums(self):
        for key in ('tm_formula','salt_corrections'):
            v=context();v['design_defaults_snapshot']['primer3'][key]=1.0
            with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
    def test_user_selected_tm_ranges_are_qualified(self):
        for values in ((58.0,60.0,64.0),(61.5,64.0,66.5),(50.0,55.0,70.0),(0.0,0.0,120.0)):
            v=context()
            v['design_defaults_snapshot']['primer3'].update(zip(('tm_min','tm_pref','tm_max'),values))
            self.assertEqual(identity.context_identity(v,'r')['primer3']['tm_pref'],values[1])
        for values in ((61.0,60.0,64.0),(58.0,65.0,64.0),(-0.1,60.0,64.0),(58.0,60.0,120.1)):
            v=context()
            v['design_defaults_snapshot']['primer3'].update(zip(('tm_min','tm_pref','tm_max'),values))
            with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
    def test_pair_id_and_cross_run(self):
        for key,value in [('run_id','wrong'),('run_id',''),('run_id',True),('selected_adaptor_pair_id','OTHER'),('adaptor_5p_id','asset1')]:
            v=context();v[key]=value
            with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
    def test_asset_sequence_orientation_spacer_and_deletion(self):
        for key,value in [('raw_sequence','AA'),('normalized_sequence','AA'),('spacer_start_1based',1),('is_enabled',True),('asset_kind','adaptor_3p')]:
            v=context();v['selected_sequence_assets'][0][key]=value
            with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
        v=context();v['adaptor_records'].reverse()
        with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
        v=context();v['selected_sequence_assets'].pop()
        with self.assertRaises(StructureSelectionError):identity.context_identity(v,'r')
    def test_duplicate_unterminated_raw_input(self):
        for s in ('A=1\nA=2\n=\n','A=1\n'):
            with self.assertRaises(StructureSelectionError):list(identity.boulder_records(s))
        self.assertEqual(list(identity.boulder_records('A=1\n=\n')),[dict(A='1')])

@unittest.skipUnless(sys.platform=='linux','Linux pidfd ownership')
class OwnershipTests(unittest.TestCase):
    def state(self,pid):
        p=Path('/proc')/str(pid)/'stat'
        return p.read_text().rsplit(')',1)[1].split()[0] if p.exists() else 'MISSING'
    def fixture(self,d):
        pidfile=Path(d)/'child.pid'
        child="import os,signal,time;from pathlib import Path;os.setsid();signal.signal(signal.SIGTERM,signal.SIG_IGN);Path("+repr(str(pidfile))+").write_text(str(os.getpid()));time.sleep(60)"
        parent="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',"+repr(child)+"]);time.sleep(60)"
        return pidfile,parent
    def test_result_stdout_stdin_and_check_failure(self):
        x=run_owned([sys.executable,'-c','import sys;print(sys.stdin.read().strip())'],input='hello',text=True,capture_output=True,check=True)
        self.assertEqual(x.stdout,'hello\n')
        with self.assertRaises(subprocess.CalledProcessError):
            run_owned([sys.executable,'-c','raise SystemExit(7)'],check=True)
    def test_native_signal_returncode_preserved(self):
        command=[sys.executable,'-c','import os,signal;os.kill(os.getpid(),signal.SIGTERM)']
        result=run_owned(command,capture_output=True,text=True)
        self.assertEqual(result.returncode,-signal.SIGTERM)
        self.assertEqual(result.args,command)
    def test_timeout_nested_detached_term_ignoring_child(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile,parent=self.fixture(d)
            with self.assertRaises(subprocess.TimeoutExpired):run_owned([sys.executable,'-c',parent],timeout=.8,capture_output=True,text=True)
            self.assertIn(self.state(int(pidfile.read_text())),('Z','X','MISSING'))
    def test_concurrent_cancel_and_unrelated_process_preserved(self):
        other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        try:
            def one(_):
                with tempfile.TemporaryDirectory() as d:
                    pidfile,parent=self.fixture(d)
                    p=subprocess.Popen([sys.executable,'-c',parent],start_new_session=True)
                    deadline=time.monotonic()+5
                    while not pidfile.exists() and time.monotonic()<deadline:time.sleep(.01)
                    self.assertTrue(pidfile.exists())
                    result=terminate_tree(p.pid,grace_seconds=.1);p.wait(timeout=2)
                    self.assertEqual(result['survivors'],[])
                    self.assertIn(self.state(int(pidfile.read_text())),('Z','X','MISSING'))
                    self.assertEqual(terminate_tree(p.pid)['survivors'],[])
            with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(one,range(2)))
            self.assertIsNone(other.poll())
        finally:other.terminate();other.wait()
    def test_parent_sigkill_guard_reaps_nested_tool(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile,parent=self.fixture(d)
            # Actual tool supervisor is exercised when the worker is killed.
            code="from split_probe_designer.process_ownership import run_owned;import sys;run_owned([sys.executable,'-c',"+repr(parent)+"])"
            worker=subprocess.Popen([sys.executable,'-c',code],start_new_session=True)
            deadline=time.monotonic()+5
            while not pidfile.exists() and time.monotonic()<deadline:time.sleep(.01)
            self.assertTrue(pidfile.exists());pid=int(pidfile.read_text())
            worker.kill();worker.wait(timeout=2)
            deadline=time.monotonic()+4
            while self.state(pid) not in ('Z','X','MISSING') and time.monotonic()<deadline:time.sleep(.02)
            self.assertIn(self.state(pid),('Z','X','MISSING'))
    def test_normal_wrapper_exit_reaps_detached_grandchild(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile,parent=self.fixture(d)
            parent=parent.rsplit("time.sleep(60)",1)[0]+"time.sleep(.2)"
            result=run_owned([sys.executable,'-c',parent],capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,0)
            self.assertEqual(self.state(int(pidfile.read_text())),'MISSING')
    def test_worker_owner_exit_cleans_tool_and_marks_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);pidfile,parent=self.fixture(d)
            worker_code=("from pathlib import Path;import sys;"
                "from split_probe_designer.process_ownership import install_worker_signal_handlers;"
                "from split_probe_designer.provenance import run_recorded,TOOL_CAPTURE_ROOT;"
                "install_worker_signal_handlers();TOOL_CAPTURE_ROOT.set(Path("+repr(d)+"));"
                "run_recorded([sys.executable,'-c',"+repr(parent)+"])")
            controller_code="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',"+repr(worker_code)+"]);time.sleep(60)"
            with (root/'controller.log').open('w') as log:
                controller=subprocess.Popen([sys.executable,'-c',controller_code],start_new_session=True,stdout=log,stderr=log)
                deadline=time.monotonic()+5
                while not pidfile.exists() and time.monotonic()<deadline:time.sleep(.01)
                self.assertTrue(pidfile.exists());pid=int(pidfile.read_text())
                controller.kill();controller.wait(timeout=2)
                deadline=time.monotonic()+5
                while self.state(pid) not in ('Z','X','MISSING') and time.monotonic()<deadline:time.sleep(.02)
                self.assertIn(self.state(pid),('Z','X','MISSING'))
                deadline=time.monotonic()+2
                while json.loads((root/'tool_invocations.json').read_text())['calls'][-1]['status']=='STARTED' and time.monotonic()<deadline:time.sleep(.02)
                self.assertEqual(json.loads((root/'tool_invocations.json').read_text())['calls'][-1]['status'],'FAILED')
    def test_recycled_identity_is_not_signalled(self):
        from split_probe_designer.process_ownership import _stat
        p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        try:
            record=_stat(p.pid)
            result=terminate_tree(p.pid,expected_start=record['start']+1)
            self.assertEqual(result['status'],'IDENTITY_CHANGED_NO_SIGNAL')
            self.assertIsNone(p.poll())
        finally:p.terminate();p.wait()
    def test_missing_executable_preserves_oserror(self):
        with self.assertRaises(FileNotFoundError):run_owned(['/definitely/missing/FIX1_TOOL'])
    def test_no_signal_self_invalid_pid(self):
        for pid in (0,1,os.getpid()):
            self.assertEqual(terminate_tree(pid)['survivors'],[])
