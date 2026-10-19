from __future__ import annotations
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication
from split_probe_designer.application.preparation import PreparationRequest
from split_probe_designer.db.asset_db import create_design_parameter_preset, get_design_run_defaults
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

class TmPrecedenceSupplement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "assets.sqlite3"
        self.pid = create_design_parameter_preset(self.db, preset_name="Historical", primer3={"tm_min":58.0,"tm_pref":60.0,"tm_max":64.0})

    def values(self, dialog):
        return tuple(getattr(dialog, key).value() for key in ("tm_min","tm_pref","tm_max"))

    def test_applied_working_snapshot_restores_then_explicit_load_wins(self):
        working = {"preset_id":self.pid,"full_probe_qc_engine":"viennarna","primer3":{"tm_min":58.0,"tm_pref":62.0,"tm_max":68.0}}
        with patch("split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json", return_value=copy.deepcopy(working)):
            dialog = DesignParametersDialog(db_path=self.db,preset_id=self.pid)
        self.addCleanup(dialog.close)
        self.assertEqual(self.values(dialog),(58.0,62.0,68.0))
        dialog.load_button.click()
        self.assertEqual(self.values(dialog),(58.0,60.0,64.0))

    def test_valid_explicit_edit_snapshot_and_request_preserve_exact_floats(self):
        with patch("split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json", return_value={}):
            dialog = DesignParametersDialog(db_path=self.db,preset_id=self.pid)
        self.addCleanup(dialog.close)
        triplet=(60.123456789,63.456789123,67.789123456)
        for key,value in zip(("tm_min","tm_pref","tm_max"),triplet):
            getattr(dialog,key).lineEdit().setText(repr(value))
        self.assertEqual(self.values(dialog),triplet)
        payload=json.loads(json.dumps(dialog._working_snapshot_payload(),allow_nan=False))
        snapshot=RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(legacy_defaults=get_design_run_defaults(self.db),working_payload=payload)
        request=PreparationRequest(targets=(),selector_state={},design_defaults=snapshot,asset_db_path=str(self.db),history_db_path=str(Path(self.temp.name)/"history.sqlite3"))
        self.assertEqual(tuple(request.design_defaults["primer3"][key] for key in ("tm_min","tm_pref","tm_max")),triplet)
        snapshot["primer3"]["tm_pref"]=0.0
        self.assertEqual(request.design_defaults["primer3"]["tm_pref"],triplet[1])

if __name__ == "__main__":
    unittest.main()
