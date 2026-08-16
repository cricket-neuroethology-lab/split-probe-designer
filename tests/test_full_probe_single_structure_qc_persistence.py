from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.db.history_db import (
    connect_history_db,
    initialize_history_db,
    list_full_probe_single_structure_qc,
    upsert_full_probe_single_structure_qc,
)


class FullProbeSingleStructureQcPersistenceTests(unittest.TestCase):
    """P311: the adapter payload (mfe_kcal_mol, structure_dot_bracket,
    paired_count, unpaired_count, paired_fraction, max_stem_bp, max_loop_nt)
    must actually round-trip through sqlite, not just be accepted as kwargs.
    """

    def test_structural_detail_fields_round_trip(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"

            upsert_full_probe_single_structure_qc(
                db_path,
                run_id="RUN_QC_TEST",
                probe_id="CAND001::P1",
                engine="viennarna",
                target_id="T001",
                probe_seq_full_sha256="deadbeef",
                self_structure_score_raw=-5.5,
                self_structure_penalty=2.5,
                self_structure_alert_level="pass",
                self_structure_summary="ok",
                score_before_self_structure=10.0,
                score_after_self_structure=12.5,
                mfe_kcal_mol=-5.5,
                structure_dot_bracket="((((....))))",
                paired_count=8,
                unpaired_count=4,
                paired_fraction=0.6667,
                max_stem_bp=4,
                max_loop_nt=4,
                is_rejected_by_self_structure=False,
                detail_json={"energy_kcal_mol": -5.5, "structure_dot_bracket": "((((....))))"},
            )

            rows = list_full_probe_single_structure_qc(db_path, run_id="RUN_QC_TEST")
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["mfe_kcal_mol"], -5.5)
            self.assertEqual(row["structure_dot_bracket"], "((((....))))")
            self.assertEqual(row["paired_count"], 8)
            self.assertEqual(row["unpaired_count"], 4)
            self.assertAlmostEqual(row["paired_fraction"], 0.6667)
            self.assertEqual(row["max_stem_bp"], 4)
            self.assertEqual(row["max_loop_nt"], 4)

    def test_table_schema_actually_has_the_seven_columns(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            initialize_history_db(db_path)
            connection = connect_history_db(db_path)
            try:
                columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(full_probe_single_structure_qc)"
                    ).fetchall()
                }
            finally:
                connection.close()
            for expected in (
                "mfe_kcal_mol",
                "structure_dot_bracket",
                "paired_count",
                "unpaired_count",
                "paired_fraction",
                "max_stem_bp",
                "max_loop_nt",
            ):
                self.assertIn(expected, columns)

    def test_pre_existing_db_missing_columns_is_migrated_on_next_write(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "old_history.sqlite3"
            # Simulate a database created before the seven columns existed.
            with sqlite3.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE full_probe_single_structure_qc (
                        full_probe_single_structure_qc_pk INTEGER PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        probe_id TEXT NOT NULL,
                        engine TEXT NOT NULL,
                        target_id TEXT,
                        probe_seq_full_sha256 TEXT NOT NULL,
                        self_structure_score_raw REAL NOT NULL,
                        self_structure_penalty REAL NOT NULL,
                        self_structure_alert_level TEXT NOT NULL,
                        self_structure_summary TEXT NOT NULL,
                        score_before_self_structure REAL NOT NULL,
                        score_after_self_structure REAL NOT NULL,
                        is_rejected_by_self_structure INTEGER NOT NULL DEFAULT 0,
                        detail_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(run_id, probe_id, engine)
                    )
                    """
                )

            upsert_full_probe_single_structure_qc(
                db_path,
                run_id="RUN_OLD_DB",
                probe_id="CAND002::P1",
                engine="rnastructure",
                target_id="T001",
                probe_seq_full_sha256="cafef00d",
                self_structure_score_raw=-3.0,
                self_structure_penalty=1.0,
                self_structure_alert_level="pass",
                self_structure_summary="ok",
                score_before_self_structure=5.0,
                score_after_self_structure=6.0,
                mfe_kcal_mol=-3.0,
                structure_dot_bracket="(...)",
                paired_count=2,
                unpaired_count=3,
                paired_fraction=0.4,
                max_stem_bp=1,
                max_loop_nt=3,
            )

            rows = list_full_probe_single_structure_qc(db_path, run_id="RUN_OLD_DB")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["structure_dot_bracket"], "(...)")
            self.assertEqual(rows[0]["paired_count"], 2)

    def test_update_on_conflict_overwrites_structural_fields(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            kwargs = dict(
                db_path=db_path,
                run_id="RUN_UPDATE",
                probe_id="CAND003::P1",
                engine="viennarna",
                target_id="T001",
                probe_seq_full_sha256="abc123",
                self_structure_score_raw=-1.0,
                self_structure_penalty=1.0,
                self_structure_alert_level="pass",
                self_structure_summary="ok",
                score_before_self_structure=1.0,
                score_after_self_structure=2.0,
            )
            upsert_full_probe_single_structure_qc(
                **kwargs, mfe_kcal_mol=-1.0, structure_dot_bracket="()", paired_count=1, unpaired_count=1,
                paired_fraction=0.5, max_stem_bp=1, max_loop_nt=1,
            )
            upsert_full_probe_single_structure_qc(
                **kwargs, mfe_kcal_mol=-9.0, structure_dot_bracket="((...))", paired_count=4, unpaired_count=3,
                paired_fraction=0.57, max_stem_bp=2, max_loop_nt=3,
            )

            rows = list_full_probe_single_structure_qc(db_path, run_id="RUN_UPDATE")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["mfe_kcal_mol"], -9.0)
            self.assertEqual(rows[0]["paired_count"], 4)


if __name__ == "__main__":
    unittest.main()
