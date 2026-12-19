from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QMessageBox

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class HistoryPollLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory(prefix="spd_q2_")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "history.sqlite3"
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE run (run_id TEXT, run_status TEXT, notes TEXT)")
            conn.executemany("INSERT INTO run VALUES (?, ?, ?)", [("A", "completed", "done A"), ("B", "failed", "failed B")])
        self.tab = RunSetupTab()
        owner = SimpleNamespace(runtime_context=SimpleNamespace(history_db_path=str(self.path)))
        self.tab.window = lambda: owner
        self.tab._last_design_run_id = "A"
        self.tab._last_design_output_dir = str(Path(self.temp.name) / "A")
        self.addCleanup(self.dispose_tab)

    def dispose_tab(self):
        if not sip.isdeleted(self.tab):
            self.tab.close()
            self.tab.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_close_stops_timer_and_queued_poll_is_inert(self):
        self.tab.close()
        self.assertFalse(self.tab._status_poll_timer.isActive())
        with patch.object(self.tab, "_status_file_payload") as read:
            self.tab._status_poll_timer.timeout.emit()
            self.app.processEvents()
            read.assert_not_called()

    def test_closed_tab_survives_fixture_directory_deletion(self):
        self.tab.close()
        self.temp.cleanup()
        with patch.object(self.tab, "_run_status_from_history_db", return_value=(None, None)) as read:
            self.tab._status_poll_timer.timeout.emit()
            self.app.processEvents()
            read.assert_not_called()

    def test_delete_later_destroys_child_timer(self):
        timer = self.tab._status_poll_timer
        self.tab.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(self.tab))
        self.assertTrue(sip.isdeleted(timer))
        self.app.processEvents()

    def test_show_after_close_resumes_polling_once(self):
        self.tab.close()
        self.tab.show()
        self.app.processEvents()
        self.assertTrue(self.tab._status_poll_timer.isActive())
        self.assertEqual(self.tab._status_poll_timer.receivers(self.tab._status_poll_timer.timeout), 1)
        with patch.object(self.tab, "_status_file_payload", return_value=(None, None)) as read:
            self.tab._status_poll_timer.timeout.emit()
            self.assertEqual(read.call_count, 1)

    def test_rapid_run_switching_reads_current_run(self):
        with patch.object(self.tab, "_set_run_status_labels") as labels:
            for run_id, state in [("A", "completed"), ("B", "failed"), ("A", "completed")]:
                self.tab._last_design_run_id = run_id
                self.tab._status_poll_timer.timeout.emit()
                self.assertEqual(labels.call_args.kwargs["run_id_text"], run_id)
                self.assertEqual(labels.call_args.kwargs["state_text"], state)

    def test_missing_db_is_not_recreated_and_reports_diagnostic(self):
        self.path.unlink()
        with self.assertLogs(level="WARNING") as logs:
            state, message = self.tab._run_status_from_history_db("A")
        self.assertEqual(state, "unknown")
        self.assertIn("History DB unavailable", message)
        self.assertIn(str(self.path), "\n".join(logs.output))
        self.assertFalse(self.path.exists())

    def test_deleted_directory_reports_diagnostic(self):
        self.temp.cleanup()
        with self.assertLogs(level="WARNING"):
            state, message = self.tab._run_status_from_history_db("A")
        self.assertEqual(state, "unknown")
        self.assertIn("History DB unavailable", message)

    def test_deleted_directory_is_safe_through_qt_signal(self):
        self.temp.cleanup()
        with self.assertLogs(level="WARNING"), patch.object(self.tab, "_set_run_status_labels") as labels:
            self.tab._status_poll_timer.timeout.emit()
            self.assertIn("History DB unavailable", labels.call_args.kwargs["message_text"])

    def test_schema_error_is_visible_and_connection_closed(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("DROP TABLE run")
        with self.assertLogs(level="WARNING"):
            state, message = self.tab._run_status_from_history_db("A")
        self.assertEqual(state, "unknown")
        self.assertIn("no such table", message)
        with sqlite3.connect(self.path, timeout=0) as conn:
            conn.execute("BEGIN EXCLUSIVE")

    def test_no_matching_run_is_not_a_db_failure(self):
        self.assertEqual(self.tab._run_status_from_history_db("missing"), (None, None))

    def test_successful_read_does_not_mutate_db(self):
        before = self.path.read_bytes()
        self.assertEqual(self.tab._run_status_from_history_db("A"), ("completed", "done A"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_poll_displays_db_failure_and_recovers(self):
        retained = self.path.with_suffix(".saved")
        self.path.rename(retained)
        with self.assertLogs(level="WARNING"), patch.object(self.tab, "_set_run_status_labels") as labels:
            self.tab._poll_run_status()
            self.assertEqual(labels.call_args.kwargs["state_text"], "unknown")
            self.assertIn("History DB unavailable", labels.call_args.kwargs["message_text"])
        retained.rename(self.path)
        self.assertEqual(self.tab._run_status_from_history_db("A"), ("completed", "done A"))

    def test_main_window_close_stops_child_polling(self):
        window = MainWindow()
        try:
            window.close()
            self.assertFalse(window._run_setup_tab._status_poll_timer.isActive())
        finally:
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_main_window_cancel_keeps_polling(self):
        window = MainWindow()
        try:
            with patch.object(window._run_setup_tab, "has_active_design_worker", return_value=True), patch.object(QMessageBox, "exec", lambda box: box.buttons()[0].click()):
                self.assertFalse(window.close())
                self.assertTrue(window._run_setup_tab._status_poll_timer.isActive())
        finally:
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_main_window_reopen_resumes_hidden_run_tab_polling(self):
        window = MainWindow()
        try:
            window._tab_widget.setCurrentIndex(2)
            window.close()
            window.show()
            self.app.processEvents()
            self.assertTrue(window._run_setup_tab._status_poll_timer.isActive())
        finally:
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_main_window_stop_worker_then_close_stops_polling(self):
        window = MainWindow()
        try:
            with patch.object(window._run_setup_tab, "has_active_design_worker", return_value=True), patch.object(window._run_setup_tab, "request_abort_active_design_worker") as abort, patch.object(QMessageBox, "exec", lambda box: next(b for b in box.buttons() if b.text() == "Stop Run and Close").click()):
                self.assertTrue(window.close())
                abort.assert_called_once_with()
                self.assertFalse(window._run_setup_tab._status_poll_timer.isActive())
        finally:
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
