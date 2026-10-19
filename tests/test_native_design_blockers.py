"""Installed GUI boundaries: optional tools, tested form persistence, launch status."""
from __future__ import annotations
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication
from split_probe_designer.db.asset_db import initialize_asset_db, set_environment_config, get_environment_config
from split_probe_designer.external.tool_resolver import TOOL_NAMES, ToolTestResult
from split_probe_designer.ui import external_tools_widget as tools
from split_probe_designer.external import async_tool_worker as worker_module
from split_probe_designer.ui.tabs import run_setup_tab as setup


def result(name, available=True):
    return ToolTestResult(name, available, '/qualified/bin/'+name if available else '', 'qualified', 'success' if available else 'missing', 'test fixture')


class ExternalToolBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name)/'assets.sqlite3'
        initialize_asset_db(self.db)
        set_environment_config(self.db, resolution_mode='external_path', conda_executable_path='', conda_env_name='', env_python_path='', auto_detect_on_startup=0)
        self.path_patch = patch.object(tools.ExternalToolsWidget, '_resolve_asset_db_path', return_value=self.db)
        self.path_patch.start(); self.addCleanup(self.path_patch.stop)
        self.widget = tools.ExternalToolsWidget()
        self.addCleanup(self.widget.close)

    def probe_all(self, failed_required=None, optional_available=False):
        required = {n:result(n, n != failed_required) for n in TOOL_NAMES}
        optional = {'rnastructure':{n:result(n, optional_available) for n in ['Fold','efn2','bifold']}}
        with patch.object(worker_module,'test_tools_explicit_paths',return_value=required),patch.object(worker_module,'test_rna_tools',return_value=optional):
            self.widget.test_all_tools()
            deadline=time.monotonic()+3
            while self.widget._worker_thread is not None and time.monotonic()<deadline:
                self.app.processEvents(); time.sleep(0.005)
        self.assertIsNone(self.widget._worker_thread)
        self.widget.save_to_db()
        return get_environment_config(self.db)

    def test_optional_rnastructure_failure_does_not_block_required_tools(self):
        env = self.probe_all()
        self.assertEqual(env['last_test_status'],'success')
        self.assertIn('3 failed', env['last_test_message'])
        self.assertIn('rnastructure:Fold', json.loads(env['last_detected_tools_json']))

    def test_required_failure_still_blocks_even_if_optional_passes(self):
        env = self.probe_all(failed_required='bowtie2', optional_available=True)
        self.assertNotEqual(env['last_test_status'],'success')

    def test_unchanged_save_preserves_test_result_and_diagnostics(self):
        before=self.probe_all(); self.widget.save_to_db(); after=get_environment_config(self.db)
        for key in ['last_test_status','last_test_message','last_detected_tools_json']:
            self.assertEqual(after[key],before[key],key)

    def test_reloaded_profile_unchanged_save_preserves_test_result(self):
        before=self.probe_all(); self.widget.reload_from_db(); self.widget.save_to_db()
        self.assertEqual(get_environment_config(self.db)['last_test_status'],before['last_test_status'])

    def test_changed_required_path_invalidates_test_result(self):
        self.probe_all(); self.widget._tool_path_edits['bowtie2'].setText('/changed/bowtie2'); self.widget.save_to_db()
        self.assertNotEqual(get_environment_config(self.db)['last_test_status'],'success')

    def test_changed_environment_invalidates_test_result(self):
        self.probe_all(); self.widget.env_python_path_edit.setText('/changed/python'); self.widget.save_to_db()
        self.assertNotEqual(get_environment_config(self.db)['last_test_status'],'success')

    def test_changed_optional_configuration_requires_retest(self):
        self.probe_all(); self.widget._rna_conda_env_edits['rnastructure'].setText('changed'); self.widget.save_to_db()
        self.assertNotEqual(get_environment_config(self.db)['last_test_status'],'success')

    def test_save_without_test_never_invents_success(self):
        self.widget.save_to_db(); self.assertNotEqual(get_environment_config(self.db)['last_test_status'],'success')


