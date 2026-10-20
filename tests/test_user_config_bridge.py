from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from split_probe_designer.headless import _user_command, main
from split_probe_designer.user_config import (
    USER_CONFIG_SCHEMA,
    build_internal_request,
    load_config_template,
    load_fasta_batch,
    load_user_config,
    validate_user_config,
    write_user_config,
)


class UserConfigurationTests(unittest.TestCase):
    def fixture(self, root: Path, *, engine: str = "none") -> dict:
        value = load_config_template()
        value["design_defaults"]["full_probe_qc_engine"] = engine
        asset = root / "assets.sqlite3"; asset.write_bytes(b"asset")
        fasta = root / "genome.fa"; fasta.write_text(">chr\nACGT\n")
        bt2 = root / "index.1.bt2"; bt2.write_bytes(b"bt2")
        blast = root / "blast.nsq"; blast.write_bytes(b"blast")
        tools = {}
        names = ["bowtie2", "blastn", "primer3_core"]
        if engine == "viennarna": names += ["RNAfold"]
        for name in names:
            path = root / name; path.write_text("#!/bin/sh\nexit 0\n"); path.chmod(0o700); tools[name] = str(path)
        value["resources"] = {
            "asset_db_path": str(asset),
            "genome": {"genome_id": "G", "fasta_path": str(fasta),
                       "bowtie2_index_id": "BT2", "bowtie2_index_prefix": str(root / "index"),
                       "blast_db_id": "BLAST", "blast_db_prefix": str(root / "blast")},
            "adaptor_pair": {"pair_id": "P", "pair": {"pair_id": "P"},
                             "records": [{"asset_id": "P1", "probe_side": "5p", "sequence": "ACGTaa"},
                                         {"asset_id": "P2", "probe_side": "3p", "sequence": "aaTGCA"}],
                             "ids": {"5p": "P1", "3p": "P2"}, "sequence_assets": []},
            "external_tools": tools,
        }
        return value

    def test_template_is_valid_json_with_approved_defaults(self):
        value = load_config_template()
        self.assertEqual(value["schema"], USER_CONFIG_SCHEMA)
        self.assertEqual(value["design_defaults"]["candidate_generation"]["half_len_min_nt"], 23)
        self.assertEqual(value["resources"]["asset_db_path"], "")

    def test_valid_configuration_and_json_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); value = self.fixture(root)
            normalized = validate_user_config(value)
            path = root / "config.json"; write_user_config(path, normalized)
            self.assertEqual(load_user_config(path), normalized)

    def test_missing_required_field_is_actionable(self):
        with tempfile.TemporaryDirectory() as d:
            value = self.fixture(Path(d)); value["resources"]["genome"]["fasta_path"] = ""
            with self.assertRaisesRegex(ValueError, "resources.genome.fasta_path"):
                validate_user_config(value)

    def test_invalid_parameter_type_and_design_mode(self):
        with tempfile.TemporaryDirectory() as d:
            value = self.fixture(Path(d)); value["design_defaults"]["candidate_generation"]["gap_nt"] = "2"
            with self.assertRaisesRegex(ValueError, "gap_nt must be an integer"):
                validate_user_config(value)
            value = self.fixture(Path(d)); value["design_defaults"]["scientific_selection_mode"] = "new-mode"
            with self.assertRaisesRegex(ValueError, "INVALID_DESIGN_MODE"):
                validate_user_config(value)

    def test_invalid_adapter_reference_and_tool_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); value=self.fixture(root)
            value["resources"]["adaptor_pair"]["records"][0]["sequence"] = "ACGT!"
            with self.assertRaisesRegex(ValueError, "INVALID_ADAPTOR_SEQUENCE"):
                validate_user_config(value)
            value=self.fixture(root); value["resources"]["genome"]["fasta_path"] = str(root/"missing.fa")
            with self.assertRaisesRegex(ValueError, "INVALID_PATH"):
                validate_user_config(value)
            value=self.fixture(root); value["resources"]["external_tools"]["bowtie2"] = str(root/"missing")
            with self.assertRaisesRegex(ValueError, "INVALID_TOOL_PATH"):
                validate_user_config(value)

    def test_generated_request_preserves_scientific_fields(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); config=self.fixture(root)
            fasta=root/"target.fa"; fasta.write_text(">original id details\nACGTACGT\n")
            target=load_fasta_batch([fasta])[0]
            request=build_internal_request(config,[target.record],package_sha256="qualified-digest")
            self.assertEqual(request["preparation"]["design_defaults"],validate_user_config(config)["design_defaults"])
            self.assertEqual(request["preparation"]["adaptor_records"],config["resources"]["adaptor_pair"]["records"])
            self.assertEqual(request["targets"][0]["target_name"],"original id details")
            self.assertEqual(request["targets"][0]["sequence"],"ACGTACGT")


