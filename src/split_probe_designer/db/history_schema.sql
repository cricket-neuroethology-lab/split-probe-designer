-- [P0006] begin
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS run (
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

    -- [P0036] begin
    genome_resource_id TEXT,
    resolved_bowtie2_index_id TEXT,
    resolved_blast_db_id TEXT,
    source_ready INTEGER NOT NULL DEFAULT 0,
    bowtie2_ready INTEGER NOT NULL DEFAULT 0,
    blast_ready INTEGER NOT NULL DEFAULT 0,
    -- [P0036] end

    -- [P0038] begin
    score_profile_id TEXT,
    primer3_profile_id TEXT,
    sweep_preset TEXT,
    output_dir TEXT,
    -- [P0038] end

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
);

CREATE INDEX IF NOT EXISTS idx_run_run_id ON run(run_id);

-- [P0015] begin
CREATE TABLE IF NOT EXISTS run_target (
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
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_pk) REFERENCES run(run_pk) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_run_target_run_pk
ON run_target(run_pk);

CREATE INDEX IF NOT EXISTS idx_run_target_target_id
ON run_target(target_id);
-- [P0015] end

-- [P202c] begin
CREATE TABLE IF NOT EXISTS run_target_annotation (
    run_target_annotation_pk INTEGER PRIMARY KEY,
    run_pk INTEGER NOT NULL,
    target_id TEXT NOT NULL,
    annotation_type TEXT NOT NULL,
    start_1based INTEGER NOT NULL,
    end_1based INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (run_pk) REFERENCES run(run_pk) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_run_target_annotation_run_pk
ON run_target_annotation(run_pk);

CREATE INDEX IF NOT EXISTS idx_run_target_annotation_target_id
ON run_target_annotation(run_pk, target_id, sort_order);
-- [P202c] end

-- [P0024] begin
CREATE TABLE IF NOT EXISTS run_preview_snapshot (
    run_preview_snapshot_pk INTEGER PRIMARY KEY,
    run_pk INTEGER NOT NULL UNIQUE,
    preview_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_pk) REFERENCES run(run_pk) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_run_preview_snapshot_run_pk
ON run_preview_snapshot(run_pk);
-- [P0024] end
-- [P0006] end
