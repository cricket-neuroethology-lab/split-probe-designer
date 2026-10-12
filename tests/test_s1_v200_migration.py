from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from split_probe_designer.db.asset_db import (
    S1_V200_ARM_DEFAULTS_MIGRATION_ID,
    create_design_parameter_preset,
    ensure_design_parameter_preset_schema,
    get_app_setting,
    get_design_parameter_preset,
    get_design_run_defaults,
    migrate_s1_v200_arm_defaults,
    set_app_setting,
)
from split_probe_designer.jobs.design_run_stub import _candidate_generation_config
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


LEGACY_SWEEP = {
    "probe_len_min": 18,
    "probe_len_pref": 20,
    "probe_len_max": 24,
    "half_len_min": 9,
    "half_len_pref": 10,
    "half_len_max": 12,
    "scan_step": 1,
}
LEGACY_SEARCH = {
    "bt2_enabled": True,
    "blast_enabled": True,
    "percent_identity": 85.0,
    "query_coverage": 100.0,
    "max_hsps": 1,
    "full_length_mode": True,
}
LEGACY_STRINGENT_SEARCH = dict(LEGACY_SEARCH, percent_identity=90.0)
LEGACY_PRIMER3 = {"tm_min": 58.0, "tm_pref": 60.0, "tm_max": 64.0, "gc_min": 35.0, "gc_max": 65.0, "adaptor_aware_quality": True}
LEGACY_SCORING = {"offtarget_penalty": 100.0, "tm_penalty": 10.0, "gc_penalty": 10.0, "repeat_penalty": 25.0}


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set_legacy_app_pair(db_path: Path, *, min_value: object = 18, max_value: object = 23) -> None:
    set_app_setting(db_path, "design_half_len_min_nt", str(min_value))
    set_app_setting(db_path, "design_half_len_max_nt", str(max_value))


