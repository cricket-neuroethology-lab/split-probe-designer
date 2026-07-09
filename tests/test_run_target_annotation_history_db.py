from __future__ import annotations

import unittest
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.db.history_db import (
    create_design_run_skeleton,
    list_run_target_annotations,
    replace_run_target_annotation_snapshot,
    read_preview_snapshot,
)


@dataclass
class _Target:
    target_id: str
    target_name: str
    sequence: str
    length: int
    canonical_count: int
    ambiguous_count: int
    invalid_count: int
    status: str


def _selector_state() -> dict[str, object]:
    return {
        "selected_genome_id": "genome_a",
        "selected_adapter_library_id": "",
        "selected_score_profile_id": "managed_in_design_parameters_dialog",
        "selected_primer3_profile_id": "managed_in_design_parameters_dialog",
        "selected_annotation_mode": "text-file import (later)",
        "selected_sweep_preset": "default",
        "resolved_bowtie2_index_id": "bt2_a",
        "resolved_blast_db_id": "blast_a",
        "source_ready": True,
        "bowtie2_ready": True,
        "blast_ready": True,
    }


class RunTargetAnnotationHistoryDbTests(unittest.TestCase):
    def test_create_design_run_skeleton_snapshots_matching_annotations_only(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            targets = [
                _Target("T001", "target 1", "ACGT", 4, 4, 0, 0, "ok"),
            ]

            create_design_run_skeleton(
                db_path,
                run_id="RUN_ANNOTATION_TEST",
                output_dir=Path(tmp_dir) / "run",
                targets=targets,
                selector_state=_selector_state(),
                annotation_rows=[
                    {
                        "target_id": "T001",
                        "annotation_type": "ORF",
                        "start_1based": 1,
                        "end_1based": 3,
                        "label": "orf",
                        "sort_order": 2,
                    },
                    {
                        "target_id": "T999",
                        "annotation_type": "custom",
                        "start_1based": 1,
                        "end_1based": 2,
                        "label": "ignored",
                    },
                ],
            )

            rows = list_run_target_annotations(db_path, run_id="RUN_ANNOTATION_TEST")

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["target_id"], "T001")
            self.assertEqual(rows[0]["annotation_type"], "ORF")

    def test_replace_and_read_snapshot_by_target(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            targets = [_Target("T001", "target 1", "ACGT", 4, 4, 0, 0, "ok")]
            create_design_run_skeleton(
                db_path,
                run_id="RUN_REPLACE_TEST",
                output_dir=Path(tmp_dir) / "run",
                targets=targets,
                selector_state=_selector_state(),
            )

            replace_run_target_annotation_snapshot(
                db_path,
                run_id="RUN_REPLACE_TEST",
                annotations=[
                    {
                        "target_id": "T001",
                        "annotation_type": "UTR5",
                        "start_1based": 1,
                        "end_1based": 2,
                        "label": "",
                    }
                ],
            )

            rows = list_run_target_annotations(
                db_path,
                run_id="RUN_REPLACE_TEST",
                target_id="T001",
            )

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["annotation_type"], "UTR5")

    def test_existing_history_db_is_upgraded_without_losing_run_targets(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "old_history.sqlite3"
            with sqlite3.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE run (
                        run_pk INTEGER PRIMARY KEY,
                        run_id TEXT NOT NULL UNIQUE,
                        display_name TEXT,
                        genome_id TEXT NOT NULL,
                        genome_display_name TEXT,
                        genome_fasta_sha256 TEXT,
                        bowtie2_index_id TEXT,
                        bowtie2_index_prefix_snapshot TEXT,
                        blast_db_id TEXT,
                        blast_db_prefix_snapshot TEXT,
                        adapter_library_id TEXT,
                        adapter_library_name TEXT,
                        adapter_library_sha256 TEXT,
                        annotation_mode TEXT NOT NULL DEFAULT 'none',
                        run_status TEXT NOT NULL,
                        target_input_mode TEXT NOT NULL,
                        target_source_path TEXT,
                        notes TEXT,
                        started_at TEXT,
                        finished_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE run_target (
                        run_target_pk INTEGER PRIMARY KEY,
                        run_pk INTEGER NOT NULL,
                        target_id TEXT NOT NULL,
                        target_name TEXT NOT NULL,
                        sequence TEXT NOT NULL,
                        length INTEGER NOT NULL,
                        canonical_count INTEGER NOT NULL,
                        ambiguous_count INTEGER NOT NULL,
                        invalid_count INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        sort_order INTEGER NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE run_preview_snapshot (
                        run_preview_snapshot_pk INTEGER PRIMARY KEY,
                        run_pk INTEGER NOT NULL UNIQUE,
                        preview_text TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO run (
                        run_pk, run_id, display_name, genome_id, annotation_mode,
                        run_status, target_input_mode, created_at, updated_at
                    )
                    VALUES (1, 'RUN_OLD', 'Old Run', 'genome_a', 'none', 'preview_snapshot', 'old', 'old', 'old')
                    """
                )
                conn.execute(
                    """
                    INSERT INTO run_target (
                        run_pk, target_id, target_name, sequence, length,
                        canonical_count, ambiguous_count, invalid_count,
                        status, source_type, sort_order, created_at
                    )
                    VALUES (1, 'T001', 'target 1', 'ACGT', 4, 4, 0, 0, 'ok', 'old', 1, 'old')
                    """
                )
                conn.execute(
                    """
                    INSERT INTO run_preview_snapshot (run_pk, preview_text, created_at)
                    VALUES (1, 'selected_sweep_preset = legacy', 'old')
                    """
                )

            replace_run_target_annotation_snapshot(
                db_path,
                run_id="RUN_OLD",
                annotations=[
                    {
                        "target_id": "T001",
                        "annotation_type": "ORF",
                        "start_1based": 1,
                        "end_1based": 4,
                        "label": "orf",
                    }
                ],
            )
            rows = list_run_target_annotations(db_path, run_id="RUN_OLD")
            snapshot = read_preview_snapshot(db_path, run_id="RUN_OLD")

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["target_id"], "T001")
            self.assertEqual(snapshot["targets"][0]["target_id"], "T001")

            rows_again = list_run_target_annotations(db_path, run_id="RUN_OLD")
            self.assertEqual(rows_again, rows)

    def test_batch_separate_runs_keep_annotation_snapshots_separate(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            target_a = [_Target("TA", "target A", "AAAA", 4, 4, 0, 0, "ok")]
            target_b = [_Target("TB", "target B", "CCCC", 4, 4, 0, 0, "ok")]
            live_rows = [
                {
                    "target_id": "TA",
                    "annotation_type": "ORF",
                    "start_1based": 1,
                    "end_1based": 2,
                    "label": "a",
                },
                {
                    "target_id": "TB",
                    "annotation_type": "UTR3",
                    "start_1based": 3,
                    "end_1based": 4,
                    "label": "b",
                },
            ]

            create_design_run_skeleton(
                db_path,
                run_id="RUN_A",
                output_dir=Path(tmp_dir) / "run_a",
                targets=target_a,
                selector_state=_selector_state(),
                annotation_rows=live_rows,
            )
            create_design_run_skeleton(
                db_path,
                run_id="RUN_B",
                output_dir=Path(tmp_dir) / "run_b",
                targets=target_b,
                selector_state=_selector_state(),
                annotation_rows=live_rows,
            )

            rows_a = list_run_target_annotations(db_path, run_id="RUN_A")
            rows_b = list_run_target_annotations(db_path, run_id="RUN_B")

            self.assertEqual([row["target_id"] for row in rows_a], ["TA"])
            self.assertEqual([row["annotation_type"] for row in rows_a], ["ORF"])
            self.assertEqual([row["target_id"] for row in rows_b], ["TB"])
            self.assertEqual([row["annotation_type"] for row in rows_b], ["UTR3"])

    def test_snapshot_absent_returns_empty_annotations(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "history.sqlite3"
            create_design_run_skeleton(
                db_path,
                run_id="RUN_EMPTY_SNAPSHOT",
                output_dir=Path(tmp_dir) / "run",
                targets=[_Target("T001", "target 1", "ACGT", 4, 4, 0, 0, "ok")],
                selector_state=_selector_state(),
            )

            self.assertEqual(
                list_run_target_annotations(db_path, run_id="RUN_EMPTY_SNAPSHOT"),
                [],
            )


if __name__ == "__main__":
    unittest.main()
