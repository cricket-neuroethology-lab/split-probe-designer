import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
from split_probe_designer.ui.tabs.results_tab import ResultsTab


class FailedRunStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.history = self.root/"history.sqlite3"
        with sqlite3.connect(self.history) as conn:
            conn.execute("CREATE TABLE run (run_id TEXT, run_status TEXT)")
            conn.execute("INSERT INTO run VALUES ('requested','completed')")
        self.tab = ResultsTab()

    def tearDown(self):
        self.tab.close()
        self.temp.cleanup()

    def notice(self):
        with patch('split_probe_designer.ui.tabs.results_tab.get_run_output_dir', return_value=str(self.root)):
            return self.tab._run_status_notice(str(self.history), 'requested')

    def test_failed_worker_overrides_stale_completed_history(self):
        (self.root/'worker_status.json').write_text(json.dumps(dict(run_id='requested', status='failed')))
        self.assertIn('FAILED / incomplete', self.notice())

    def test_failed_history_overrides_stale_completed_worker(self):
        with sqlite3.connect(self.history) as conn:
            conn.execute("UPDATE run SET run_status='failed'")
        (self.root/'worker_status.json').write_text(json.dumps(dict(run_id='requested', status='completed')))
        self.assertIn('FAILED / incomplete', self.notice())

    def test_legacy_history_and_unknown_remain_inspectable(self):
        self.assertEqual(self.notice(), '')
        (self.root/'worker_status.json').write_text('{bad json')
        with sqlite3.connect(self.history) as conn:
            conn.execute("DELETE FROM run")
        self.assertIn('not confirmed completed', self.notice())

    def test_wrong_run_metadata_not_used(self):
        (self.root/'worker_status.json').write_text(json.dumps(dict(run_id='another', status='failed')))
        self.assertEqual(self.notice(), '')


if __name__ == '__main__':
    unittest.main()
