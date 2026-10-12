import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
from split_probe_designer.db import asset_db as db
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.scientific_contracts import SCORING_WEIGHTS
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class WeightPrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.asset = Path(self.temp.name) / 'assets.sqlite3'
        db.initialize_asset_db(self.asset)
        self.module = 'split_probe_designer.ui.dialogs.design_parameters_dialog.'
        with patch(self.module + 'load_design_parameters_working_json', return_value=None):
            self.dialog = DesignParametersDialog(db_path=self.asset)
        self.addCleanup(self.dialog.close)

    def test_all_weights_round_trip_preset_gui_apply_snapshot_worker(self):
        values = (0., .004, .0001, .000001, .1, .125, 1., 99.999, 100.,
                  math.nextafter(0., 1.), math.nextafter(100., 0.), 1e-300,
                  0.12345678901234568)
        for key in SCORING_WEIGHTS:
            for value in values:
                with self.subTest(key=key, value=value):
                    sections = db.get_default_design_parameter_sections()
                    sections['scoring'][key] = value
                    pid = db.create_design_parameter_preset(self.asset, preset_name=f'{key} {value}', **sections)
                    stored = db.get_design_parameter_preset(self.asset, pid)
                    self.dialog._apply_sections(stored)
                    widget = getattr(self.dialog, key)
                    self.assertEqual(float(widget.text()).hex(), value.hex())
                    self.assertEqual(widget.value().hex(), value.hex())
                    with patch(self.module + 'save_design_parameters_working_json') as save:
                        self.dialog._apply_and_close()
                    save.assert_called_once()
                    applied = json.loads(json.dumps(save.call_args.args[0]))
                    db.update_design_parameter_preset(self.asset, pid, **self.dialog._collect_sections())
                    reloaded = db.get_design_parameter_preset(self.asset, pid)
                    self.assertEqual(float(reloaded['scoring'][key]).hex(), value.hex())
                    snap = RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(
                        legacy_defaults=db.get_design_run_defaults(self.asset), working_payload=applied)
                    worker._validate_run_context_preflight({'design_defaults_snapshot': snap})
                    self.assertEqual(float(snap['scoring'][key]).hex(), value.hex())
                    effective = worker._score_contract_config({'design_defaults_snapshot': snap})
                    self.assertEqual(float(effective[key]).hex(), value.hex())

    def test_typed_precision_and_invalid_input_are_not_silently_corrected(self):
        widget = self.dialog.tm_quality_weight
        for text in ('0.004', '5e-324', '0.12345678901234568', '99.99999999999999'):
            widget.lineEdit().selectAll()
            QTest.keyClicks(widget.lineEdit(), text)
            self.assertEqual(widget.value().hex(), float(text).hex())
            self.assertTrue(self.dialog._validate_before_apply())
        for text in ('-1', 'nan', 'inf', '-inf', '100.00001', 'abc', ''):
            widget.lineEdit().setText(text)
            with patch(self.module + 'QMessageBox.warning'), patch(self.module + 'save_design_parameters_working_json') as save:
                self.assertFalse(self.dialog._validate_before_apply())
                self.dialog._apply_and_close()
                save.assert_not_called()
            self.assertEqual(widget.text(), text)
        for key in SCORING_WEIGHTS:
            getattr(self.dialog, key).setValue(0)
        with patch(self.module + 'QMessageBox.warning'):
            self.assertFalse(self.dialog._validate_before_apply())

    def test_step_and_window_event_loop(self):
        widget = self.dialog.tm_quality_weight
        widget.setValue(.004)
        widget.stepBy(1)
        self.assertEqual(widget.value(), 1.004)
        widget.setValue(100)
        widget.stepBy(1)
        self.assertEqual(widget.value(), 100)
        self.dialog.show()
        QTimer.singleShot(10, self.dialog.close)
        QTimer.singleShot(20, self.app.quit)
        self.app.exec_()


if __name__ == '__main__':
    unittest.main()
