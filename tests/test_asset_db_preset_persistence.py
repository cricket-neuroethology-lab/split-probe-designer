from __future__ import annotations

import os
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from split_probe_designer.db.asset_db import (
    create_design_parameter_preset,
    ensure_design_parameter_preset_schema,
    get_design_parameter_preset,
    get_run_selector_state,
    reconcile_run_selector_state,
    set_run_selector_state,
)


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _set_selector_preset(db_path, preset_id: str) -> None:
    set_run_selector_state(
        db_path,
        selected_genome_id="",
        selected_adapter_library_id="",
        selected_score_profile_id="managed_in_design_parameters_dialog",
        selected_primer3_profile_id="managed_in_design_parameters_dialog",
        selected_annotation_mode="none",
        selected_sweep_preset=preset_id,
        full_probe_qc_engine="none",
    )


class PresetPersistenceTests(unittest.TestCase):
    def test_reconcile_keeps_enabled_design_parameter_preset(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            preset_id = create_design_parameter_preset(
                db_path,
                preset_name="Regression Preset",
                sweep={"half_len_min": 11, "half_len_pref": 12, "half_len_max": 13},
            )
            _set_selector_preset(db_path, preset_id)

            corrected, corrected_keys = reconcile_run_selector_state(db_path)

            self.assertEqual(corrected["selected_sweep_preset"], preset_id)
            self.assertNotIn("selected_sweep_preset", corrected_keys)
            self.assertEqual(get_run_selector_state(db_path)["selected_sweep_preset"], preset_id)

    def test_reconcile_clears_disabled_design_parameter_preset(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            preset_id = create_design_parameter_preset(
                db_path,
                preset_name="Disabled Regression Preset",
                is_enabled=0,
            )
            _set_selector_preset(db_path, preset_id)

            corrected, corrected_keys = reconcile_run_selector_state(db_path)

            self.assertEqual(corrected["selected_sweep_preset"], "")
            self.assertIn("selected_sweep_preset", corrected_keys)
            self.assertEqual(get_run_selector_state(db_path)["selected_sweep_preset"], "")

    def test_save_as_new_style_preset_id_survives_reload_without_working_json(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            preset_id = create_design_parameter_preset(
                db_path,
                preset_name="Save As New Regression",
                primer3={"tm_min": 57.0, "tm_pref": 61.0, "tm_max": 66.0},
            )
            _set_selector_preset(db_path, preset_id)

            reloaded = get_run_selector_state(db_path)
            corrected, _corrected_keys = reconcile_run_selector_state(db_path)
            preset_payload = get_design_parameter_preset(db_path, preset_id)

            self.assertEqual(reloaded["selected_sweep_preset"], preset_id)
            self.assertEqual(corrected["selected_sweep_preset"], preset_id)
            self.assertEqual(preset_payload["primer3"]["tm_pref"], 61.0)

    def test_default_preset_delete_is_blocked_by_dialog(self) -> None:
        if find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is not installed in this Python environment")

        from PyQt6.QtWidgets import QApplication

        from split_probe_designer.ui.dialogs.design_parameters_dialog import (
            DesignParametersDialog,
        )

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            with patch(
                "split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json",
                return_value={},
            ):
                dialog = DesignParametersDialog(db_path=db_path, preset_id="default")
            combo_index = dialog.preset_combo.findData("default")
            self.assertGreaterEqual(combo_index, 0)
            dialog.preset_combo.setCurrentIndex(combo_index)

            with patch(
                "split_probe_designer.ui.dialogs.design_parameters_dialog.QMessageBox.warning"
            ) as warning:
                dialog._delete_current_preset()

            warning.assert_called_once()
            self.assertEqual(get_design_parameter_preset(db_path, "default")["preset_id"], "default")
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
