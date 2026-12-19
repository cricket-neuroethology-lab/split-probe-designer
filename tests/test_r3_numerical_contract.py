import copy
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
from split_probe_designer.db import asset_db
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import verify_run
from split_probe_designer.scientific_contracts import SCORING_WEIGHTS, validate_scoring_weights
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class R3NumericalContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'asset.db'
        asset_db.initialize_asset_db(self.db)
        self.sections = asset_db.get_default_design_parameter_sections()
        self.snapshot = RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(
            legacy_defaults=asset_db.get_design_run_defaults(self.db), working_payload=None)

    def test_weights_range_at_preset_and_snapshot(self):
        for key in SCORING_WEIGHTS:
            for value in (-1, -0.01, 100.01, math.nextafter(100, math.inf), 1e308,
                          10**1000, math.nan, math.inf, -math.inf, '1', None, True):
                with self.subTest(key=key, value=value):
                    sections = copy.deepcopy(self.sections)
                    sections['scoring'][key] = value
                    with self.assertRaisesRegex(ValueError, key):
                        asset_db.create_design_parameter_preset(self.db, preset_name='bad', **sections)
                    snapshot = copy.deepcopy(self.snapshot)
                    snapshot['scoring'][key] = value
                    with self.assertRaisesRegex(ValueError, key):
                        worker._validate_run_context_preflight({'design_defaults_snapshot': snapshot})
        self.assertEqual(asset_db.list_design_parameter_presets(self.db), [])

    def test_valid_weights_and_existing_formula(self):
        for values in ([1, 1, 1, 1], [100, 100, 100, 100], [0, 2, 3.5, 0],
                       *[[int(i == j) for i in range(4)] for j in range(3)]):
            weights = dict(zip(SCORING_WEIGHTS, values))
            validate_scoring_weights(weights)
            pid = asset_db.create_design_parameter_preset(self.db, preset_name=str(values), scoring=weights)
            self.assertEqual({k: asset_db.get_design_parameter_preset(self.db, pid)['scoring'][k]
                              for k in SCORING_WEIGHTS}, weights)
            qualities = dict(zip(SCORING_WEIGHTS, [0.25, 0.5, 0.75, 1.0]))
            eligible, score, active = worker._weighted_final_score(qualities, weights, mandatory_components=())
            self.assertTrue(eligible)
            self.assertEqual(score, round(100 * sum(qualities[k] * weights[k] for k in weights) / sum(values), 4))
            self.assertEqual(active, {k: v for k, v in weights.items() if v > 0})

    def test_preset_completion_but_no_explicit_invalid_fallback(self):
        sections = copy.deepcopy(self.sections)
        del sections['search']['max_qualifying_loci']
        del sections['scoring']['tm_quality_weight']
        pid = asset_db.create_design_parameter_preset(self.db, preset_name='completed', **sections)
        saved = asset_db.get_design_parameter_preset(self.db, pid)
        self.assertEqual(saved['search']['max_qualifying_loci'], 1)
        self.assertEqual(saved['scoring']['tm_quality_weight'], 1.0)
        for value in (0, -1, 1.5, None, True, '1', math.nan, math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                asset_db.create_design_parameter_preset(self.db, preset_name='invalid', search={'max_qualifying_loci': value})
        for value in (1, 2, 3):
            asset_db.update_design_parameter_preset(self.db, pid, search={'max_qualifying_loci': value})
            self.assertEqual(asset_db.get_design_parameter_preset(self.db, pid)['search']['max_qualifying_loci'], value)
        before = asset_db.get_design_parameter_preset(self.db, pid)
        for value in (None, 1e308, -1, True):
            with self.assertRaises(ValueError):
                asset_db.update_design_parameter_preset(self.db, pid, scoring={'tm_quality_weight': value})
            self.assertEqual(asset_db.get_design_parameter_preset(self.db, pid), before)
        with self.assertRaisesRegex(ValueError, 'At least one'):
            asset_db.create_design_parameter_preset(self.db, preset_name='zero', scoring=dict.fromkeys(SCORING_WEIGHTS, 0))
        with self.assertRaisesRegex(ValueError, 'structure-only'):
            asset_db.create_design_parameter_preset(
                self.db,
                preset_name='structure-only',
                scoring=dict(zip(SCORING_WEIGHTS, (0, 0, 0, 1))),
            )

    def test_invalid_snapshots_stop_before_science_with_failure_manifest(self):
        cases = []
        for key in SCORING_WEIGHTS:
            snapshot = copy.deepcopy(self.snapshot)
            del snapshot['scoring'][key]
            cases.append(snapshot)
        snapshot = copy.deepcopy(self.snapshot)
        del snapshot['search_defaults']['blast_short']['max_qualifying_loci']
        cases.append(snapshot)
        for value in (0, -1, 1.5):
            snapshot = copy.deepcopy(self.snapshot)
            snapshot['search_defaults']['blast_short']['max_qualifying_loci'] = value
            cases.append(snapshot)
        for value in (0, 1e308, math.nan, math.inf, -math.inf, True, None, '1', 100.01):
            snapshot = copy.deepcopy(self.snapshot)
            snapshot['scoring'].update(dict.fromkeys(SCORING_WEIGHTS, value))
            cases.append(snapshot)
        for index, snapshot in enumerate(cases):
            out = self.root / str(index)
            out.mkdir()
            (out / 'run_context.json').write_text(json.dumps({'design_defaults_snapshot': snapshot}))
            with self.subTest(index=index), patch('sys.argv', ['worker', '--run-id', str(index), '--output-dir', str(out)]), patch.object(worker, '_generate_split_probe_candidates') as generation, patch.object(worker, '_tool_version_capture') as tools:
                self.assertEqual(worker.main(), 1)
                generation.assert_not_called()
                tools.assert_not_called()
            self.assertEqual(json.loads((out / 'worker_status.json').read_text())['status'], 'failed')
            self.assertEqual(verify_run(out)['status'], 'VERIFIED')
            self.assertFalse((out / 'run_db.sqlite3').exists())

    def test_nonfinite_components_are_not_clamped_or_omitted(self):
        for value in (math.nan, math.inf, -math.inf):
            calls = [lambda: worker._clamp01(value),
                     lambda: worker._tm_arm_quality(value, tm_min=58, tm_pref=60, tm_max=64),
                     lambda: worker._primer3_component_quality(value, reference_max=150),
                     lambda: worker._repeat_arm_quality(value, entropy_min=1.5),
                     lambda: worker._structure_component_quality(value, reject_threshold=8),
                     lambda: worker._weighted_final_score({'tm': value}, {'tm': 0}, mandatory_components=()),
                     lambda: worker._weighted_final_score({'tm': 1}, {'tm': value}, mandatory_components=())]
            for call in calls:
                with self.subTest(value=value), self.assertRaisesRegex(worker.ScientificScoreError, 'Non-finite'):
                    call()

    def test_scaled_weight_accumulator_and_schedule_overflow(self):
        self.assertEqual(
            worker._weighted_final_score(
                {'a': .25, 'b': .75}, {'a': 1e308, 'b': 1e308},
                mandatory_components=(),
            )[:2],
            (True, 50.0),
        )
        with self.assertRaises(worker.ScientificScoreError):
            worker._weighted_final_score({'a': 1e308}, {'a': 1}, mandatory_components=())
        with self.assertRaises(worker.ScientificScoreError):
            worker._weighted_interval_schedule_rows([
                {'tile_start_1based': 1, 'tile_end_1based': 2, 'subset_weight': 1e308},
                {'tile_start_1based': 3, 'tile_end_1based': 4, 'subset_weight': 1e308}])
        for key in ('selection_score', 'subset_weight', 'subset_penalty'):
            with self.assertRaises(worker.ScientificScoreError):
                worker._weighted_interval_schedule_rows([{key: math.nan}])

    def test_score_db_boundary_no_partial_insert_or_update(self):
        conn = worker._initialize_run_db(self.root / 'scores.db')
        self.addCleanup(conn.close)
        good = {'candidate_id': 'first', 'target_id': 't', 'selection_score': 50}
        bad = {'candidate_id': 'second', 'target_id': 't', 'selection_score': math.nan}
        with self.assertRaises(worker.ScientificScoreError):
            worker._insert_candidate_score_rows(conn, [good, bad], standalone=True)
        self.assertEqual(conn.execute('SELECT count(*) FROM candidate_score').fetchone()[0], 0)
        with self.assertRaises(worker.ScientificScoreError):
            worker._update_candidate_score_structure_result(conn, candidate_id='first', structure_status='completed', structure_adjusted_score=math.inf)

    def test_gui_invalid_stored_values_block_save_without_rewrite(self):
        dialog = DesignParametersDialog(db_path=self.db)
        self.addCleanup(dialog.close)
        module = 'split_probe_designer.ui.dialogs.design_parameters_dialog.'
        for value in (1e308, 100.01, -1, math.nan, math.inf, None, True, '1'):
            sections = copy.deepcopy(self.sections)
            sections['scoring']['tm_quality_weight'] = value
            dialog._apply_sections(sections)
            self.assertIn('tm_quality_weight', dialog._invalid_scoring_values)
            self.assertIn('Invalid stored', dialog.scoring_validation_label.text())
            with patch(module + 'QMessageBox.warning'), patch(module + 'QInputDialog.getText') as prompt, patch(module + 'create_design_parameter_preset') as create, patch(module + 'update_design_parameter_preset') as update:
                dialog._save_as_new_preset()
                dialog._update_current_preset()
                self.assertFalse(dialog._validate_before_apply())
                prompt.assert_not_called()
                create.assert_not_called()
                update.assert_not_called()
            dialog.tm_quality_weight.setValue(2)
            self.assertFalse(dialog._invalid_scoring_values)
            self.assertTrue(dialog._validate_before_apply())
        for key in SCORING_WEIGHTS:
            self.assertEqual(getattr(dialog, key).minimum(), 0)
            self.assertEqual(getattr(dialog, key).maximum(), 100)
        dialog.tm_quality_weight.setValue(100)
        with patch(module + 'QInputDialog.getText', return_value=('R3 saved GUI', True)):
            dialog._save_as_new_preset()
        saved = asset_db.get_design_parameter_preset(self.db, dialog._loaded_preset_id)
        self.assertEqual(saved['scoring']['tm_quality_weight'], 100)
        dialog._apply_sections(saved)
        self.assertEqual(dialog.tm_quality_weight.value(), 100)


if __name__ == '__main__':
    unittest.main()
