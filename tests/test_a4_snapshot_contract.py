import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication
from split_probe_designer.db.asset_db import (
    initialize_asset_db, get_design_run_defaults, get_default_design_parameter_sections, set_app_setting,
)
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import verify_run
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class SnapshotContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'assets.sqlite3'
        initialize_asset_db(self.db)
        self.tab = RunSetupTab.__new__(RunSetupTab)

    def snapshot(self, working=None):
        return self.tab._build_run_ready_design_defaults_snapshot(
            legacy_defaults=get_design_run_defaults(self.db), working_payload=working)

    def validate(self, snapshot):
        worker._validate_run_context_preflight({'design_defaults_snapshot': snapshot})

    def test_fresh_apply_noapply_defaults_and_explicit_saved_values(self):
        sections = get_default_design_parameter_sections()
        for snap in (self.snapshot(), self.snapshot(sections)):
            self.validate(snap)
            self.assertEqual(snap['search_defaults']['blast_short']['perc_identity'], 85)
            self.assertEqual(snap['search']['percent_identity'], 85)
            self.assertEqual(snap['candidate_generation']['gc_min_fraction'], .4)
        for value in (95, 0, 91.5):
            set_app_setting(self.db, 'search_blast_perc_identity', value)
            snap = self.snapshot()
            self.validate(snap)
            self.assertEqual(snap['search']['percent_identity'], value)
            self.assertEqual(snap['search_defaults']['blast_short']['perc_identity'], value)
            self.assertEqual(self.snapshot()['search']['percent_identity'], value)

    def test_required_sections_and_nested_fields(self):
        snap = self.snapshot()
        for section in ('candidate_generation', 'search_defaults', 'primer3', 'scoring'):
            damaged = copy.deepcopy(snap); del damaged[section]
            with self.subTest(section=section), self.assertRaises(ValueError): self.validate(damaged)
        for section, key in (('candidate_generation','gap_nt'), ('candidate_generation','gc_min_fraction'),
                             ('primer3','tm_min'), ('scoring','tm_quality_weight')):
            damaged = copy.deepcopy(snap); del damaged[section][key]
            with self.subTest(key=key), self.assertRaises(ValueError): self.validate(damaged)
        for section, key in (('bowtie2','no_unaligned'), ('blast_short','qcov_hsp_perc'), ('blast_short','max_qualifying_loci')):
            damaged = copy.deepcopy(snap); del damaged['search_defaults'][section][key]
            with self.subTest(key=key), self.assertRaises(ValueError): self.validate(damaged)

    def test_conflicts_and_malformed_types(self):
        for value in (None, '23', True, -1, 1.2):
            snap = self.snapshot(); snap['candidate_generation']['half_len_min_nt'] = value
            with self.subTest(value=value), self.assertRaises(ValueError): self.validate(snap)
        for value in (float('nan'), float('inf'), '85', True, -1, 101):
            snap = self.snapshot(); snap['search_defaults']['blast_short']['perc_identity'] = value
            with self.subTest(value=value), self.assertRaises(ValueError): self.validate(snap)
        snap = self.snapshot(); snap['search']['percent_identity'] = 91
        with self.assertRaisesRegex(ValueError, 'Conflicting'): self.validate(snap)
        snap = self.snapshot(); snap['sweep']['half_len_min'] = 21
        with self.assertRaisesRegex(ValueError, 'Conflicting'): self.validate(snap)

    def test_override_and_valid_zeros(self):
        sections = get_default_design_parameter_sections()
        sections['sweep'].update(half_len_min=21, half_len_max=26, low_complexity_entropy_min=0)
        sections['primer3']['gc_min'] = 0
        # R2 supersedes only maximum-loci zero acceptance; other zeros survive.
        sections['search'].update(percent_identity=0, query_coverage=0, max_qualifying_loci=1)
        sections['scoring']['tm_quality_weight'] = 0
        snap = self.snapshot(sections); self.validate(snap)
        self.assertEqual(snap['candidate_generation']['half_len_min_nt'], 21)
        self.assertEqual(snap['candidate_generation']['gc_min_fraction'], 0)
        self.assertEqual(snap['search_defaults']['blast_short']['max_qualifying_loci'], 1)

    def test_failure_provenance_before_tools_or_generation(self):
        out = self.root/'failure'; out.mkdir()
        snap = self.snapshot(); del snap['candidate_generation']
        (out/'run_context.json').write_text(json.dumps({'design_defaults_snapshot':snap}))
        with patch('sys.argv', ['worker','--run-id','bad','--output-dir',str(out)]), \
             patch.object(worker, '_tool_version_capture') as tool, \
             patch.object(worker, '_generate_split_probe_candidates') as generate:
            self.assertEqual(worker.main(), 1)
            tool.assert_not_called(); generate.assert_not_called()
        self.assertEqual(json.loads((out/'result_stub.json').read_text())['status'], 'failed')
        self.assertEqual(verify_run(out)['status'], 'VERIFIED')


if __name__ == '__main__': unittest.main()
