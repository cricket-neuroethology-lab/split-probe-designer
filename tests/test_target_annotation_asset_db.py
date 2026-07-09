from __future__ import annotations

import unittest
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.db.asset_db import (
    get_design_parameter_preset,
    import_target_annotation_csv,
    list_target_annotations,
    replace_target_annotations,
)


class TargetAnnotationAssetDbTests(unittest.TestCase):
    def test_import_csv_replaces_live_annotations_by_target(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            first_csv = (
                "target_id,annotation_type,start_1based,end_1based,label\n"
                "T001,ORF,1,20,first\n"
                "T002,custom,2,5,site\n"
            )
            rows, warnings = import_target_annotation_csv(
                db_path,
                first_csv,
                target_lengths={"T001": 100, "T002": 30},
            )
            self.assertEqual(len(rows), 2)
            self.assertEqual(warnings, [])

            second_csv = (
                "target_id,annotation_type,start_1based,end_1based,label\n"
                "T001,UTR3,50,80,tail\n"
            )
            import_target_annotation_csv(
                db_path,
                second_csv,
                target_lengths={"T001": 100, "T002": 30},
            )

            t001_rows = list_target_annotations(db_path, target_id="T001")
            t002_rows = list_target_annotations(db_path, target_id="T002")

            self.assertEqual(len(t001_rows), 1)
            self.assertEqual(t001_rows[0]["annotation_type"], "UTR3")
            self.assertEqual(len(t002_rows), 1)
            self.assertEqual(t002_rows[0]["annotation_type"], "custom")

    def test_replace_can_clear_target_annotations(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            replace_target_annotations(
                db_path,
                [
                    {
                        "target_id": "T001",
                        "annotation_type": "exon",
                        "start_1based": 1,
                        "end_1based": 10,
                        "label": "",
                    }
                ],
            )
            self.assertEqual(len(list_target_annotations(db_path, target_id="T001")), 1)

            replace_target_annotations(db_path, [], target_ids={"T001"})

            self.assertEqual(list_target_annotations(db_path, target_id="T001"), [])

    def test_existing_asset_db_is_upgraded_without_losing_presets(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "old_assets.sqlite3"
            with sqlite3.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE app_setting (
                        setting_key TEXT PRIMARY KEY,
                        setting_value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE design_parameter_preset (
                        design_parameter_preset_pk INTEGER PRIMARY KEY,
                        preset_id TEXT NOT NULL UNIQUE,
                        preset_name TEXT NOT NULL,
                        notes TEXT,
                        is_enabled INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE design_parameter_preset_values (
                        design_parameter_preset_values_pk INTEGER PRIMARY KEY,
                        preset_id TEXT NOT NULL UNIQUE,
                        sweep_json TEXT NOT NULL,
                        search_json TEXT NOT NULL,
                        primer3_json TEXT NOT NULL,
                        scoring_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO design_parameter_preset (
                        preset_id, preset_name, notes, is_enabled, created_at, updated_at
                    )
                    VALUES ('legacy_preset', 'Legacy Preset', '', 1, 'old', 'old')
                    """
                )
                conn.execute(
                    """
                    INSERT INTO design_parameter_preset_values (
                        preset_id, sweep_json, search_json, primer3_json, scoring_json, created_at, updated_at
                    )
                    VALUES (
                        'legacy_preset',
                        '{"half_len_min": 9}',
                        '{"percent_identity": 85.0}',
                        '{"tm_pref": 60.0}',
                        '{"tm_penalty": 10.0}',
                        'old',
                        'old'
                    )
                    """
                )

            rows, warnings = import_target_annotation_csv(
                db_path,
                "target_id,annotation_type,start_1based,end_1based,label\nT001,ORF,1,10,orf\n",
                target_lengths={"T001": 50},
            )
            imported = list_target_annotations(db_path, target_id="T001")
            legacy_preset = get_design_parameter_preset(db_path, "legacy_preset")

            self.assertEqual(len(rows), 1)
            self.assertEqual(warnings, [])
            self.assertEqual(imported[0]["annotation_type"], "ORF")
            self.assertEqual(legacy_preset["preset_name"], "Legacy Preset")

            second_read = list_target_annotations(db_path, target_id="T001")
            self.assertEqual(second_read, imported)


if __name__ == "__main__":
    unittest.main()
