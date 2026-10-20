from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication

from split_probe_designer.db.asset_db import (
    get_environment_config, get_external_tool_profile, initialize_asset_db,
    resolve_external_tool_executable, set_environment_config,
)
from split_probe_designer.external import async_tool_worker as worker_module
from split_probe_designer.external.process_utils import run_command
from split_probe_designer.external.tool_profile import (
    build_profile, configuration_fingerprint, validate_profile,
)
from split_probe_designer.external.tool_resolver import TOOL_NAMES, ToolTestResult
from split_probe_designer.ui import external_tools_widget as module


def result(name: str, *, available: bool, status: str | None = None):
    return ToolTestResult(
        name, available, f"/fixture/{name}" if available else "",
        "fixture-version" if available else "",
        status or ("success" if available else "missing"), "fixture",
    )


def generic_results(*, available: bool, status: str | None = None):
    return {name: result(name, available=available, status=status) for name in TOOL_NAMES}


def rna_results(*, available: bool, status: str | None = None):
    return {"rnastructure": {
        name: result(name, available=available, status=status)
        for name in ("Fold", "efn2", "bifold")
    }}


class PersistentAsyncExternalToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "assets.sqlite3"
        initialize_asset_db(self.db)
        set_environment_config(
            self.db, resolution_mode="conda_env", conda_executable_path="/saved/conda",
            conda_env_name="saved-env", env_python_path="", auto_detect_on_startup=1,
        )
        self.path_patch = patch.object(
            module.ExternalToolsWidget, "_resolve_asset_db_path", return_value=self.db
        )
        self.path_patch.start(); self.addCleanup(self.path_patch.stop)
        self.widget = module.ExternalToolsWidget(); self.addCleanup(self._close_widget)

    def _close_widget(self):
        self.widget.shutdown_workers(); self.widget.close(); self.app.processEvents()

    def _wait(self, timeout: float = 3.0):
        deadline = time.monotonic() + timeout
        while self.widget._worker_thread is not None and time.monotonic() < deadline:
            self.app.processEvents(); time.sleep(0.005)
        self.app.processEvents()
        self.assertIsNone(self.widget._worker_thread, "worker did not finish")

    def _run_detect(self, generic=None, rna=None):
        generic = generic or generic_results(available=True, status="detected")
        rna = rna or rna_results(available=True, status="detected")
        with patch.object(worker_module, "detect_tools_conda_env", return_value=(generic, "fixture")), patch.object(
            worker_module, "detect_rna_tools", return_value=rna
        ):
            self.widget.auto_detect_tools(); self.assertTrue(self.widget._detection_busy); self._wait()

    def _run_test(self, generic=None, rna=None):
        generic = generic or generic_results(available=True)
        rna = rna or rna_results(available=True)
        with patch.object(worker_module, "test_tools_conda_env", return_value=generic), patch.object(
            worker_module, "test_rna_tools", return_value=rna
        ):
            self.widget.test_all_tools(); self.assertTrue(self.widget._detection_busy); self._wait()

    def test_startup_has_no_checkbox_and_runs_no_detection(self):
        with patch.object(worker_module, "detect_tools_conda_env") as detect, patch.object(
            worker_module, "test_tools_conda_env"
        ) as validate:
            reloaded = module.ExternalToolsWidget(); reloaded.close()
        self.assertFalse(hasattr(self.widget, "auto_detect_checkbox"))
        detect.assert_not_called(); validate.assert_not_called()
        self.assertIsNone(self.widget._worker_thread)

    def test_fingerprint_is_stable_and_ignores_legacy_startup_flag(self):
        environment, tools, rna = self.widget._current_form_snapshot()
        first = configuration_fingerprint(environment, tools, rna)
        environment["auto_detect_on_startup"] = 1
        self.assertEqual(first, configuration_fingerprint(environment, tools, rna))
        environment["conda_env_name"] = "changed"
        self.assertNotEqual(first, configuration_fingerprint(environment, tools, rna))

    def test_legacy_profile_read_does_not_migrate(self):
        legacy = Path(self.temp.name) / "legacy.sqlite3"
        connection = sqlite3.connect(legacy)
        connection.execute("CREATE TABLE environment_config (environment_config_pk INTEGER PRIMARY KEY, config_name TEXT UNIQUE)")
        connection.execute("INSERT INTO environment_config(config_name) VALUES ('default')")
        connection.commit()
        before = [row[1] for row in connection.execute("PRAGMA table_info(environment_config)")]
        connection.close(); self.assertIsNone(get_external_tool_profile(legacy))
        connection = sqlite3.connect(legacy)
        after = [row[1] for row in connection.execute("PRAGMA table_info(environment_config)")]
        connection.close(); self.assertEqual(before, after)

    def test_profile_serialization_and_explicit_migration_on_save(self):
        self.widget.save_to_db(); profile = get_external_tool_profile(self.db)
        self.assertEqual(profile["schema_version"], 2)
        self.assertEqual(profile["configuration_fingerprint"], configuration_fingerprint(*self.widget._current_form_snapshot()))

    def test_async_detect_uses_current_unsaved_values_and_does_not_save(self):
        self.widget.conda_executable_edit.setText("/current/conda")
        self.widget.conda_env_name_edit.setText("current-env"); seen = {}
        def detect(environment):
            seen.update(environment); return generic_results(available=True, status="detected"), "fixture"
        with patch.object(worker_module, "detect_tools_conda_env", side_effect=detect), patch.object(
            worker_module, "detect_rna_tools", return_value=rna_results(available=True, status="detected")
        ):
            self.widget.auto_detect_tools(); self._wait()
        self.assertEqual(seen["conda_executable_path"], "/current/conda")
        self.assertEqual(get_environment_config(self.db)["conda_executable_path"], "/saved/conda")
        self.assertIn("memory only", self.widget.status_label.text())

    def test_resolved_paths_persist_only_after_explicit_save_and_reload(self):
        self._run_detect(); self.assertIsNone(get_external_tool_profile(self.db))
        self.widget.save_to_db(); profile = get_external_tool_profile(self.db)
        self.assertEqual(profile["resolved_tools"]["bowtie2"]["resolved_path"], "/fixture/bowtie2")
        self.assertEqual(self.widget._tool_last_results["bowtie2"]["resolved_path"], "/fixture/bowtie2")

    def test_test_all_is_not_persisted_until_save(self):
        self._run_test(); self.assertNotEqual(get_environment_config(self.db)["last_test_status"], "success")
        self.assertEqual(self.widget._validation_state, "VERIFIED_CURRENT")
        self.widget.save_to_db(); profile = get_external_tool_profile(self.db)
        self.assertEqual(get_environment_config(self.db)["last_test_status"], "success")
        self.assertEqual(profile["verified_fingerprint"], profile["configuration_fingerprint"])

    def test_changed_configuration_marks_saved_validation_stale(self):
        self._run_test(); self.widget.save_to_db(); self.widget.conda_env_name_edit.setText("other-env")
        self.assertEqual(self.widget._profile_state, "MODIFIED"); self.assertEqual(self.widget._validation_state, "STALE")

    def test_restart_presents_saved_validation_as_last_verified(self):
        self._run_test(); self.widget.save_to_db()
        reloaded = module.ExternalToolsWidget(); self.addCleanup(reloaded.close)
        self.assertEqual(reloaded._profile_state, "SAVED")
        self.assertEqual(reloaded._validation_state, "LAST_VERIFIED")
        self.assertIn("Last verified:", reloaded.last_verified_label.text())

    def test_failed_unsaved_test_does_not_replace_saved_profile(self):
        self._run_test(); self.widget.save_to_db(); before = get_external_tool_profile(self.db)
        self.widget.conda_executable_edit.setText("/invalid/conda")
        self._run_test(generic_results(available=False), rna_results(available=True))
        self.assertEqual(before, get_external_tool_profile(self.db)); self.assertEqual(self.widget._validation_state, "FAILED")

    def test_detect_then_save_on_unchanged_verified_form_preserves_verified_results(self):
        verified = Path(self.temp.name) / "verified-bowtie2"
        detected = Path(self.temp.name) / "detected-bowtie2"
        for path in (verified, detected):
            path.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o700)
        first = generic_results(available=True)
        first["bowtie2"] = ToolTestResult(
            "bowtie2", True, str(verified), "verified", "success", "fixture"
        )
        self._run_test(first, rna_results(available=True)); self.widget.save_to_db()
        second = generic_results(available=True, status="detected")
        second["bowtie2"] = ToolTestResult(
            "bowtie2", True, str(detected), "", "detected", "fixture"
        )
        self._run_detect(second, rna_results(available=True, status="detected"))
        self.widget.save_to_db()
        profile = get_external_tool_profile(self.db)
        self.assertEqual(profile["resolved_tools"]["bowtie2"]["resolved_path"], str(verified))
        self.assertEqual(profile["verified_fingerprint"], profile["configuration_fingerprint"])
        self.assertEqual(resolve_external_tool_executable(self.db, "bowtie2"), str(verified.resolve()))
        self.assertEqual(self.widget._validation_state, "LAST_VERIFIED")

    def test_failed_test_then_save_on_unchanged_verified_form_preserves_verified_results(self):
        verified = Path(self.temp.name) / "verified-bowtie2"
        failed = Path(self.temp.name) / "failed-bowtie2"
        for path in (verified, failed):
            path.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o700)
        first = generic_results(available=True)
        first["bowtie2"] = ToolTestResult(
            "bowtie2", True, str(verified), "verified", "success", "fixture"
        )
        self._run_test(first, rna_results(available=True)); self.widget.save_to_db()
        second = generic_results(available=False)
        second["bowtie2"] = ToolTestResult(
            "bowtie2", False, str(failed), "", "failed", "fixture"
        )
        self._run_test(second, rna_results(available=True))
        self.widget.save_to_db()
        profile = get_external_tool_profile(self.db)
        self.assertEqual(profile["resolved_tools"]["bowtie2"]["resolved_path"], str(verified))
        self.assertEqual(profile["verified_fingerprint"], profile["configuration_fingerprint"])
        self.assertEqual(resolve_external_tool_executable(self.db, "bowtie2"), str(verified.resolve()))

    def test_resolver_rejects_verified_profile_when_current_rows_change(self):
        verified = Path(self.temp.name) / "verified-bowtie2"
        fallback = Path(self.temp.name) / "fallback-bowtie2"
        for path in (verified, fallback):
            path.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o700)
        generic = generic_results(available=True)
        generic["bowtie2"] = ToolTestResult(
            "bowtie2", True, str(verified), "verified", "success", "fixture"
        )
        self._run_test(generic, rna_results(available=True)); self.widget.save_to_db()
        set_environment_config(
            self.db, resolution_mode="conda_env", conda_executable_path="/changed/conda",
            conda_env_name="changed-env", env_python_path="", auto_detect_on_startup=0,
        )
        with patch(
            "split_probe_designer.db.asset_db._resolve_tool_path_from_conda_environment",
            return_value=str(fallback),
        ):
            self.assertEqual(resolve_external_tool_executable(self.db, "bowtie2"), str(fallback))

    def test_rnastructure_completes_when_generic_detection_fails(self):
        with patch.object(worker_module, "detect_tools_conda_env", side_effect=RuntimeError("fixture")), patch.object(
            worker_module, "detect_rna_tools", return_value=rna_results(available=True, status="detected")
        ):
            self.widget.auto_detect_tools(); self._wait()
        self.assertEqual(self.widget._rna_last_results["rnastructure"]["Fold"]["status"], "detected")

    def test_rnastructure_summary_refreshes_after_validation_results(self):
        self._run_test()
        self.assertIn(
            "Valid executables: 3/3",
            self.widget._rna_mode_summary_labels["rnastructure"].text(),
        )
        self.assertIn("Valid tools: 7/7", self.widget.mode_summary_label.text())

    def test_detection_does_not_count_as_validation(self):
        self._run_detect()
        self.assertIn("Valid tools: 0/7", self.widget.mode_summary_label.text())

    def test_partial_detection_state(self):
        partial = generic_results(available=True, status="detected")
        partial["bowtie2"] = result("bowtie2", available=False)
        self._run_detect(partial, rna_results(available=True, status="detected"))
        self.assertEqual(self.widget._detection_state, "PARTIAL")

    def test_stale_result_is_rejected_after_form_change(self):
        entered = threading.Event(); release = threading.Event()
        def detect(_environment):
            entered.set(); release.wait(2); return generic_results(available=True, status="detected"), "fixture"
        with patch.object(worker_module, "detect_tools_conda_env", side_effect=detect), patch.object(
            worker_module, "detect_rna_tools", return_value=rna_results(available=True, status="detected")
        ):
            self.widget.auto_detect_tools(); self.assertTrue(entered.wait(1))
            self.widget.conda_env_name_edit.setText("changed-while-running"); release.set(); self._wait()
        self.assertTrue(self.widget._diagnostic_events); self.assertIn("Discarded stale", self.widget.status_label.text())

    def test_cancellation_terminates_owned_subprocess_and_restores_controls(self):
        entered = threading.Event()
        def detect(_environment):
            entered.set(); run_command(["/bin/sleep", "5"], timeout_sec=10)
            return generic_results(available=True), "fixture"
        with patch.object(worker_module, "detect_tools_conda_env", side_effect=detect), patch.object(
            worker_module, "detect_rna_tools", return_value=rna_results(available=True)
        ):
            self.widget.auto_detect_tools(); self.assertTrue(entered.wait(1)); self.widget.cancel_active_operation(); self._wait()
        self.assertFalse(self.widget._detection_busy); self.assertTrue(self.widget.auto_detect_button.isEnabled())
        self.assertIn("cancelled", self.widget.status_label.text().lower())

    def test_shutdown_during_detection_finishes_thread(self):
        entered = threading.Event()
        def detect(_environment):
            entered.set(); run_command(["/bin/sleep", "5"], timeout_sec=10)
            return generic_results(available=True), "fixture"
        with patch.object(worker_module, "detect_tools_conda_env", side_effect=detect):
            self.widget.auto_detect_tools(); self.assertTrue(entered.wait(1)); self.widget.shutdown_workers()
        self.assertFalse(self.widget._worker_thread and self.widget._worker_thread.isRunning())

    def test_profile_builder_rejects_tampered_fingerprint(self):
        environment, tools, rna = self.widget._current_form_snapshot()
        profile = build_profile(config_name="default", environment=environment, tool_forms=tools, rna_forms=rna)
        profile["configuration_fingerprint"] = "0" * 64
        with self.assertRaises(ValueError): validate_profile(profile)

    def test_scientific_runner_reuses_only_verified_matching_saved_path(self):
        executable = Path(self.temp.name) / "bowtie2"
        executable.write_text("#!/bin/sh\nexit 0\n")
        os.chmod(executable, 0o700)
        index = self.widget.resolution_mode_combo.findData("external_path")
        self.widget.resolution_mode_combo.setCurrentIndex(index)
        self.widget._tool_path_edits["bowtie2"].setText(str(executable))
        generic = generic_results(available=True)
        generic["bowtie2"] = ToolTestResult(
            "bowtie2", True, str(executable), "fixture", "success", "fixture"
        )
        with patch.object(worker_module, "test_tools_explicit_paths", return_value=generic), patch.object(
            worker_module, "test_rna_tools", return_value=rna_results(available=True)
        ):
            self.widget.test_all_tools(); self._wait()
        self.widget.save_to_db()
        self.assertEqual(resolve_external_tool_executable(self.db, "bowtie2"), str(executable.resolve()))


if __name__ == "__main__": unittest.main()