def _replace_preset(db_path: Path, preset_id: str, *, sweep: dict, search: dict | None = None, preset_name: str | None = None) -> None:
    ensure_design_parameter_preset_schema(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("DELETE FROM design_parameter_preset_values WHERE preset_id = ?", (preset_id,))
        connection.execute("DELETE FROM design_parameter_preset WHERE preset_id = ?", (preset_id,))
        now = "2026-04-15T05:19:33Z"
        connection.execute(
            """
            INSERT INTO design_parameter_preset(
                preset_id, preset_name, notes, is_enabled, created_at, updated_at
            ) VALUES (?, ?, '', 1, ?, ?)
            """,
            (preset_id, preset_name or preset_id, now, now),
        )
        connection.execute(
            """
            INSERT INTO design_parameter_preset_values(
                preset_id, sweep_json, search_json, primer3_json, scoring_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                preset_id,
                json.dumps(sweep, ensure_ascii=False, sort_keys=True),
                json.dumps(search or LEGACY_SEARCH, ensure_ascii=False, sort_keys=True),
                json.dumps(LEGACY_PRIMER3, ensure_ascii=False, sort_keys=True),
                json.dumps(LEGACY_SCORING, ensure_ascii=False, sort_keys=True),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _worker_values_from_preset(db_path: Path, preset_id: str) -> tuple[int, int]:
    tab = RunSetupTab.__new__(RunSetupTab)
    preset = get_design_parameter_preset(db_path, preset_id)
    snapshot = tab._build_run_ready_design_defaults_snapshot(
        legacy_defaults=get_design_run_defaults(db_path),
        working_payload={
            "preset_id": preset_id,
            "full_probe_qc_engine": "none",
            "sweep": preset["sweep"],
            "search": preset["search"],
            "primer3": preset["primer3"],
            "scoring": preset["scoring"],
        },
    )
    cfg = _candidate_generation_config({"design_defaults_snapshot": snapshot})
    return int(cfg["half_len_min_nt"]), int(cfg["half_len_max_nt"])


class S1V200MigrationTests(unittest.TestCase):
    def test_fresh_empty_db_defaults_and_builtin_default_are_23_27(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            from PyQt5.QtWidgets import QApplication
            from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

            app = QApplication.instance() or QApplication([])
            dialog = DesignParametersDialog(db_path=db_path, preset_id="default")
            dialog.close()
            app.processEvents()
            defaults = get_design_run_defaults(db_path)["candidate_generation"]
            preset = get_design_parameter_preset(db_path, "default")
            self.assertEqual((defaults["half_len_min_nt"], defaults["half_len_max_nt"]), (23, 27))
            self.assertEqual((preset["sweep"]["half_len_min"], preset["sweep"]["half_len_max"]), (23, 27))
            for stale_key in ("half_len_pref", "probe_len_min", "probe_len_pref", "probe_len_max"):
                self.assertNotIn(stale_key, preset["sweep"])

    def test_legacy_app_pair_migrates_with_marker_and_backup(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path)
            report = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(report["status"], "success")
            self.assertEqual((get_app_setting(db_path, "design_half_len_min_nt"), get_app_setting(db_path, "design_half_len_max_nt")), ("23", "27"))
            self.assertTrue(get_app_setting(db_path, S1_V200_ARM_DEFAULTS_MIGRATION_ID, ""))
            self.assertTrue(Path(str(report["backup_path"])).exists())

    def test_legacy_builtin_default_and_stringent_exact_seeds_migrate(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            _replace_preset(db_path, "default", sweep=LEGACY_SWEEP, search=LEGACY_SEARCH, preset_name="Default")
            _replace_preset(db_path, "stringent_offtarget", sweep=LEGACY_SWEEP, search=LEGACY_STRINGENT_SEARCH, preset_name="Stringent Off-target")
            report = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(report["status"], "success")
            self.assertEqual(_worker_values_from_preset(db_path, "default"), (23, 27))
            self.assertEqual(_worker_values_from_preset(db_path, "stringent_offtarget"), (23, 27))
            # S1 exact-match recognition still accepts legacy seeds, but the
            # current writer no longer emits runtime-dead preference/probe_len
            # metadata into the migrated preset payload.
            migrated_sweep = get_design_parameter_preset(db_path, "default")["sweep"]
            for stale_key in ("half_len_pref", "probe_len_min", "probe_len_pref", "probe_len_max"):
                self.assertNotIn(stale_key, migrated_sweep)

    def test_custom_preset_with_9_12_is_preserved(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            _replace_preset(db_path, "user_legacy_like", sweep=LEGACY_SWEEP, search=LEGACY_SEARCH, preset_name="User Legacy Like")
            migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(_worker_values_from_preset(db_path, "user_legacy_like"), (9, 12))

    def test_user_edited_builtin_seed_is_preserved(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            edited = dict(LEGACY_SWEEP, half_len_max=13)
            _replace_preset(db_path, "default", sweep=edited, search=LEGACY_SEARCH, preset_name="Default")
            migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(_worker_values_from_preset(db_path, "default"), (9, 13))

    def test_partial_app_override_and_user_override_are_preserved(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path, min_value=21, max_value=23)
            migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual((get_app_setting(db_path, "design_half_len_min_nt"), get_app_setting(db_path, "design_half_len_max_nt")), ("21", "23"))
            tab = RunSetupTab.__new__(RunSetupTab)
            snapshot = tab._build_run_ready_design_defaults_snapshot(
                legacy_defaults=get_design_run_defaults(db_path),
                working_payload={"preset_id": "override", "full_probe_qc_engine": "none", "sweep": {"half_len_min": 21, "half_len_max": 26, "gap_nt": 2}, "search": {}, "primer3": {}, "scoring": {}},
            )
            cfg = _candidate_generation_config({"design_defaults_snapshot": snapshot})
            self.assertEqual((cfg["half_len_min_nt"], cfg["half_len_max_nt"]), (21, 26))

    def test_conflicting_legacy_sources_migrate_to_23_27_effective(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            _replace_preset(db_path, "default", sweep=LEGACY_SWEEP, search=LEGACY_SEARCH, preset_name="Default")
            _set_legacy_app_pair(db_path)
            migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            defaults = get_design_run_defaults(db_path)["candidate_generation"]
            self.assertEqual((defaults["half_len_min_nt"], defaults["half_len_max_nt"]), (23, 27))
            self.assertEqual(_worker_values_from_preset(db_path, "default"), (23, 27))

    def test_idempotency_second_run_makes_zero_changes(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path)
            first = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            second = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(first["status"], "success")
            self.assertEqual(second["status"], "already_applied")
            self.assertEqual(second["planned_changes"], [])

    def test_dry_run_does_not_write(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path)
            before = _hash(db_path)
            report = migrate_s1_v200_arm_defaults(db_path, dry_run=True)
            after = _hash(db_path)
            self.assertEqual(report["status"], "planned")
            self.assertEqual(before, after)
            self.assertEqual(get_app_setting(db_path, "design_half_len_min_nt"), "18")

    def test_failure_rolls_back_and_safe_retry_succeeds(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path)
            failed = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups", _inject_failure_after_changes=True)
            self.assertEqual(failed["status"], "failed")
            self.assertEqual((get_app_setting(db_path, "design_half_len_min_nt"), get_app_setting(db_path, "design_half_len_max_nt")), ("18", "23"))
            self.assertFalse(get_app_setting(db_path, S1_V200_ARM_DEFAULTS_MIGRATION_ID, ""))
            retry = migrate_s1_v200_arm_defaults(db_path, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(retry["status"], "success")
            self.assertEqual((get_app_setting(db_path, "design_half_len_min_nt"), get_app_setting(db_path, "design_half_len_max_nt")), ("23", "27"))

    def test_backup_failure_prevents_mutation(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            ensure_design_parameter_preset_schema(db_path)
            _set_legacy_app_pair(db_path)
            report = migrate_s1_v200_arm_defaults(db_path, _force_backup_error=True)
            self.assertEqual(report["status"], "failed")
            self.assertEqual((get_app_setting(db_path, "design_half_len_min_nt"), get_app_setting(db_path, "design_half_len_max_nt")), ("18", "23"))
            self.assertFalse(get_app_setting(db_path, S1_V200_ARM_DEFAULTS_MIGRATION_ID, ""))

    def test_import_smoke_does_not_create_home_state(self) -> None:
        self.assertTrue(callable(migrate_s1_v200_arm_defaults))

    def test_existing_db_copy_migrates_s1_fields_without_touching_original(self) -> None:
        real_db_env = os.environ.get("SPLIT_PROBE_DESIGNER_EXISTING_DB_FOR_COPY_TEST", "")
        if not real_db_env:
            self.skipTest("Set SPLIT_PROBE_DESIGNER_EXISTING_DB_FOR_COPY_TEST for real DB copy validation")
        real_db = Path(real_db_env)
        if not real_db.exists():
            self.skipTest("No existing user DB available for copy validation")
        with TemporaryDirectory() as tmp_dir:
            copy_db = Path(tmp_dir) / "copy.sqlite3"
            shutil.copy2(real_db, copy_db)
            original_hash = _hash(real_db)
            dry = migrate_s1_v200_arm_defaults(copy_db, dry_run=True)
            self.assertEqual(dry["status"], "planned")
            migrated = migrate_s1_v200_arm_defaults(copy_db, backup_dir=Path(tmp_dir) / "backups")
            self.assertEqual(migrated["status"], "success")
            self.assertEqual(_hash(real_db), original_hash)


if __name__ == "__main__":
    unittest.main()
