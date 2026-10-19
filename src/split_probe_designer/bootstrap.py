from __future__ import annotations

# [P0009] begin
from dataclasses import dataclass
from pathlib import Path

from split_probe_designer.constants import (
    APP_SETTINGS_DB_FILENAME,
    RUN_HISTORY_DB_FILENAME,
)
from split_probe_designer.db.asset_db import get_app_setting, initialize_asset_db
from split_probe_designer.db.history_db import initialize_history_db
from split_probe_designer.isolation import require_path_within_isolation
from split_probe_designer.paths import (
    get_default_asset_store_path,
    get_default_history_store_path,
    normalize_user_path,
    resolve_store_path,
)


@dataclass(frozen=True)
class RuntimeContext:
    asset_store_path: Path
    history_store_path: Path
    asset_db_path: Path
    history_db_path: Path


def _build_default_runtime_context() -> RuntimeContext:
    """Resolve deterministic default paths before persisted settings are read."""
    asset_store_path = resolve_store_path(
        None,
        default_path=get_default_asset_store_path(),
        create=True,
    )
    history_store_path = resolve_store_path(
        None,
        default_path=get_default_history_store_path(),
        create=True,
    )

    return RuntimeContext(
        asset_store_path=asset_store_path,
        history_store_path=history_store_path,
        asset_db_path=asset_store_path / APP_SETTINGS_DB_FILENAME,
        history_db_path=history_store_path / RUN_HISTORY_DB_FILENAME,
    )


def _read_persisted_store_paths(default_context: RuntimeContext) -> tuple[Path, Path]:
    """Read persisted store paths from the default asset database when available.

    P0009 deliberately uses the *default* asset database as the bootstrap source
    of truth. When the user changes storage paths through the UI, those values
    are written into the default asset DB. At the next startup, this function
    reads the saved values and switches the active runtime context accordingly.
    """
    initialize_asset_db(default_context.asset_db_path)

    saved_asset_store = get_app_setting(
        default_context.asset_db_path,
        "asset_store_path",
        default=str(default_context.asset_store_path),
    )
    saved_history_store = get_app_setting(
        default_context.asset_db_path,
        "run_history_store_path",
        default=str(default_context.history_store_path),
    )

    asset_store_path = require_path_within_isolation(normalize_user_path(saved_asset_store))
    history_store_path = require_path_within_isolation(normalize_user_path(saved_history_store))

    asset_store_path.mkdir(parents=True, exist_ok=True)
    history_store_path.mkdir(parents=True, exist_ok=True)

    return asset_store_path, history_store_path


def build_runtime_context() -> RuntimeContext:
    """Build the active runtime context, honoring persisted storage settings."""
    default_context = _build_default_runtime_context()
    asset_store_path, history_store_path = _read_persisted_store_paths(default_context)

    asset_db_path = asset_store_path / APP_SETTINGS_DB_FILENAME
    history_db_path = history_store_path / RUN_HISTORY_DB_FILENAME

    return RuntimeContext(
        asset_store_path=asset_store_path,
        history_store_path=history_store_path,
        asset_db_path=asset_db_path,
        history_db_path=history_db_path,
    )


def initialize_runtime_context() -> RuntimeContext:
    """Create store directories, initialize databases, and return runtime paths."""
    context = build_runtime_context()

    initialize_asset_db(context.asset_db_path)
    initialize_history_db(context.history_db_path)

    return context
# [P0009] end
