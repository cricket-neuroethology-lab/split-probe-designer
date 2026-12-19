from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer

from split_probe_designer.external.async_tool_worker import ExternalToolWorker
from split_probe_designer.external.process_utils import run_command


class _Result:
    def __init__(self, path: str = "/fixture/tool") -> None:
        self.resolved_path = path

    def to_dict(self) -> dict[str, object]:
        return {"available": True, "resolved_path": self.resolved_path}


class Qt6WorkerLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _worker(self, operation: str = "detect") -> ExternalToolWorker:
        snapshot = {
            "environment": {"resolution_mode": "external_path"},
            "tool_forms": {},
            "rna_forms": {},
        }
        return ExternalToolWorker(
            request_id="request-1",
            session_id="session-1",
            operation_type=operation,
            fingerprint="fixture",
            started_at="2026-12-19T00:00:00Z",
            snapshot_json=json.dumps(snapshot),
        )

    def _execute(self, worker: ExternalToolWorker, cancel_after_ms: int | None = None) -> dict[str, list]:
        thread = QThread()
        worker.moveToThread(thread)
        observed = {"completed": [], "cancelled": [], "failed": [], "progress": []}
        worker.completed.connect(observed["completed"].append)
        worker.cancelled.connect(observed["cancelled"].append)
        worker.failed.connect(observed["failed"].append)
        worker.progress.connect(observed["progress"].append)
        loop = QEventLoop()
        thread.started.connect(worker.run)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(thread.quit)
        thread.finished.connect(loop.quit)
        thread.start()
        if cancel_after_ms is not None:
            # CancellationToken is thread-safe. Calling the QObject method via
            # a queued Qt invocation would wait behind the blocking worker slot.
            QTimer.singleShot(cancel_after_ms, worker.token.cancel)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertTrue(thread.wait(2000), "worker thread did not stop")
        self.assertFalse(thread.isRunning())
        thread.deleteLater()
        return observed

    def test_success_and_progress(self) -> None:
        with patch("split_probe_designer.external.async_tool_worker.detect_tools_explicit_paths", return_value={"tool": _Result()}), patch(
            "split_probe_designer.external.async_tool_worker.detect_rna_tools", return_value={}
        ):
            observed = self._execute(self._worker())
        self.assertEqual(len(observed["completed"]), 1)
        self.assertFalse(observed["failed"] or observed["cancelled"])
        self.assertGreaterEqual(len(observed["progress"]), 2)

    def test_failure_is_explicit(self) -> None:
        observed = self._execute(self._worker("unsupported"))
        self.assertEqual(len(observed["failed"]), 1)
        self.assertFalse(observed["completed"] or observed["cancelled"])

    def test_cancellation_terminates_owned_process(self) -> None:
        def blocking(_forms):
            run_command([sys.executable, "-c", "import time; time.sleep(10)"], timeout_sec=20)
            return {}

        with patch("split_probe_designer.external.async_tool_worker.detect_tools_explicit_paths", side_effect=blocking):
            started = time.monotonic()
            observed = self._execute(self._worker(), cancel_after_ms=100)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(observed["cancelled"]), 1)
        self.assertFalse(observed["completed"] or observed["failed"])

    def test_repeated_execution_has_no_stale_callback(self) -> None:
        with patch("split_probe_designer.external.async_tool_worker.detect_tools_explicit_paths", return_value={}), patch(
            "split_probe_designer.external.async_tool_worker.detect_rna_tools", return_value={}
        ):
            first = self._execute(self._worker())
            second = self._execute(self._worker())
        self.assertEqual(len(first["completed"]), 1)
        self.assertEqual(len(second["completed"]), 1)

    def test_headless_import_does_not_create_qapplication(self) -> None:
        result = subprocess.run(
            [sys.executable, "-c", "import sys,split_probe_designer.headless; print('PyQt6' in sys.modules)"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), "False")

    def test_qapplication_idle_shutdown(self) -> None:
        code = """
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
app = QApplication([])
QTimer.singleShot(0, app.quit)
status = app.exec()
print(app.platformName(), status)
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        self.assertTrue(result.stdout.strip().endswith(" 0"), result.stdout + result.stderr)

    def test_qapplication_shutdown_cancels_active_worker(self) -> None:
        code = """
import json
import sys
from PyQt6.QtCore import QThread, QTimer
from PyQt6.QtWidgets import QApplication
import split_probe_designer.external.async_tool_worker as worker_module
from split_probe_designer.external.process_utils import run_command

def blocking_detection(_forms):
    run_command([sys.executable, "-c", "import time; time.sleep(10)"], timeout_sec=20)
    return {}

worker_module.detect_tools_explicit_paths = blocking_detection
app = QApplication([])
thread = QThread()
worker = worker_module.ExternalToolWorker(
    request_id="shutdown-request",
    session_id="shutdown-session",
    operation_type="detect",
    fingerprint="fixture",
    started_at="2026-12-19T00:00:00Z",
    snapshot_json=json.dumps({
        "environment": {"resolution_mode": "external_path"},
        "tool_forms": {},
        "rna_forms": {},
    }),
)
worker.moveToThread(thread)
thread.started.connect(worker.run)
worker.finished.connect(thread.quit)
def stop_worker():
    # CancellationToken and QThread.quit are thread-safe. A queued worker
    # QObject call would remain behind the blocking run slot.
    worker.token.cancel()
    thread.quit()

app.aboutToQuit.connect(stop_worker)
thread.start()
QTimer.singleShot(100, app.quit)
status = app.exec()
stopped = thread.wait(3000)
print(app.platformName(), status, stopped, thread.isRunning())
raise SystemExit(0 if status == 0 and stopped and not thread.isRunning() else 1)
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("True False", result.stdout, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
