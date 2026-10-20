from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from split_probe_designer.io.fasta_io import make_target_record
import split_probe_designer.headless as headless


class _Prepared:
    context = {"design_defaults_snapshot": {"tm_min": 61.5}}
    request = Mock(target_annotations=())

    def validate_ownership(self):
        return None


class _Process:
    pid = 43210

    def __init__(self, code: int = 7):
        self._code = code

    def poll(self):
        return self._code

    def wait(self, timeout=None):
        return self._code


def _request(root: Path) -> dict:
    asset = root / "asset.sqlite3"
    asset.write_bytes(b"asset")
    tools = {}
    for name in ("bowtie2", "blastn", "primer3_core", "RNAfold"):
        tool = root / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o700)
        tools[name] = {"path": str(tool), "sha256": "0" * 64}
    return {
        "asset_db_source": str(asset),
        "tools": tools,
        "preparation": {"selector_state": {}, "design_defaults": {}},
    }


class HeadlessDarwinDispatchTests(unittest.TestCase):
    def test_unsupported_platform_fails_closed_before_allocation(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "attempt"
            with patch.object(headless.sys, "platform", "freebsd"):
                result = headless.execute({}, workspace, "A")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["error"], "OWNED_EXECUTION_UNAVAILABLE")
            self.assertFalse(workspace.exists())

    def test_darwin_invalid_request_fails_before_allocation(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "attempt"
            with patch.object(headless.sys, "platform", "darwin"):
                result = headless.execute({}, workspace, "A")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["error"], "INVALID_REQUEST_SCHEMA")
            self.assertFalse(workspace.exists())

    def test_darwin_uses_owned_identity_cleanup_and_module_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "attempt"
            request = _request(root)
            record = make_target_record("T1", "Target 1", "ACGT" * 20)
            popen = Mock(return_value=_Process(7))
            cleanup = Mock(return_value={"status": "CLEANED", "survivors": [], "owned": [43210]})
            with (
                patch.object(headless.sys, "platform", "darwin"),
                patch.object(headless, "package_identity", return_value={"sha256": "qualified"}),
                patch.object(headless, "validate_request", return_value=(record,)),
                patch.object(headless, "initialize_history_db"),
                patch.object(headless, "prepare_run", return_value=_Prepared()),
                patch.object(headless, "register_prepared_run"),
                patch.object(headless.subprocess, "Popen", popen),
                patch.object(headless, "process_start_identity", return_value="DARWIN_START"),
                patch.object(headless, "terminate_tree", cleanup),
                patch.object(headless.NativeExportService, "for_run") as export_service,
            ):
                result = headless.execute(request, workspace, "RUN_DARWIN", timeout=5)
            self.assertEqual(result["status"], "FAILED_TECHNICAL")
            self.assertEqual(result["worker_exit"], 7)
            args, kwargs = popen.call_args
            self.assertEqual(args[0][:4], [headless.sys.executable, "-B", "-m", "split_probe_designer.jobs.design_run_stub"])
            self.assertTrue(kwargs["start_new_session"])
            cleanup.assert_called_with(43210, include_session=True, expected_start="DARWIN_START")
            export_service.assert_not_called()

    def test_linux_path_still_uses_owned_identity_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "attempt"
            request = _request(root)
            record = make_target_record("T1", "Target 1", "ACGT" * 20)
            with (
                patch.object(headless.sys, "platform", "linux"),
                patch.object(headless, "package_identity", return_value={"sha256": "qualified"}),
                patch.object(headless, "validate_request", return_value=(record,)),
                patch.object(headless, "initialize_history_db"),
                patch.object(headless, "prepare_run", return_value=_Prepared()),
                patch.object(headless, "register_prepared_run"),
                patch.object(headless.subprocess, "Popen", return_value=_Process(7)),
                patch.object(headless, "process_start_identity", return_value=123),
                patch.object(headless, "terminate_tree", return_value={"status": "CLEANED", "survivors": []}) as cleanup,
            ):
                result = headless.execute(request, workspace, "RUN_LINUX", timeout=5)
            self.assertEqual(result["status"], "FAILED_TECHNICAL")
            cleanup.assert_called_with(43210, include_session=True, expected_start=123)


if __name__ == "__main__":
    unittest.main()
