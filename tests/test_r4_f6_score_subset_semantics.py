from pathlib import Path
import tempfile
import unittest

from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import ProvenanceError, atomic_json, finalize_run, verify_run


def score(candidate_id, target_id="T1"):
    return {
        "candidate_id": candidate_id, "target_id": target_id,
        "eligible_for_ranking": 1, "selection_score": 50.0,
        "structure_adjusted_score": None, "structure_status": "not_requested",
        "tm_component_score": .5, "primer3_component_score": .5,
        "repeat_component_score": .5, "structure_component_score": None,
        "score_contract_version": worker.SCORE_CONTRACT_VERSION,
    }


def display(candidate_id, rank, start, end, target_id="T1"):
    return {
        "candidate_id": candidate_id, "target_id": target_id,
        "eligible_for_ranking": 1, "selection_score": 50.0,
        "primer3_penalty": 10.0, "rank_index": rank,
        "tile_start_1based": start, "tile_end_1based": end,
        "selection_reason": "selected",
    }


class R4F6ScoreSubsetSemanticsTests(unittest.TestCase):
    def build(self, root: Path):
        conn = worker._initialize_run_db(root / "run_db.sqlite3")
        identity_columns = conn.execute("PRAGMA table_info(provenance_run_identity)").fetchall()
        identity = {
            column[1]: ("r" if column[1] == "run_id"
                        else "F6_PROVENANCE_V1" if column[1] == "provenance_schema_version"
                        else "x")
            for column in identity_columns
        }
        conn.execute(
            "INSERT INTO provenance_run_identity (" + ",".join(identity) + ") VALUES (" +
            ",".join("?" for _ in identity) + ")",
            list(identity.values()),
        )
        child_columns = conn.execute("PRAGMA table_info(child_candidate)").fetchall()
        for candidate_id in ("C1", "C2"):
            child = {
                column[1]: (0 if column[2] in ("INTEGER", "REAL") else "")
                for column in child_columns
            }
            child.update(candidate_id=candidate_id, target_id="T1", anchor_id="A1")
            conn.execute(
                "INSERT INTO child_candidate (" + ",".join(child) + ") VALUES (" +
                ",".join("?" for _ in child) + ")",
                list(child.values()),
            )
        worker._insert_candidate_score_rows(conn, [score("C1"), score("C2")])
        worker._insert_display_candidate_subset_rows(
            conn, [display("C1", 1, 1, 10), display("C2", 2, 11, 20)],
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        atomic_json(root / "run_identity.json", {"run_id": "r", "run_status": "completed"})
        conn.close()

    def test_valid_new_completed_run_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.build(root)
            finalize_run(root, run_id="r", status="completed")
            self.assertEqual(verify_run(root)["scientific_database"], "VERIFIED")

    def test_failed_run_truthfully_skips_completion_semantics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.build(root)
            conn = worker._initialize_run_db(root / "run_db.sqlite3")
            conn.execute("UPDATE candidate_score SET selection_score=101 WHERE candidate_id='C1'")
            conn.commit(); conn.execute("PRAGMA wal_checkpoint(TRUNCATE)"); conn.close()
            finalize_run(root, run_id="r", status="failed")
            self.assertEqual(verify_run(root)["scientific_database"], "NOT_APPLICABLE_FAILED_RUN")

    def test_refinalized_direct_sql_forgery_is_rejected(self):
        mutations = (
            "UPDATE candidate_score SET target_id='OTHER' WHERE candidate_id='C1'",
            "UPDATE candidate_score SET selection_score=101 WHERE candidate_id='C1'",
            "UPDATE display_candidate_subset SET rank_index=1 WHERE candidate_id='C2'",
            "UPDATE display_candidate_subset SET tile_start_1based=10 WHERE candidate_id='C2'",
            "DELETE FROM candidate_score WHERE candidate_id='C1'",
        )
        for statement in mutations:
            with self.subTest(statement=statement), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.build(root)
                conn = worker._initialize_run_db(root / "run_db.sqlite3")
                conn.execute(statement)
                conn.commit(); conn.execute("PRAGMA wal_checkpoint(TRUNCATE)"); conn.close()
                with self.assertRaises(ProvenanceError):
                    finalize_run(root, run_id="r", status="completed")


if __name__ == "__main__":
    unittest.main()
