import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest

from split_probe_designer.jobs import design_run_stub as worker


class R4SeedWriterIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.conn = worker._initialize_run_db(self.root / "run.sqlite3")
        self.addCleanup(self.conn.close)
        sequence = "ACGT" * 30
        fasta = self.root / "targets.fasta"
        fasta.write_text(f">T1 target\n{sequence}\n", encoding="utf-8")
        self.conn.execute(
            "INSERT INTO target_input VALUES (?,?,?,?,?,?,?,?)",
            ("T1", "target", len(sequence), "valid", len(sequence), 0, 0, sequence),
        )
        self.conn.commit()
        result = worker._generate_split_probe_candidates(
            targets_fasta=fasta,
            run_context={"target_annotations": [], "design_defaults_snapshot": {
                "candidate_generation": {
                    "gap_nt": 2, "anchor_step_nt": 5,
                    "half_len_min_nt": 18, "half_len_max_nt": 20,
                    "gc_min_fraction": 0.0, "gc_max_fraction": 1.0,
                    "max_homopolymer_nt": 999, "low_complexity_entropy_min": 0.0,
                    "repeat_motif_min_repeats_2mer": 999,
                    "repeat_motif_min_repeats_3mer": 999,
                    "repeat_motif_min_repeats_4mer": 999,
                },
            }},
            anchor_groups_path=self.root / "anchors.tsv",
            child_candidates_path=self.root / "children.tsv",
            candidates_fasta_path=self.root / "candidates.fasta",
            candidate_summary_path=self.root / "summary.json",
        )
        self.anchor = copy.deepcopy(result["anchor_rows"][0])
        self.children = [
            copy.deepcopy(row) for row in result["child_rows"]
            if row["anchor_id"] == self.anchor["anchor_id"]
        ][:3]
        self._refresh_counts()

    def _refresh_counts(self):
        self.anchor["n_children_generated"] = len(self.children)
        self.anchor["n_children_pass_cheap"] = sum(row["pass_cheap"] for row in self.children)
        self.anchor["n_children_pass_pair"] = sum(row["pass_pair"] for row in self.children)

    def counts(self):
        return (
            self.conn.execute("SELECT count(*) FROM anchor_group").fetchone()[0],
            self.conn.execute("SELECT count(*) FROM child_candidate").fetchone()[0],
        )

    def seed(self):
        worker._seed_run_db_candidates(
            self.conn, anchor_rows=[self.anchor], child_rows=self.children,
        )

    def test_valid_batch_preserves_caller_transaction(self):
        self.conn.execute("CREATE TABLE caller_state(v INTEGER)")
        self.conn.commit()
        self.conn.execute("INSERT INTO caller_state VALUES (7)")
        self.seed()
        self.assertEqual(self.counts(), (1, 3))
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM caller_state").fetchone()[0], 0)

    def test_first_middle_last_invalid_rows_are_preflight_atomic(self):
        for index in range(3):
            rows = copy.deepcopy(self.children)
            rows[index]["left_gc_fraction"] = float("nan")
            with self.subTest(index=index), self.assertRaises(ValueError):
                worker._seed_run_db_candidates(
                    self.conn, anchor_rows=[copy.deepcopy(self.anchor)], child_rows=rows,
                )
            self.assertEqual(self.counts(), (0, 0))

    def test_exact_types_domains_coordinates_sequences_and_parents(self):
        mutations = [
            ("pass_pair", True),
            ("left_len_nt", "18"),
            ("left_start_1based", 0),
            ("left_end_1based", self.children[0]["left_end_1based"] - 1),
            ("left_seq", "N" * self.children[0]["left_len_nt"]),
            ("left_gc_fraction", 1.01),
            ("left_low_complexity_score", 4.01),
            ("anchor_id", "missing"),
            ("target_id", "missing"),
        ]
        for key, value in mutations:
            rows = copy.deepcopy(self.children)
            rows[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                worker._seed_run_db_candidates(
                    self.conn, anchor_rows=[copy.deepcopy(self.anchor)], child_rows=rows,
                )
            self.assertEqual(self.counts(), (0, 0))

    def test_duplicate_and_existing_collisions_are_rejected(self):
        duplicate = copy.deepcopy(self.children)
        duplicate[1]["candidate_id"] = duplicate[0]["candidate_id"]
        with self.assertRaisesRegex(ValueError, "Duplicate candidate_id"):
            worker._seed_run_db_candidates(
                self.conn, anchor_rows=[copy.deepcopy(self.anchor)], child_rows=duplicate,
            )
        self.seed()
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, "collision"):
            self.seed()
        self.assertEqual(self.counts(), (1, 3))

    def test_sql_trigger_failure_rolls_back_anchor_and_children_only(self):
        self.conn.execute("CREATE TABLE caller_state(v INTEGER)")
        self.conn.commit()
        self.conn.execute("INSERT INTO caller_state VALUES (11)")
        reject_id = self.children[1]["candidate_id"]
        self.conn.execute(
            "CREATE TEMP TRIGGER reject_seed BEFORE INSERT ON child_candidate "
            f"WHEN NEW.candidate_id={reject_id!r} BEGIN SELECT RAISE(ABORT,'seed fault'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.seed()
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.conn.execute("SELECT v FROM caller_state").fetchall(), [(11,)])
        self.assertTrue(self.conn.in_transaction)


if __name__ == "__main__":
    unittest.main()
