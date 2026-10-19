"""Exact worker-finally fault tests with real owned disposable SQLite handles.

No design job or source qualification is mocked: only this finally fragment is
executed. Retention/scientific finalizer collaborators are bounded test doubles.
"""
import ast
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker


class ObservedConnection(sqlite3.Connection):
    def close(self):
        self.close_calls += 1
        super().close()
        if self.close_error is not None:
            raise self.close_error


class SQLiteFinalizationCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'run_identity.json').write_text(json.dumps({'run_status': 'completed'}))
        self.connections = []
        tree = ast.parse(Path(worker.__file__).read_text())
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        final = [n.finalbody for n in main.body if isinstance(n, ast.Try) and n.finalbody]
        self.assertEqual(len(final), 1)
        self.code = compile(ast.fix_missing_locations(ast.Module(body=final[0], type_ignores=[])),
                            worker.__file__, 'exec')

    def tearDown(self):
        for conn in self.connections:
            try:
                conn.execute('select 1')
            except sqlite3.ProgrammingError:
                continue
            conn.close_error = None
            conn.close()

    def execute_finally(self, *, metadata_error=None, retention_error=None,
                        checkpoint_error=None, close_error=None,
                        reporting_error=None, bad_token=False):
        conn = sqlite3.connect(self.root / ('probe%d.sqlite3' % len(self.connections)),
                               factory=ObservedConnection)
        conn.close_calls = 0
        conn.close_error = close_error
        conn.execute('create table probe(value)')
        conn.execute('insert into probe values (1)')
        conn.commit()
        self.connections.append(conn)
        token = worker.TOOL_CAPTURE_ROOT.set(self.root)
        namespace = dict(vars(worker))

        def phase(name, message, *, status='running', **kwargs):
            namespace['current_phase'] = name
            (self.root / 'worker_status.json').write_text(json.dumps(dict(status=status, phase=name)))

        def finalized(*args, **kwargs):
            # Test witness only, never a product receipt or COMPLETE status.
            (self.root / 'mock_finalizer_called').write_text('test witness')

        namespace.update(conn=conn, output_dir=self.root, run_id='FAULT_UNIT', run_context={},
                         current_phase='completed', candidate_eval_rows=[], removed_artifacts=set(),
                         capture_token=object() if bad_token else token, write_phase=phase,
                         identity_path=self.root / 'run_identity.json',
                         error_traceback_path=self.root / 'worker_error_traceback.txt',
                         result_stub_path=self.root / 'result_stub.json')
        with ExitStack() as stack:
            for name, error in (('_finalize_capture_metadata', metadata_error),
                                ('_retain_raw_search_evidence', retention_error),
                                ('_checkpoint_run_db', checkpoint_error)):
                namespace[name] = stack.enter_context(patch.object(worker, name, side_effect=error))
            namespace['_reconcile_retained_evidence'] = stack.enter_context(patch.object(worker, '_reconcile_retained_evidence'))
            namespace['finalize_run'] = stack.enter_context(patch.object(worker, 'finalize_run', side_effect=finalized))
            if reporting_error:
                namespace['begin_finalization'] = stack.enter_context(patch.object(worker, 'begin_finalization', side_effect=reporting_error))
            caught = None
            try:
                exec(self.code, namespace)
            except BaseException as exc:
                caught = exc
            finally:
                if bad_token:
                    worker.TOOL_CAPTURE_ROOT.reset(token)
        try:
            conn.execute('select value from probe').fetchone()
            live = True
        except sqlite3.ProgrammingError:
            live = False
        return conn, caught, live

    def assert_failed(self):
        self.assertFalse((self.root / 'mock_finalizer_called').exists())
        self.assertFalse((self.root / 'complete_status.json').exists())
        self.assertFalse((self.root / 'provenance_manifest.json').exists())
        self.assertEqual(json.loads((self.root / 'worker_status.json').read_text())['status'], 'failed')
        self.assertEqual(json.loads((self.root / 'run_identity.json').read_text())['run_status'], 'failed')

    def test_normal_closes_once_before_finalizer(self):
        conn, error, live = self.execute_finally()
        self.assertIsNone(error)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assertTrue((self.root / 'mock_finalizer_called').exists())

    def test_metadata_oserror_closes_once_and_preserves_primary(self):
        primary = OSError('METADATA_IO_FAILED')
        conn, error, live = self.execute_finally(metadata_error=primary)
        self.assertIs(error, primary)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_retention_error_closes_once_and_reports_failed(self):
        primary = ValueError('RETENTION_FAILED')
        conn, error, live = self.execute_finally(retention_error=primary)
        self.assertIs(error, primary)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_checkpoint_error_closes_once_and_reports_failed(self):
        primary = sqlite3.OperationalError('CHECKPOINT_FAILED')
        conn, error, live = self.execute_finally(checkpoint_error=primary)
        self.assertIs(error, primary)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_close_error_propagates_without_success(self):
        close_error = sqlite3.OperationalError('CLOSE_FAILED')
        conn, error, live = self.execute_finally(close_error=close_error)
        self.assertIs(error, close_error)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_close_error_chained_without_masking_metadata_error(self):
        primary = OSError('METADATA_PRIMARY')
        close_error = sqlite3.OperationalError('CLOSE_SECONDARY')
        conn, error, live = self.execute_finally(metadata_error=primary, close_error=close_error)
        self.assertIs(error, primary)
        self.assertIs(error.__cause__, close_error)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_diagnostic_error_does_not_mask_primary(self):
        primary = OSError('METADATA_PRIMARY')
        diagnostic = OSError('DIAGNOSTIC_IO_FAILED')
        conn, error, live = self.execute_finally(metadata_error=primary, reporting_error=diagnostic)
        self.assertIs(error, primary)
        self.assertIs(error.__cause__, diagnostic)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assertFalse((self.root / 'mock_finalizer_called').exists())

    def test_pre_metadata_token_error_still_closes_once(self):
        conn, error, live = self.execute_finally(bad_token=True)
        self.assertIsInstance(error, TypeError)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_keyboard_interrupt_closes_once_and_remains_interrupt(self):
        primary = KeyboardInterrupt('INTERRUPTED_FINALIZATION')
        conn, error, live = self.execute_finally(metadata_error=primary)
        self.assertIs(error, primary)
        self.assertEqual(conn.close_calls, 1)
        self.assertFalse(live)
        self.assert_failed()

    def test_new_owned_connection_after_failure_can_finalize(self):
        first, error, _ = self.execute_finally(metadata_error=OSError('FIRST_ATTEMPT_FAILED'))
        self.assertEqual(first.close_calls, 1)
        self.assertIsInstance(error, OSError)
        second, error, live = self.execute_finally()
        self.assertEqual(second.close_calls, 1)
        self.assertFalse(live)
        self.assertIsNone(error)
        self.assertTrue((self.root / 'mock_finalizer_called').exists())
