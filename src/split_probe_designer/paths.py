"""Path resolution helpers for split-probe-designer.

These helpers are intentionally conservative:
- they do not create directories unless explicitly requested;
- they provide deterministic default locations;
- they normalize and validate user-provided paths.

P0010a adds compatibility aliases required by later UI patches.
"""

from __future__ import annotations

# [P0005] begin
from pathlib import Path
from typing import Optional

from split_probe_designer.constants import (
    APP_NAME,
    DEFAULT_ASSET_STORE_DIRNAME,
    DEFAULT_HISTORY_STORE_DIRNAME,
)
from split_probe_designer.isolation import active_isolation_root


def get_app_base_dir() -> Path:
    """Return the default per-user base directory for application data.

    The current implementation prefers a hidden directory under the user's
    home directory, which is simple and portable enough for the current phase.
    """
    isolation_root = active_isolation_root()
    if isolation_root is not None:
        return isolation_root / "app-data"
    return Path.home() / f".{APP_NAME}"


def get_default_asset_store_path() -> Path:
    """Return the default asset-store directory path."""
    return get_app_base_dir() / DEFAULT_ASSET_STORE_DIRNAME


def get_default_history_store_path() -> Path:
    """Return the default run-history directory path."""
    return get_app_base_dir() / DEFAULT_HISTORY_STORE_DIRNAME


def normalize_user_path(raw_path: str | Path) -> Path:
    """Normalize a user-supplied path.

    This expands `~`, removes redundant separators, and returns an absolute
    path without requiring the target to exist.
    """
    if isinstance(raw_path, Path):
        path = raw_path
    else:
        stripped = str(raw_path).strip()
        if not stripped:
            raise ValueError("Path must not be empty.")
        path = Path(stripped)
    return path.expanduser().resolve(strict=False)


def ensure_directory(path: str | Path) -> Path:
    """Create a directory if missing and return the normalized path."""
    normalized = normalize_user_path(path)
    normalized.mkdir(parents=True, exist_ok=True)
    return normalized


def resolve_store_path(
    configured_path: Optional[str | Path],
    *,
    default_path: Path,
    create: bool = False,
) -> Path:
    """Resolve either a configured store path or a provided default path.

    Args:
        configured_path: User-provided path, or None / empty string.
        default_path: Default path used when configured_path is missing.
        create: If True, ensure the resolved directory exists.
    """
    if configured_path is None or str(configured_path).strip() == "":
        resolved = default_path
    else:
        resolved = normalize_user_path(configured_path)

    if create:
        resolved.mkdir(parents=True, exist_ok=True)

    return resolved
# [P0005] end


# [P0010a] begin
def default_asset_store_dir() -> Path:
    """Compatibility alias used by later UI patches."""
    return get_default_asset_store_path()


def default_run_history_store_dir() -> Path:
    """Compatibility alias used by later UI patches."""
    return get_default_history_store_path()


def resolve_user_path(raw_path: str | Path) -> Path:
    """Compatibility alias used by later UI patches."""
    return normalize_user_path(raw_path)
# [P0010a] end
