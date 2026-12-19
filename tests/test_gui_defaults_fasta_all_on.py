from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from split_probe_designer.application.native_export import DEFAULT_NATIVE_SETTINGS
from split_probe_designer.db.asset_db import (
    create_design_parameter_preset,
    get_design_parameter_preset,
)
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.dialogs.export_dialog import ExportDialog


class GuiDefaultsAndFastaAllOnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        working = patch("split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json", return_value={})
        working.start()
        self.addCleanup(working.stop)

    def test_fresh_profile_uses_owner_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "assets.sqlite3"
            dialog = DesignParametersDialog(db_path=db_path, preset_id="default")
            self.assertEqual(
                (dialog.tm_min.value(), dialog.tm_pref.value(), dialog.tm_max.value()),
                (61.5, 64.0, 66.5),
            )
            self.assertEqual(dialog.full_probe_qc_engine_combo.currentData(), "viennarna")
            self.assertEqual(
                (dialog.structure_alert_threshold.value(), dialog.structure_score_reference.value()),
                (3.0, 8.0),
            )
            self.assertEqual(
                [dialog.full_probe_qc_engine_combo.itemData(index) for index in range(3)],
                ["none", "rnastructure", "viennarna"],
            )
            dialog.close()

    def test_saved_profile_and_valid_edits_take_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "assets.sqlite3"
            preset_id = create_design_parameter_preset(
                db_path,
                preset_name="Historical",
                primer3={"tm_min": 58.0, "tm_pref": 60.0, "tm_max": 64.0},
            )
            dialog = DesignParametersDialog(db_path=db_path, preset_id=preset_id)
            self.assertEqual(
                (dialog.tm_min.value(), dialog.tm_pref.value(), dialog.tm_max.value()),
                (58.0, 60.0, 64.0),
            )
            for values in ((55.0, 60.0, 65.0), (61.0, 63.0, 67.0), (62.0, 64.5, 68.0)):
                dialog.tm_min.setValue(values[0])
                dialog.tm_pref.setValue(values[1])
                dialog.tm_max.setValue(values[2])
                self.assertEqual(
                    tuple(dialog._collect_sections()["primer3"][key] for key in ("tm_min", "tm_pref", "tm_max")),
                    values,
                )
            dialog.close()

    def test_new_preset_default_payload_matches_gui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "assets.sqlite3"
            preset_id = create_design_parameter_preset(db_path, preset_name="Fresh")
            primer3 = get_design_parameter_preset(db_path, preset_id)["primer3"]
            self.assertEqual(
                tuple(primer3[key] for key in ("tm_min", "tm_pref", "tm_max")),
                (61.5, 64.0, 66.5),
            )

    def test_six_selectable_fasta_metadata_fields_default_on(self) -> None:
        dialog = ExportDialog(
            sample_record={
                "target_name": "Target A",
                "final_rank": 1,
                "candidate_id": "C1",
                "tile_start_1based": 2,
                "tile_end_1based": 9,
                "primer3_penalty": 4.25,
            },
            displayed_count=1,
            adapter_display="Adapter A",
        )
        controls = {
            "include_target": dialog._include_target_checkbox,
            "include_rank": dialog._include_rank_checkbox,
            "include_candidate_id": dialog._include_candidate_checkbox,
            "include_tile": dialog._include_tile_checkbox,
            "include_penalty": dialog._include_penalty_checkbox,
            "include_adapter": dialog._include_adapter_checkbox,
        }
        self.assertTrue(all(control.isChecked() for control in controls.values()))
        self.assertFalse(dialog._use_normalized_target_checkbox.isChecked())
        self.assertTrue(dialog._include_arm_checkbox.isChecked())
        self.assertFalse(dialog._include_arm_checkbox.isEnabled())
        expected = ">Target A|rank=1|candidate=C1|tile=2-9|penalty=4.25|adapter=Adapter A|P1"
        self.assertEqual(dialog._build_fasta_header("P1"), expected)

        tokens = {
            "include_target": "Target A",
            "include_rank": "rank=1",
            "include_candidate_id": "candidate=C1",
            "include_tile": "tile=2-9",
            "include_penalty": "penalty=4.25",
            "include_adapter": "adapter=Adapter A",
        }
        for key, control in controls.items():
            with self.subTest(key=key):
                control.setChecked(False)
                header = dialog._build_fasta_header("P1")
                self.assertNotIn(tokens[key], header)
                self.assertTrue(header.endswith("|P1") or header == ">P1")
                control.setChecked(True)
        dialog.close()

    def test_headless_native_defaults_match_all_on_gui(self) -> None:
        self.assertEqual(
            DEFAULT_NATIVE_SETTINGS,
            {
                "scope": "all",
                "include_rank": True,
                "include_candidate_id": True,
                "include_target": True,
                "include_tile": True,
                "include_penalty": True,
                "include_adapter": True,
            },
        )


if __name__ == "__main__":
    unittest.main()
