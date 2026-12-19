from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from split_probe_designer.db.asset_db import initialize_asset_db
from split_probe_designer.external import async_tool_worker as worker_module
from split_probe_designer.external.process_utils import run_command
from split_probe_designer.external.tool_resolver import TOOL_NAMES, ToolTestResult
from split_probe_designer.ui.external_tools_widget import ExternalToolsWidget


def _result(name: str) -> ToolTestResult:
    return ToolTestResult(name, True, f"/fixture/{name}", "fixture", "success", "fixture")


class Qt6ExternalToolsWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "assets.sqlite3"
        initialize_asset_db(self.database)
        path_patch = patch.object(
            ExternalToolsWidget, "_resolve_asset_db_path", return_value=self.database
        )
        path_patch.start()
        self.addCleanup(path_patch.stop)
        self.widget = ExternalToolsWidget()
        self.addCleanup(self._close_widget)

    def _close_widget(self) -> None:
        self.widget.shutdown_workers()
        self.widget.close()
        self.app.processEvents()

    def _wait(self, timeout: float = 4.0) -> None:
        deadline = time.monotonic() + timeout
        while self.widget._worker_thread is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertIsNone(self.widget._worker_thread, "worker thread did not finish")

    def test_validation_runs_off_gui_thread_and_restores_controls(self) -> None:
        generic = {name: _result(name) for name in TOOL_NAMES}
        rna = {"rnastructure": {name: _result(name) for name in ("Fold", "efn2", "bifold")}}
        with patch.object(worker_module, "test_tools_conda_env", return_value=generic), patch.object(
            worker_module, "test_rna_tools", return_value=rna
        ):
            self.widget._start_async_operation("validate")
            self.assertTrue(self.widget._detection_busy)
            self.assertTrue(self.widget.cancel_button.isEnabled())
            self._wait()
        self.assertFalse(self.widget._detection_busy)
        self.assertTrue(self.widget.test_all_button.isEnabled())
        self.assertIn("7/7 validated", self.widget.status_label.text())

    def test_cancel_terminates_owned_process_and_applies_no_partial_result(self) -> None:
        before = dict(self.widget._tool_last_results)

        def blocking(_environment):
            run_command(["/bin/sleep", "10"], timeout_sec=20)
            return {name: _result(name) for name in TOOL_NAMES}

        with patch.object(worker_module, "test_tools_conda_env", side_effect=blocking):
            self.widget._start_async_operation("validate")
            deadline = time.monotonic() + 1
            while self.widget._worker is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.widget.cancel_active_operation()
            self._wait()
        self.assertIn("cancelled", self.widget.status_label.text().lower())
        self.assertEqual(self.widget._tool_last_results, before)

    def test_shutdown_during_active_work_stops_thread(self) -> None:
        def blocking(_environment):
            run_command(["/bin/sleep", "10"], timeout_sec=20)
            return {}

        with patch.object(worker_module, "test_tools_conda_env", side_effect=blocking):
            self.widget._start_async_operation("validate")
            self.app.processEvents()
            self.widget.shutdown_workers()
        self.assertFalse(self.widget._worker_thread and self.widget._worker_thread.isRunning())


if __name__ == "__main__":
    unittest.main()
