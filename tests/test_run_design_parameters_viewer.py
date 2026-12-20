from __future__ import annotations

import json
import os
import unittest
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

from split_probe_designer.db.asset_db import (
    create_design_parameter_preset,
    get_run_selector_state,
    initialize_asset_db,
    set_run_selector_state,
)
from split_probe_designer.db.history_db import create_design_run_skeleton
from split_probe_designer.ui.dialogs.run_design_parameters_model import (
    apply_run_design_parameters_to_current_setup,
    can_apply_run_design_parameters,
    resolve_run_design_parameters,
    working_payload_from_run_design_parameters,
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
        "selected_annotation_mode": "none",
        "selected_sweep_preset": "default",
        "resolved_bowtie2_index_id": "bt2_a",
        "resolved_blast_db_id": "blast_a",
        "source_ready": True,
        "bowtie2_ready": True,
        "blast_ready": True,
    }


class RunDesignParametersViewerTests(unittest.TestCase):
    def test_resolves_design_parameter_snapshot_from_run_context(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            history_db = root / "history.sqlite3"
            output_dir = root / "run"
            create_design_run_skeleton(
                history_db,
                run_id="RUN_VIEWER",
                output_dir=output_dir,
                targets=[_Target("T001", "target 1", "ACGT", 4, 4, 0, 0, "ok")],
                selector_state=_selector_state(),
                annotation_rows=[
                    {
                        "target_id": "T001",
                        "annotation_type": "ORF",
                        "start_1based": 1,
                        "end_1based": 4,
                        "label": "orf",
                    }
                ],
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "run_context.json").write_text(
                json.dumps(
                    {
                        "selected_adaptor_pair_name": "pair A",
                        "design_defaults_snapshot": {
                            "design_parameter_preset_id": "loose",
                            "full_probe_qc_engine": "viennarna",
                            "sweep": {"half_len_min": 23},
                            "search": {"percent_identity": 75.0},
                            "primer3": {"tm_pref": 64.0},
                            "scoring": {"primer3_penalty_weight": 1.0},
                        },
                    }
                ),
                encoding="utf-8",
            )

            snapshot = resolve_run_design_parameters(history_db, "RUN_VIEWER")

            self.assertEqual(snapshot["run_id"], "RUN_VIEWER")
            self.assertEqual(snapshot["target_display"], "target 1")
            self.assertEqual(snapshot["adapter_display"], "pair A")
            self.assertEqual(snapshot["preset_id"], "loose")
            self.assertEqual(snapshot["full_probe_qc_engine"], "viennarna")
            self.assertEqual(snapshot["sections"]["sweep"]["half_len_min"], 23)
            self.assertEqual(snapshot["annotation_snapshot_count"], 1)

    def test_working_payload_uses_run_snapshot_sections(self) -> None:
        payload = working_payload_from_run_design_parameters(
            {
                "preset_id": "missing_preset",
                "full_probe_qc_engine": "rnastructure",
                "sections": {
                    "sweep": {"half_len_min": 20},
                    "search": {"max_hsps": 2},
                    "primer3": {"tm_min": 57.0},
                    "scoring": {"tm_penalty": 8.0},
                },
            }
        )

        self.assertEqual(payload["preset_id"], "missing_preset")
        self.assertEqual(payload["full_probe_qc_engine"], "rnastructure")
        self.assertEqual(payload["primer3"]["tm_min"], 57.0)

    def test_can_apply_when_snapshot_sections_exist_even_if_preset_missing(self) -> None:
        self.assertTrue(
            can_apply_run_design_parameters(
                {
                    "preset_id": "missing_preset",
                    "full_probe_qc_engine": "viennarna",
                    "sections": {
                        "sweep": {"half_len_min": 21},
                        "search": {},
                        "primer3": {},
                        "scoring": {},
                    },
                }
            )
        )

    def test_cannot_apply_without_editable_snapshot_sections(self) -> None:
        self.assertFalse(
            can_apply_run_design_parameters(
                {
                    "preset_id": "loose",
                    "full_probe_qc_engine": "none",
                    "has_design_snapshot": True,
                    "sections": {
                        "sweep": {},
                        "search": {},
                        "primer3": {},
                        "scoring": {},
                    },
                }
            )
        )

    def test_viewer_apply_button_enabled_for_snapshot_with_missing_preset(self) -> None:
        if find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is not available")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from split_probe_designer.ui.dialogs.run_design_parameters_viewer_dialog import (
            RunDesignParametersViewerDialog,
        )

        app = QApplication.instance() or QApplication([])
        self.addCleanup(lambda: app.processEvents())
        dialog = RunDesignParametersViewerDialog(
            snapshot={
                "preset_id": "missing_preset",
                "full_probe_qc_engine": "viennarna",
                "has_design_snapshot": True,
                "sections": {
                    "sweep": {"half_len_min": 21},
                    "search": {},
                    "primer3": {},
                    "scoring": {},
                },
            },
            asset_db_path=Path(gettempdir()) / "spd-nonexistent-assets.sqlite3",
        )
        self.addCleanup(dialog.close)

        self.assertTrue(dialog.apply_button.isEnabled())

    def test_viewer_apply_button_disabled_without_snapshot_sections(self) -> None:
        if find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is not available")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from split_probe_designer.ui.dialogs.run_design_parameters_viewer_dialog import (
            RunDesignParametersViewerDialog,
        )

        app = QApplication.instance() or QApplication([])
        self.addCleanup(lambda: app.processEvents())
        dialog = RunDesignParametersViewerDialog(
            snapshot={
                "preset_id": "loose",
                "full_probe_qc_engine": "none",
                "has_design_snapshot": True,
                "sections": {
                    "sweep": {},
                    "search": {},
                    "primer3": {},
                    "scoring": {},
                },
            },
            asset_db_path=Path(gettempdir()) / "spd-nonexistent-assets.sqlite3",
        )
        self.addCleanup(dialog.close)

        self.assertFalse(dialog.apply_button.isEnabled())

    def test_apply_preserves_working_values_when_preset_is_missing(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            asset_db = Path(tmp_dir) / "assets.sqlite3"
            initialize_asset_db(asset_db)
            set_run_selector_state(
                asset_db,
                selected_genome_id="genome_a",
                selected_adapter_library_id="",
                selected_score_profile_id="managed_in_design_parameters_dialog",
                selected_primer3_profile_id="managed_in_design_parameters_dialog",
                selected_annotation_mode="none",
                selected_sweep_preset="default",
                full_probe_qc_engine="none",
            )
            saved_payloads: list[dict[str, object]] = []

            with patch(
                "split_probe_designer.ui.dialogs.run_design_parameters_model.save_design_parameters_working_json",
                side_effect=lambda payload: saved_payloads.append(dict(payload)) or Path(tmp_dir) / "working.json",
            ):
                result = apply_run_design_parameters_to_current_setup(
                    asset_db_path=asset_db,
                    snapshot={
                        "preset_id": "missing_preset",
                        "full_probe_qc_engine": "viennarna",
                        "sections": {
                            "sweep": {"half_len_min": 21},
                            "search": {},
                            "primer3": {},
                            "scoring": {},
                        },
                    },
                )

            self.assertFalse(result["preset_available"])
            self.assertEqual(result["selector_preset_id"], "")
            self.assertEqual(saved_payloads[0]["preset_id"], "missing_preset")
            self.assertEqual(get_run_selector_state(asset_db)["selected_sweep_preset"], "")
            self.assertEqual(get_run_selector_state(asset_db)["full_probe_qc_engine"], "viennarna")

    def test_apply_sets_selector_preset_when_preset_exists(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            asset_db = Path(tmp_dir) / "assets.sqlite3"
            initialize_asset_db(asset_db)
            create_design_parameter_preset(asset_db, preset_name="Loose")

            with patch(
                "split_probe_designer.ui.dialogs.run_design_parameters_model.save_design_parameters_working_json",
                return_value=Path(tmp_dir) / "working.json",
            ):
                result = apply_run_design_parameters_to_current_setup(
                    asset_db_path=asset_db,
                    snapshot={
                        "preset_id": "loose",
                        "full_probe_qc_engine": "none",
                        "sections": {
                            "sweep": {"half_len_min": 22},
                            "search": {},
                            "primer3": {},
                            "scoring": {},
                        },
                    },
                )

            self.assertTrue(result["preset_available"])
            self.assertEqual(result["selector_preset_id"], "loose")
            self.assertEqual(get_run_selector_state(asset_db)["selected_sweep_preset"], "loose")


if __name__ == "__main__":
    unittest.main()