class FastaAndBatchTests(unittest.TestCase):
    def test_multiple_files_records_order_duplicates_and_sanitization(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); a=root/"same.fa"; b=root/"other"/"same.fa"; b.parent.mkdir()
            a.write_text(">dup unsafe/name\nACGT\n>dup\nTGCA\n")
            b.write_text(">dup\nAAAA\n")
            rows=load_fasta_batch([a,b])
            self.assertEqual([x.original_identifier for x in rows],["dup","dup","dup"])
            self.assertEqual([x.record.sequence for x in rows],["ACGT","TGCA","AAAA"])
            self.assertEqual(len({x.execution_identity for x in rows}),3)
            self.assertTrue(all("/" not in x.execution_identity for x in rows))

    def test_partial_failure_summary_and_collision_protection(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); root.chmod(0o700)
            fasta=root/"batch.fa"; fasta.write_text(">good\nACGT\n>bad\nACGT!\n")
            output=root/"results"
            config={"schema":USER_CONFIG_SCHEMA}
            request={"schema":"SPD_HEADLESS_REQUEST_V1","package_sha256":"x"}
            with patch("split_probe_designer.headless.load_user_config",return_value=config), \
                 patch("split_probe_designer.headless.build_internal_request",return_value=request), \
                 patch("split_probe_designer.headless.validate_request",return_value=None), \
                 patch("split_probe_designer.headless.execute",return_value={"status":"COMPLETE_ZERO","selected_count":0}):
                code=_user_command(["design","--config","c.json","--fasta",str(fasta),"--output",str(output)])
            self.assertEqual(code,15)
            summary=json.loads((output/"batch_summary.json").read_text())
            self.assertEqual([r["status"] for r in summary["records"]],["COMPLETE_ZERO","BLOCKED"])
            with patch("split_probe_designer.headless.load_user_config",return_value=config), \
                 patch("split_probe_designer.headless.build_internal_request",return_value=request), \
                 patch("split_probe_designer.headless.validate_request",return_value=None):
                self.assertEqual(_user_command(["design","--config","c","--fasta",str(fasta),"--output",str(output)]),13)


class CliAndGuiTests(unittest.TestCase):
    def test_init_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"spd_config.json"
            self.assertEqual(_user_command(["init","--output",str(path)]),0)
            self.assertEqual(json.loads(path.read_text())["schema"],USER_CONFIG_SCHEMA)
            self.assertEqual(_user_command(["init","--output",str(path)]),13)

    def test_gui_action_exists_before_any_run(self):
        from PyQt5.QtWidgets import QApplication
        from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel
        app=QApplication.instance() or QApplication([])
        with patch.object(RunConfigSelectorPanel,"refresh_from_asset_db"):
            panel=RunConfigSelectorPanel()
        self.assertEqual(panel.export_configuration_button.text(),"Export Settings...")
        self.assertEqual(
            panel.layout().itemAt(0).layout().labelForField(panel.export_configuration_button).text(),
            "CLI Batch Design",
        )
        self.assertEqual(
            panel.export_configuration_button.toolTip(),
            "Export the current probe design settings as a JSON file for batch processing "
            "with the command-line interface (CLI).",
        )
        panel.close(); self.assertIsNotNone(app)

    def test_gui_export_before_run_writes_cli_accepted_json_without_starting_run(self):
        from PyQt5.QtWidgets import QApplication
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
        app=QApplication.instance() or QApplication([])
        tab=RunSetupTab.__new__(RunSetupTab)
        config=load_config_template()
        with tempfile.TemporaryDirectory() as d:
            target=str(Path(d)/"spd_config.json")
            with patch.object(RunSetupTab,"_build_user_configuration",return_value=config), \
                 patch("split_probe_designer.ui.tabs.run_setup_tab.QFileDialog.getSaveFileName",return_value=(target,"JSON")), \
                 patch("split_probe_designer.ui.tabs.run_setup_tab.QMessageBox.information"), \
                 patch("split_probe_designer.ui.tabs.run_setup_tab.QMessageBox.critical") as critical:
                RunSetupTab._export_run_configuration(tab)
            self.assertFalse(critical.called)
            self.assertEqual(load_user_config(target,require_complete=False)["schema"],USER_CONFIG_SCHEMA)
        self.assertIsNotNone(app)

    def test_legacy_request_arguments_remain_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            request=Path(d)/"request.json"; request.write_text("{}")
            with patch("split_probe_designer.headless.execute",return_value={"status":"COMPLETE_ZERO"}):
                self.assertEqual(main(["--request",str(request),"--workspace",str(Path(d)/"w"),"--attempt-id","A"]),0)

    def test_invalid_shared_config_stops_before_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); fasta=root/"a.fa"; fasta.write_text(">a\nACGT\n")
            output=root/"results"
            with patch("split_probe_designer.headless.load_user_config",side_effect=ValueError("MISSING_CONFIG: genome")):
                self.assertEqual(_user_command(["design","--config","bad","--fasta",str(fasta),"--output",str(output)]),13)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
