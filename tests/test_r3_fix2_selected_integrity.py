import copy
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker


class SelectedIntegrityTests(unittest.TestCase):
    def select(self):
        return worker._select_qc_candidate_subset(
            run_context={'design_defaults_snapshot': {
                'candidate_generation': {'low_complexity_entropy_min': 1.5},
                'primer3': {'tm_min': 57., 'tm_pref': 60., 'tm_max': 63.}, 'scoring': {}}},
            child_rows=[{'candidate_id': 'C1', 'target_id': 'T1',
                         'left_start_1based': 1, 'left_end_1based': 23,
                         'right_start_1based': 26, 'right_end_1based': 49,
                         'left_low_complexity_score': 3.9, 'right_low_complexity_score': 3.9}],
            candidate_primer3_rows=[{'candidate_id': 'C1', 'target_id': 'T1',
                                    'eval_status': 'completed', 'primer3_penalty': 10.,
                                    'left_tm': 60., 'right_tm': 60.}])

    def test_scheduler_return_rejects_corruption_before_coercion_or_truncation(self):
        original = worker._weighted_interval_schedule_rows
        cases = [('selection_score', v) for v in (math.nan, math.inf, -math.inf, None, '50', True, -1, 101)]
        cases += [('rank_index', v) for v in (0, -1, True, '1', None)]
        cases += [('candidate_id', ''), ('target_id', ''), ('eligible_for_ranking', 0),
                  ('primer3_penalty', None), ('subset_weight', math.nan), ('tm_component_score', 2)]
        for key, value in cases:
            def corrupt(rows):
                selected = original(rows)
                selected[0][key] = value
                return selected
            with self.subTest(key=key, value=value), patch.object(worker, '_weighted_interval_schedule_rows', side_effect=corrupt):
                with self.assertRaises(worker.ScientificScoreError):
                    self.select()
        def missing(rows):
            selected = original(rows)
            del selected[0]['selection_score']
            return selected
        with patch.object(worker, '_weighted_interval_schedule_rows', side_effect=missing):
            with self.assertRaises(worker.ScientificScoreError):
                self.select()

    def test_direct_writer_prevalidates_entire_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = worker._initialize_run_db(Path(tmp) / 'run.sqlite3')
            try:
                row = self.select()[1][0]
                for key, value in [('selection_score', v) for v in (math.nan, math.inf, -math.inf, None, '1', True)] + [
                        ('eligible_for_ranking', 0), ('rank_index', 0), ('candidate_id', ''),
                        ('primer3_penalty', None), ('tile_end_1based', 0)]:
                    bad = copy.deepcopy(row)
                    bad[key] = value
                    with self.subTest(key=key, value=value), self.assertRaises(worker.ScientificScoreError):
                        worker._insert_display_candidate_subset_rows(conn, [row, bad], standalone=True)
                    self.assertEqual(conn.execute('SELECT count(*) FROM display_candidate_subset').fetchone()[0], 0)
                worker._insert_display_candidate_subset_rows(conn, [row], standalone=True)
                self.assertEqual(conn.execute('SELECT selection_score FROM display_candidate_subset').fetchone()[0], row['selection_score'])
            finally:
                conn.close()

    def test_normal_and_empty_selection(self):
        selected, subset, summary, scores = self.select()
        self.assertEqual(len(selected), 1)
        self.assertEqual(subset[0]['rank_index'], 1)
        self.assertEqual(subset[0]['selection_score'], scores[0]['selection_score'])
        with patch.object(worker, '_weighted_interval_schedule_rows', return_value=[]):
            self.assertEqual(self.select()[1], [])


if __name__ == '__main__':
    unittest.main()
