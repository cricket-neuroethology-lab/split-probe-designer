from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from split_probe_designer.db.asset_db import (
    get_run_selector_state,
    list_design_parameter_presets,
    set_run_selector_state,
)
from split_probe_designer.db.history_db import get_run_output_dir, list_run_target_annotations
from split_probe_designer.utils.design_parameters_state import save_design_parameters_working_json


SECTION_NAMES = ("sweep", "search", "primer3", "scoring")


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def _run_rows(history_db_path: str | Path, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    db_path = Path(history_db_path).expanduser()
    if not db_path.exists():
        return {}, []
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    try:
        run_row = connection.execute(
            """
            SELECT run_pk, run_id, display_name, run_status, genome_resource_id,
                   adapter_library_id, annotation_mode, sweep_preset, output_dir,
                   created_at, finished_at
            FROM run
            WHERE run_id = ?
            """,
            (str(run_id or "").strip(),),
        ).fetchone()
        if run_row is None:
            return {}, []
        target_rows = connection.execute(
            """
            SELECT target_id, target_name, length
            FROM run_target
            WHERE run_pk = ?
            ORDER BY run_target_pk
            """,
            (int(run_row["run_pk"]),),
        ).fetchall()
        return dict(run_row), [dict(row) for row in target_rows]
    finally:
        connection.close()


def _snapshot_from_context(run_context: dict[str, Any]) -> dict[str, Any]:
    snapshot = dict(run_context.get("design_defaults_snapshot") or {})
    if not snapshot:
        return {}
    return {
        "preset_id": str(
            snapshot.get("design_parameter_preset_id")
            or run_context.get("sweep_preset")
            or run_context.get("selected_sweep_preset")
            or ""
        ).strip(),
        "full_probe_qc_engine": str(
            snapshot.get("full_probe_qc_engine")
            or run_context.get("full_probe_qc_engine")
            or "none"
        ).strip() or "none",
        "sweep": dict(snapshot.get("sweep") or {}),
        "search": dict(snapshot.get("search") or {}),
        "primer3": dict(snapshot.get("primer3") or {}),
        "scoring": dict(snapshot.get("scoring") or {}),
        "raw_snapshot": snapshot,
    }


def resolve_run_design_parameters(
    history_db_path: str | Path,
    run_id: str,
) -> dict[str, Any]:
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        raise ValueError("run_id is required")

    run_row, target_rows = _run_rows(history_db_path, normalized_run_id)
    if not run_row:
        raise ValueError(f"run not found: {normalized_run_id}")

    output_dir = str(run_row.get("output_dir") or get_run_output_dir(history_db_path, run_id=normalized_run_id) or "")
    run_context = _read_json_file(Path(output_dir) / "run_context.json") if output_dir else {}
    snapshot = _snapshot_from_context(run_context)
    annotation_rows = list_run_target_annotations(history_db_path, run_id=normalized_run_id)

    return {
        "run_id": normalized_run_id,
        "run": run_row,
        "targets": target_rows,
        "target_display": ", ".join(
            str(row.get("target_name") or row.get("target_id") or "").strip()
            for row in target_rows
            if str(row.get("target_name") or row.get("target_id") or "").strip()
        ),
        "adapter_display": (
            str(run_context.get("selected_adaptor_pair_name") or "").strip()
            or str(run_context.get("selected_adaptor_pair_id") or "").strip()
            or str(run_row.get("adapter_library_id") or "").strip()
        ),
        "preset_id": str(snapshot.get("preset_id") or run_row.get("sweep_preset") or "").strip(),
        "full_probe_qc_engine": str(snapshot.get("full_probe_qc_engine") or "none").strip() or "none",
        "sections": {name: dict(snapshot.get(name) or {}) for name in SECTION_NAMES},
        "annotation_snapshot_count": len(annotation_rows),
        "output_dir": output_dir,
        "run_context": run_context,
        "has_design_snapshot": bool(snapshot),
    }


def working_payload_from_run_design_parameters(snapshot: dict[str, Any]) -> dict[str, Any]:
    sections = dict(snapshot.get("sections") or {})
    return {
        "preset_id": str(snapshot.get("preset_id") or "").strip(),
        "full_probe_qc_engine": str(snapshot.get("full_probe_qc_engine") or "none").strip() or "none",
        "sweep": dict(sections.get("sweep") or {}),
        "search": dict(sections.get("search") or {}),
        "primer3": dict(sections.get("primer3") or {}),
        "scoring": dict(sections.get("scoring") or {}),
    }


def can_apply_run_design_parameters(snapshot: dict[str, Any]) -> bool:
    payload = working_payload_from_run_design_parameters(snapshot)
    return any(payload.get(name) for name in SECTION_NAMES)


def apply_run_design_parameters_to_current_setup(
    *,
    asset_db_path: str | Path,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    payload = working_payload_from_run_design_parameters(snapshot)
    if not any(payload.get(name) for name in SECTION_NAMES):
        raise ValueError("run design-parameter snapshot has no editable sections")

    save_design_parameters_working_json(payload)

    preset_id = str(payload.get("preset_id") or "").strip()
    existing_preset_ids = {
        str(row.get("preset_id") or "").strip()
        for row in list_design_parameter_presets(asset_db_path, is_enabled=True)
    }
    selector_preset_id = preset_id if preset_id in existing_preset_ids else ""

    current = get_run_selector_state(asset_db_path)
    set_run_selector_state(
        asset_db_path,
        selected_genome_id=str(current.get("selected_genome_id", "") or ""),
        selected_adapter_library_id=str(current.get("selected_adapter_library_id", "") or ""),
        selected_score_profile_id=str(current.get("selected_score_profile_id", "") or ""),
        selected_primer3_profile_id=str(current.get("selected_primer3_profile_id", "") or ""),
        selected_annotation_mode=str(current.get("selected_annotation_mode", "none") or "none"),
        selected_sweep_preset=selector_preset_id,
        full_probe_qc_engine=str(payload.get("full_probe_qc_engine") or "none"),
    )

    return {
        "working_payload": payload,
        "selector_preset_id": selector_preset_id,
        "preset_available": bool(preset_id and preset_id in existing_preset_ids),
    }
