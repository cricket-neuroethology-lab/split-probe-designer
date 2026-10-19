-- [P0006] begin
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_setting (
    setting_key TEXT PRIMARY KEY,
    setting_value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS environment_config (
    environment_config_pk INTEGER PRIMARY KEY,
    config_name TEXT NOT NULL UNIQUE,
    resolution_mode TEXT NOT NULL,
    conda_executable_path TEXT,
    conda_env_name TEXT,
    env_python_path TEXT,
    auto_detect_on_startup INTEGER NOT NULL DEFAULT 1,
    last_test_status TEXT,
    last_test_message TEXT,
    last_detected_tools_json TEXT,
    profile_schema_version INTEGER,
    config_fingerprint TEXT,
    profile_json TEXT,
    verified_fingerprint TEXT,
    last_verified_at TEXT,
    validation_method TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS external_tool_config (
    external_tool_config_pk INTEGER PRIMARY KEY,
    tool_name TEXT NOT NULL UNIQUE,
    executable_path TEXT,
    resolution_mode TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    detected_version TEXT,
    last_test_status TEXT,
    last_test_message TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_external_tool_config_tool_name
ON external_tool_config(tool_name);

-- [P0017] begin
CREATE TABLE IF NOT EXISTS genome_asset (
    genome_asset_pk INTEGER PRIMARY KEY,
    genome_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'registered',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adapter_library_asset (
    adapter_library_asset_pk INTEGER PRIMARY KEY,
    adapter_library_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'registered',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS score_profile_asset (
    score_profile_asset_pk INTEGER PRIMARY KEY,
    score_profile_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'registered',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS primer3_profile_asset (
    primer3_profile_asset_pk INTEGER PRIMARY KEY,
    primer3_profile_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'registered',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_genome_asset_genome_id
ON genome_asset(genome_id);

CREATE INDEX IF NOT EXISTS idx_adapter_library_asset_library_id
ON adapter_library_asset(adapter_library_id);

CREATE INDEX IF NOT EXISTS idx_score_profile_asset_profile_id
ON score_profile_asset(score_profile_id);

CREATE INDEX IF NOT EXISTS idx_primer3_profile_asset_profile_id
ON primer3_profile_asset(primer3_profile_id);

-- [P202b] begin
CREATE TABLE IF NOT EXISTS target_annotation (
    annotation_pk INTEGER PRIMARY KEY,
    target_id TEXT NOT NULL,
    annotation_type TEXT NOT NULL,
    start_1based INTEGER NOT NULL,
    end_1based INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'csv_import',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_target_annotation_target_id
ON target_annotation(target_id);

CREATE INDEX IF NOT EXISTS idx_target_annotation_sort
ON target_annotation(target_id, sort_order, annotation_pk);
-- [P202b] end
-- [P0017] end

-- [P0006] end
