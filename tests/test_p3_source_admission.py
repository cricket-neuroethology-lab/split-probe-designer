from __future__ import annotations

import sys
import tempfile
import types
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import split_probe_designer.headless as headless
import split_probe_designer.source_identity as source_identity
from split_probe_designer.jobs import design_run_stub
from split_probe_designer.qualified_registry import RegistryError
try:
    from split_probe_designer.ui.tabs import run_setup_tab
except ModuleNotFoundError:
    run_setup_tab = None


class _Distribution:
    def __init__(self, metadata_text: str) -> None:
        self._metadata_text = metadata_text
        self.metadata = Message()
        self.metadata["Name"] = "split-probe-designer"
        self.metadata["Version"] = "2.0.0"
        self.metadata["Requires-Python"] = ">=3.10"

    def read_text(self, name: str) -> str | None:
        return self._metadata_text if name == "METADATA" else None

    def locate_file(self, _name: str) -> Path:
        return Path("/qualified/site-packages")


class P3SourceAdmissionTests(unittest.TestCase):
    def test_distribution_metadata_body_is_bound(self) -> None:
        original = source_identity._metadata_payload(_Distribution("Name: split-probe-designer\nSummary: A\n"))
        mutated = source_identity._metadata_payload(_Distribution("Name: split-probe-designer\nSummary: B\n"))
        self.assertNotEqual(original["metadata_sha256"], mutated["metadata_sha256"])
        self.assertNotEqual(original["sha256"], mutated["sha256"])

    def test_headless_rejects_before_workspace_allocation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "attempt"
            with patch.object(headless.sys, "platform", "darwin"), patch.object(
                headless, "package_identity", side_effect=RegistryError("SOURCE_MISMATCH")
            ):
                result = headless.execute({}, workspace, "RUN")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["phase"], "validation")
            self.assertFalse(workspace.exists())

    def test_worker_rejects_before_output_allocation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            argv = ["design_run_stub", "--run-id", "RUN", "--output-dir", str(output)]
            with patch.object(sys, "argv", argv), patch.object(
                design_run_stub,
                "require_current_source_qualified",
                side_effect=RegistryError("SOURCE_UNKNOWN"),
            ):
                with self.assertRaisesRegex(RegistryError, "SOURCE_UNKNOWN"):
                    design_run_stub.main()
            self.assertFalse(output.exists())

    @unittest.skipIf(run_setup_tab is None, "PyQt5 is unavailable")
    def test_gui_rejects_before_run_allocation(self) -> None:
        runtime = types.SimpleNamespace(asset_db_path="asset.sqlite", history_db_path="history.sqlite")
        tab = types.SimpleNamespace(
            _batch_active=False,
            _batch_current_target=None,
            _targets=[],
            _runtime_context=lambda: runtime,
            _can_run_design=lambda: True,
            _selector_requirement_state=lambda: {},
            _collect_preflight_errors=lambda: [],
            _reload_adaptor_pair_selector=lambda: None,
            _update_stop_run_button_state=lambda: None,
            _set_runtime_status_for_records=lambda *args: None,
            _refresh_target_table=lambda: None,
            _set_summary_text=lambda *args: None,
            refresh_validation_summary=lambda: None,
            _poll_run_status=lambda: None,
        )
        with patch.object(
            run_setup_tab,
            "require_current_source_qualified",
            side_effect=RegistryError("SOURCE_UNKNOWN"),
        ), patch.object(run_setup_tab.QMessageBox, "critical") as critical:
            run_setup_tab.RunSetupTab._run_design(tab)
        critical.assert_called_once()


if __name__ == "__main__":
    unittest.main()
