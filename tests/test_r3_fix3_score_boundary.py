import copy
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker


def score_row(candidate_id="C1"):
    return dict(candidate_id=candidate_id, target_id="T1", eligible_for_ranking=1,
                selection_score=50., tm_component_score=.5, primer3_component_score=.5,
                repeat_component_score=.5, structure_component_score=None,
                structure_adjusted_score=None, structure_status="not_requested",
                score_contract_version=worker.SCORE_CONTRACT_VERSION)


def display_row(candidate_id="C1", rank=1):
    return dict(candidate_id=candidate_id, target_id="T1", eligible_for_ranking=1,
                selection_score=50., primer3_penalty=250., rank_index=rank,
                tile_start_1based=1, tile_end_1based=49, selection_reason="selected")


def insert_score(conn, rows):
    return worker._insert_candidate_score_rows(conn, rows, standalone=True)


def insert_display(conn, rows):
    return worker._insert_display_candidate_subset_rows(conn, rows, standalone=True)


class ScoreBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.conn = worker._initialize_run_db(Path(self.temp.name)/"run.sqlite3")

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def test_candidate_entire_batch_rejects_invalid_fields(self):
        cases = [("selection_score", v) for v in (None, math.nan, math.inf, -math.inf, True, False, "50", -1, 100.5)]
        cases += [("eligible_for_ranking", v) for v in (None, True, "1", 1., 0, 2)]
        cases += [(key, v) for key in ("tm_component_score", "primer3_component_score", "repeat_component_score")
                  for v in (None, math.nan, math.inf, -math.inf, True, "0.5", -0.1, 1.1)]
        cases += [(key, v) for key in ("candidate_id", "target_id") for v in (None, "", " ", 123)]
        cases += [("structure_component_score", .5), ("structure_adjusted_score", 50.),
                  ("structure_status", "completed"), ("component_weights_json", "[]"),
                  ("normalization_params_json", '{"x":NaN}'), ("stage", None),
                  ("score_contract_version", "")]
        for key, value in cases:
            bad = score_row("C2"); bad[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(worker.ScientificScoreError):
                insert_score(self.conn, [score_row(), bad])
            self.assertEqual(self.conn.execute("SELECT count(*) FROM candidate_score").fetchone()[0], 0)
        for key in ("candidate_id", "target_id", "eligible_for_ranking", "selection_score",
                    "tm_component_score", "primer3_component_score", "repeat_component_score"):
            bad = score_row("C2"); del bad[key]
            with self.subTest(missing=key), self.assertRaises(worker.ScientificScoreError):
                insert_score(self.conn, [score_row(), bad])

    def test_ineligible_null_and_zero_and_empty_remain_valid(self):
        invalid = score_row("ineligible")
        invalid.update(eligible_for_ranking=0, selection_score=None, tm_component_score=None)
        zero = score_row("zero"); zero["selection_score"] = 0
        insert_score(self.conn, [invalid, zero])
        self.assertEqual(self.conn.execute("SELECT selection_score FROM candidate_score ORDER BY rowid").fetchall(), [(None,), (0.,)])
        insert_score(self.conn, [])
        insert_display(self.conn, [])
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM candidate_score").fetchone()[0], 0)

    def test_display_entire_batch_and_nonpercentage_penalty(self):
        cases = [("selection_score", v) for v in (None, math.nan, math.inf, -math.inf, True, "50", -1, 100.5)]
        cases += [("rank_index", v) for v in (None, 0, -1, True, "2", 1)]
        cases += [("eligible_for_ranking", 0), ("candidate_id", ""), ("target_id", None), ("selection_reason", None)]
        for key, value in cases:
            bad = display_row("C2", 2); bad[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(worker.ScientificScoreError):
                insert_display(self.conn, [display_row(), bad])
            self.assertEqual(self.conn.execute("SELECT count(*) FROM display_candidate_subset").fetchone()[0], 0)
        for key in ("candidate_id", "target_id", "selection_score", "rank_index"):
            bad = display_row("C2", 2); del bad[key]
            with self.subTest(missing=key), self.assertRaises(worker.ScientificScoreError):
                insert_display(self.conn, [display_row(), bad])
        row = display_row(); row["selection_score"] = 0
        insert_display(self.conn, [row])
        self.assertEqual(self.conn.execute("SELECT primer3_penalty,selection_score FROM display_candidate_subset").fetchone(), (250., 0.))

    def test_duplicates_are_not_silently_replaced(self):
        for table, writer, row in (("candidate_score", insert_score, score_row()),
                                  ("display_candidate_subset", insert_display, display_row())):
            with self.subTest(table=table), self.assertRaises(worker.ScientificScoreError):
                writer(self.conn, [row, copy.deepcopy(row)])
            self.assertEqual(self.conn.execute("SELECT count(*) FROM "+table).fetchone()[0], 0)
            writer(self.conn, [row]); self.conn.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                writer(self.conn, [row])
            self.assertEqual(self.conn.execute("SELECT count(*) FROM "+table).fetchone()[0], 1)
            self.conn.rollback()

    def test_sql_midbatch_failure_rolls_back_only_this_batch(self):
        self.conn.execute("CREATE TABLE upstream (value INTEGER)")
        self.conn.execute("INSERT INTO upstream VALUES (7)")
        for table, writer, rows in (("candidate_score", insert_score, [score_row(), score_row("C2")]),
                                   ("display_candidate_subset", insert_display, [display_row(), display_row("C2", 2)])):
            self.conn.execute(f"CREATE TRIGGER reject_{table} BEFORE INSERT ON {table} WHEN NEW.candidate_id='C2' BEGIN SELECT RAISE(ABORT,'midbatch'); END")
            with self.subTest(table=table), self.assertRaises(sqlite3.IntegrityError):
                writer(self.conn, rows)
            self.assertEqual(self.conn.execute("SELECT count(*) FROM "+table).fetchone()[0], 0)
            self.assertEqual(self.conn.execute("SELECT value FROM upstream").fetchall(), [(7,)])
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM upstream").fetchone()[0], 0)

    def test_structure_update_domain_and_failure_null_contract(self):
        insert_score(self.conn, [score_row()])
        for value in (None, math.nan, math.inf, True, "50", -1, 100.5):
            with self.subTest(value=value), self.assertRaises(worker.ScientificScoreError):
                worker._update_candidate_score_structure_result(self.conn, candidate_id="C1", structure_status="completed", structure_component_score=.5, structure_adjusted_score=value)
        with self.assertRaises(worker.ScientificScoreError):
            worker._update_candidate_score_structure_result(self.conn, candidate_id="C1", structure_status="engine_failed", structure_adjusted_score=50)
        worker._update_candidate_score_structure_result(self.conn, candidate_id="C1", structure_status="completed", structure_component_score=0, structure_adjusted_score=0)
        worker._update_candidate_score_structure_result(self.conn, candidate_id="C1", structure_status="engine_failed")
        self.assertEqual(self.conn.execute("SELECT selection_score,structure_adjusted_score FROM candidate_score").fetchone(), (50., None))

    def test_production_score_parent_and_structure_update_row_are_required(self):
        with self.assertRaisesRegex(ValueError, "parent is missing"):
            worker._insert_candidate_score_rows(self.conn, [score_row()])
        with self.assertRaisesRegex(ValueError, "parent is missing"):
            worker._insert_display_candidate_subset_rows(self.conn, [display_row()])
        with self.assertRaisesRegex(worker.ScientificScoreError, "affected 0 rows"):
            worker._update_candidate_score_structure_result(
                self.conn,
                candidate_id="UNKNOWN",
                structure_status="completed",
                structure_component_score=.5,
                structure_adjusted_score=50,
            )

    def test_scheduler_duplicate_rejected_before_truncation(self):
        from tests.test_r3_fix2_selected_integrity import SelectedIntegrityTests
        original = worker._weighted_interval_schedule_rows
        def duplicate(rows):
            chosen = original(rows)
            return chosen + copy.deepcopy(chosen)
        with patch.object(worker, "_weighted_interval_schedule_rows", side_effect=duplicate):
            with self.assertRaises(worker.ScientificScoreError):
                SelectedIntegrityTests().select()


if __name__ == "__main__":
    unittest.main()