class LaunchStatusBoundaryTests(unittest.TestCase):
    def fake(self, can_run=True, preflight_errors=None):
        statuses=[]
        tab=types.SimpleNamespace(_batch_active=False,_batch_current_target=None,_targets=[types.SimpleNamespace(target_id='T001')],_design_run_process=None,
            _update_stop_run_button_state=lambda:None,_refresh_target_table=lambda:None,
            _set_runtime_status_for_records=lambda records,status:statuses.append(status),
            _can_run_design=lambda:can_run,_runtime_context=lambda:types.SimpleNamespace(asset_db_path='asset.sqlite',history_db_path='history.sqlite'),
            _reload_adaptor_pair_selector=lambda:None,_selector_requirement_state=lambda:{},
            _collect_preflight_errors=lambda:preflight_errors or [],_format_preflight_error_message=lambda errors:'; '.join(errors),
            _set_summary_text=lambda *a:None,refresh_validation_summary=lambda:None,_poll_run_status=lambda:None)
        return tab,statuses

    def test_validation_refusal_never_marks_running(self):
        tab,statuses=self.fake(can_run=False)
        with patch.object(setup.QMessageBox,'warning') as warning:
            setup.RunSetupTab._run_design(tab)
        warning.assert_called_once();self.assertNotIn('running',statuses)

    def test_invalid_resource_refusal_never_marks_running(self):
        tab,statuses=self.fake(preflight_errors=['missing index'])
        with patch.object(setup.QMessageBox,'warning'):
            setup.RunSetupTab._run_design(tab)
        self.assertNotIn('running',statuses)

    def test_unqualified_source_refusal_never_marks_running(self):
        tab,statuses=self.fake()
        with patch.object(setup,'require_current_source_qualified',side_effect=RuntimeError('unqualified')),patch.object(setup.QMessageBox,'critical'):
            setup.RunSetupTab._run_design(tab)
        self.assertNotIn('running',statuses);self.assertIn('blocked',statuses)

    def test_batch_does_not_mark_running_before_worker_start(self):
        record=types.SimpleNamespace(target_id='T001',target_name='fixture')
        statuses=[]
        tab=types.SimpleNamespace(_batch_active=True,_batch_queue=[record],_batch_index=0,_batch_total=1,_batch_failures=[],
            _set_runtime_status_for_target_id=lambda target,status:statuses.append(status),_refresh_target_table=lambda:None,
            _set_summary_text=lambda *a:None,_run_design=lambda:True)
        setup.RunSetupTab._launch_next_batch_target(tab)
        self.assertNotIn('running',statuses)

    def test_actual_worker_started_marks_running(self):
        record=types.SimpleNamespace(target_id='T001');statuses=[]
        tab=types.SimpleNamespace(_batch_active=False,_targets=[record],_active_design_run_id='RUN',_active_design_output_dir='/own/run',
            _runtime_context=lambda:types.SimpleNamespace(history_db_path='history.sqlite',asset_db_path='asset.sqlite'),
            _set_runtime_status_for_records=lambda records,status:statuses.append(status),_refresh_target_table=lambda:None,
            _set_summary_text=lambda *a:None,refresh_validation_summary=lambda:None,_poll_run_status=lambda:None)
        with patch.object(setup,'update_run_execution_status'):
            setup.RunSetupTab._on_design_run_started(tab)
        self.assertEqual(statuses,['running'])



class SelectedEngineAndActualProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rnastructure_missing_environment_is_rejected_before_run(self):
        tab=types.SimpleNamespace(_design_run_defaults_snapshot=lambda:{'full_probe_qc_engine':'rnastructure'},
            _runtime_context=lambda:types.SimpleNamespace(asset_db_path='/QA/assets.sqlite'))
        with patch('split_probe_designer.full_probe_qc.rnastructure_adapter.resolve_execution_environment',side_effect=RuntimeError('DNA tables missing')):
            errors=setup.RunSetupTab._selected_engine_preflight_errors(tab)
        self.assertEqual(len(errors),1);self.assertIn('DNA tables missing',errors[0])

    def test_configured_rnastructure_reuses_existing_resolver(self):
        tab=types.SimpleNamespace(_design_run_defaults_snapshot=lambda:{'full_probe_qc_engine':'rnastructure'},
            _runtime_context=lambda:types.SimpleNamespace(asset_db_path='/QA/assets.sqlite'))
        with patch('split_probe_designer.full_probe_qc.rnastructure_adapter.resolve_execution_environment',return_value={'Fold':'qualified','efn2':'qualified','DATAPATH':{}}) as resolve:
            self.assertEqual(setup.RunSetupTab._selected_engine_preflight_errors(tab),[])
        resolve.assert_called_once_with({'asset_db_path':'/QA/assets.sqlite'})

    def test_viennarna_does_not_require_rnastructure(self):
        tab=types.SimpleNamespace(_design_run_defaults_snapshot=lambda:{'full_probe_qc_engine':'viennarna'})
        with patch('split_probe_designer.full_probe_qc.rnastructure_adapter.resolve_execution_environment') as resolve:
            self.assertEqual(setup.RunSetupTab._selected_engine_preflight_errors(tab),[])
        resolve.assert_not_called()

    def real_tab(self):
        from tests.test_p319_completion_notification import SingleRunCompletionPromptTests
        helper=SingleRunCompletionPromptTests();self.addCleanup(helper.doCleanups)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        tab,owner=helper._make_tab_with_run(tmp.name)
        return tab,owner,Path(tmp.name)

    def test_real_widget_gate_does_not_queue_rejected_targets(self):
        tab,owner,root=self.real_tab()
        with patch.object(tab,'_can_run_design',return_value=False),patch.object(setup.QMessageBox,'warning'):
            tab._run_checked_targets()
        self.assertFalse(tab._batch_active);self.assertEqual(tab._target_runtime_status_by_id,{})
        self.assertIsNone(tab._design_run_process)

    def test_mid_batch_refusal_is_blocked_and_preserves_completion_summary(self):
        from dataclasses import replace
        tab,owner,root=self.real_tab();record=tab._targets[0];pending=replace(record,target_id='T2')
        tab._targets.append(pending);tab._batch_active=True;tab._batch_queue=[record,pending]
        tab._batch_total=3;tab._batch_index=1;tab._batch_completed_run_ids=['PREVIOUS']
        with patch.object(tab,'_run_design',return_value=False):tab._launch_next_batch_target()
        self.assertFalse(tab._batch_active);self.assertEqual(tab._batch_queue,[])
        self.assertEqual(tab._target_runtime_status_by_id[record.target_id],'blocked')
        self.assertEqual(tab._target_runtime_status_by_id['T2'],'cancelled')
        self.assertIn('completed=1, failed=1, cancelled_remaining=1',tab.summary_label.toPlainText())

    def test_real_failed_to_start_finishes_history_and_clears_process(self):
        import sqlite3,time
        from PyQt5.QtTest import QTest
        tab,owner,root=self.real_tab();out=root/'RUN_A';out.mkdir(exist_ok=True)
        with patch.object(setup.sys,'executable',str(root/'missing-python')),patch.object(setup.QMessageBox,'critical'):
            tab._start_design_run_worker(run_id='RUN_A',output_dir=out)
            deadline=time.monotonic()+3
            while tab._design_run_process is not None and time.monotonic()<deadline:
                self.app.processEvents();QTest.qWait(5)
        self.assertIsNone(tab._design_run_process)
        with sqlite3.connect(owner.runtime_context.history_db_path) as con:
            status,notes=con.execute('SELECT run_status,notes FROM run WHERE run_id=?',('RUN_A',)).fetchone()
        self.assertEqual(status,'failed');self.assertIn('Worker failed to start',notes)
        self.assertEqual(tab._target_runtime_status_by_id[tab._targets[0].target_id],'failed')

    def test_late_error_from_different_process_is_ignored(self):
        tab=types.SimpleNamespace(_design_run_process=object(),_design_run_output_buffer=[])
        setup.RunSetupTab._on_design_run_error(tab,setup.QProcess.FailedToStart,object())
        self.assertEqual(tab._design_run_output_buffer,[])



class FreshValidationBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_return_to_run_setup_refreshes_validation(self):
        tab=types.SimpleNamespace(refresh_validation_summary=unittest.mock.Mock())
        setup.RunSetupTab.on_tab_activated(tab)
        tab.refresh_validation_summary.assert_called_once()

    def test_batch_start_rechecks_stale_failure_before_rejecting(self):
        state={'valid':False,'queued':False}
        tab=types.SimpleNamespace(_design_run_process=None,_can_run_design=lambda:state['valid'],
            refresh_validation_summary=lambda:state.update(valid=True),_checked_target_records=lambda:[],
            _run_design=lambda:self.fail('stale failure used'))
        with patch.object(setup.QMessageBox,'information')as info:setup.RunSetupTab._run_checked_targets(tab)
        info.assert_called_once();self.assertTrue(state['valid'])

    def test_batch_start_rechecks_stale_success_before_allocation(self):
        state={'valid':True}
        tab=types.SimpleNamespace(_design_run_process=None,_can_run_design=lambda:state['valid'],
            refresh_validation_summary=lambda:state.update(valid=False),_checked_target_records=lambda:self.fail('stale success used'),
            _run_design=unittest.mock.Mock())
        setup.RunSetupTab._run_checked_targets(tab)
        tab._run_design.assert_called_once();self.assertFalse(state['valid'])

    def test_direct_start_rechecks_stale_success_and_does_not_mark_running(self):
        tab,statuses=LaunchStatusBoundaryTests().fake(can_run=True)
        tab.refresh_validation_summary=lambda:setattr(tab,'_can_run_design',lambda:False)
        with patch.object(setup.QMessageBox,'warning')as warning:setup.RunSetupTab._run_design(tab)
        warning.assert_called_once();self.assertNotIn('running',statuses)


if __name__=='__main__':
    unittest.main()
