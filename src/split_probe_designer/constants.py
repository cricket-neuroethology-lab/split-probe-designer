"""Application-wide constants for split-probe-designer.

This module intentionally stays small in the early phases.
It defines naming and directory defaults that are shared by path
resolution helpers and later database/bootstrap code.
"""

from __future__ import annotations

# [P0005] begin
APP_NAME = "split-probe-designer"
APP_PACKAGE_NAME = "split_probe_designer"

DEFAULT_ASSET_STORE_DIRNAME = "asset_store"
DEFAULT_HISTORY_STORE_DIRNAME = "run_history_store"

APP_SETTINGS_DB_FILENAME = "app_assets.sqlite3"
RUN_HISTORY_DB_FILENAME = "run_history.sqlite3"
# [P0005] end
