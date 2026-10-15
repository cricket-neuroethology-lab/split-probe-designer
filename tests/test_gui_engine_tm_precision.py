from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtTest import QSignalSpy
from PyQt5.QtWidgets import QApplication

from split_probe_designer.application.preparation import PreparationRequest
from split_probe_designer.db.asset_db import create_design_parameter_preset, get_design_parameter_preset, get_design_run_defaults
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog, TmValueSpinBox
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class EngineAndTmPrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "assets.sqlite3"
        # A prior user's working snapshot must not contaminate this fixture.
        self.working = patch("split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json", return_value={})
        self.working.start()
        self.addCleanup(self.working.stop)

    def dialog(self, triplet=None):
        pid = "default"
        if triplet is not None:
            pid = create_design_parameter_preset(self.db, preset_name="Precision", primer3=dict(zip(("tm_min", "tm_pref", "tm_max"), triplet)))
        d = DesignParametersDialog(db_path=self.db, preset_id=pid)
        self.addCleanup(d.close)
        return d, pid

    def values(self, d):
        return tuple(w.value() for w in (d.tm_min, d.tm_pref, d.tm_max))

    def test_default_values_and_full_float_display(self):
        d, _ = self.dialog()
        self.assertEqual(self.values(d), (61.5, 64.0, 66.5))
        self.assertEqual(d.full_probe_qc_engine_combo.currentData(), "viennarna")
        value = math.nextafter(63.45678912345678, math.inf)
        d.tm_pref.setValue(value)
        self.assertEqual(float(d.tm_pref.lineEdit().text()), value)
        self.assertEqual(d._collect_sections()["primer3"]["tm_pref"], value)

    def test_all_engine_transitions_repeat_without_signal_duplication(self):
        d, _ = self.dialog()
        d.structure_alert_threshold.setValue(2.25)
        d.structure_score_reference.setValue(9.75)
        combo = d.full_probe_qc_engine_combo
        spy = QSignalSpy(combo.currentIndexChanged)
        transitions = [("viennarna", "none"), ("none", "viennarna"), ("rnastructure", "none"), ("none", "rnastructure"), ("viennarna", "rnastructure"), ("rnastructure", "viennarna")]
        for _ in range(3):
            for start, end in transitions:
                combo.setCurrentIndex(combo.findData(start))
                before = len(spy)
                combo.setCurrentIndex(combo.findData(end))
                self.assertEqual(len(spy), before + 1)
                self.assertTrue(combo.isEnabled())
                self.assertEqual(d.structure_alert_threshold.isEnabled(), end != "none")
                self.assertEqual(d.structure_score_reference.isEnabled(), end != "none")
                self.assertEqual((d.structure_alert_threshold.value(), d.structure_score_reference.value()), (2.25, 9.75))

    def test_saved_triplets_round_trip_repeated_update_and_reopen(self):
        rng = random.Random(29401)
        cases = [(61.5,64.,66.5),(58.,60.,64.),(60.123,63.456,67.789),(60.1234,63.4567,67.7891),(60.123456,63.456789,67.789123),(0.,math.nextafter(0.,1.),120.),(math.nextafter(60.,0.),63.45678912345678,math.nextafter(120.,0.))]
        cases += [tuple(sorted(rng.uniform(0.,120.) for _ in range(3))) for _ in range(20)]
        for triplet in cases:
            with self.subTest(triplet=triplet):
                d, pid = self.dialog(triplet)
                for _ in range(3):
                    self.assertEqual(self.values(d), triplet)
                    self.assertEqual(tuple(float(w.lineEdit().text()) for w in (d.tm_min,d.tm_pref,d.tm_max)), triplet)
                    d._update_current_preset()
                    saved = get_design_parameter_preset(self.db,pid)["primer3"]
                    self.assertEqual(tuple(saved[k] for k in ("tm_min","tm_pref","tm_max")),triplet)
                    d._load_selected_preset_into_editor()
                d.close()
                reopened=DesignParametersDialog(db_path=self.db,preset_id=pid)
                self.assertEqual(self.values(reopened),triplet)
                reopened.close()

    def test_explicit_text_edit_update_and_snapshot_preserve_value(self):
        d,pid=self.dialog((60.123,63.456,67.789))
        edited=63.12345678912345
        d.tm_pref.lineEdit().setText(repr(edited))
        self.assertEqual(d.tm_pref.value(),edited)
        d._update_current_preset()
        self.assertEqual(get_design_parameter_preset(self.db,pid)["primer3"]["tm_pref"],edited)
        payload=json.loads(json.dumps(d._working_snapshot_payload(),allow_nan=False))
        snapshot=RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(legacy_defaults=get_design_run_defaults(self.db),working_payload=payload)
        req=PreparationRequest(targets=(),selector_state={},design_defaults=snapshot,asset_db_path=str(self.db),history_db_path=str(Path(self.tmp.name)/"history.sqlite3"))
        self.assertEqual(req.design_defaults["primer3"]["tm_pref"],edited)
        snapshot["primer3"]["tm_pref"]=0.
        self.assertEqual(req.design_defaults["primer3"]["tm_pref"],edited)

    def test_invalid_saved_order_is_visible_and_update_is_rejected(self):
        for triplet in ((70.,60.,64.),(58.,80.,64.)):
            d,pid=self.dialog(triplet)
            self.assertEqual(self.values(d),triplet)
            with patch("split_probe_designer.ui.dialogs.design_parameters_dialog.QMessageBox.warning") as warning:
                d._update_current_preset()
                warning.assert_called_once()
            self.assertEqual(tuple(get_design_parameter_preset(self.db,pid)["primer3"][k] for k in ("tm_min","tm_pref","tm_max")),triplet)
            d.close()

    def test_nonfinite_range_and_incomplete_edits_are_rejected(self):
        d,pid=self.dialog((60.123,63.456,67.789))
        original=copy.deepcopy(get_design_parameter_preset(self.db,pid)["primer3"])
        for text in ("nan","inf","-inf","-0.01","120.00000000000001","", "unfinished"):
            d.tm_pref.lineEdit().setText(text)
            with patch("split_probe_designer.ui.dialogs.design_parameters_dialog.QMessageBox.warning") as warning:
                d._update_current_preset()
                warning.assert_called_once()
            self.assertEqual(get_design_parameter_preset(self.db,pid)["primer3"],original)
        d.tm_pref.setValue(63.456)
        self.assertTrue(d._validate_before_apply())

    def test_step_controls_keep_range_and_exact_text_roundtrip(self):
        w=TmValueSpinBox()
        for value in (0.,math.nextafter(0.,1.),63.12345678912345,120.):
            w.setValue(value)
            self.assertEqual(w.value(),value)
            self.assertEqual(float(w.lineEdit().text()),value)
        w.stepBy(1)
        self.assertEqual(w.value(),120.)
        value = 60.12345678912345
        w.setValue(value)
        w.stepBy(1)
        self.assertEqual(w.value(), value + 1.0)
        w.setValue(0.)
        w.stepBy(-1)
        self.assertEqual(w.value(),0.)
        w.close()
