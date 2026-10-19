from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from split_probe_designer.paths import get_app_base_dir


# [P0060b-r4f-1] begin
def _utc_now_iso_z() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def get_design_parameters_state_dir() -> Path:
    return get_app_base_dir() / "state"


def get_design_parameters_working_json_path() -> Path:
    return get_design_parameters_state_dir() / "design_parameters_working.json"


def load_design_parameters_working_json() -> dict[str, Any]:
    path = get_design_parameters_working_json_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def save_design_parameters_working_json(payload: dict[str, Any]) -> Path:
    state_dir = get_design_parameters_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    path = get_design_parameters_working_json_path()

    normalized = dict(payload)
    normalized["schema_version"] = 1
    normalized["updated_at"] = _utc_now_iso_z()

    path.write_text(
        json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return path
# [P0060b-r4f-1] end
