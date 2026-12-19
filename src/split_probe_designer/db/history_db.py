from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional


# [P0006] begin
def connect_history_db(db_path: str | Path) -> sqlite3.Connection:
    """Open the history database and enable foreign keys."""
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def initialize_history_db(
    db_path: str | Path,
    schema_path: Optional[str | Path] = None,
) -> Path:
    """Create the history database and apply the schema file."""
    db_file = Path(db_path).expanduser().resolve()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    if schema_path is None:
        schema_file = Path(__file__).with_name("history_schema.sql")
    else:
        schema_file = Path(schema_path).expanduser().resolve()

    if not schema_file.exists():
        raise FileNotFoundError(f"History schema file not found: {schema_file}")

    schema_sql = schema_file.read_text(encoding="utf-8")

    connection = connect_history_db(db_file)
    try:
        connection.executescript(schema_sql)
        _ensure_run_resource_columns(connection)
        _ensure_full_probe_single_structure_qc_tables(connection)
        _ensure_full_probe_pairwise_interaction_tables(connection)
        _ensure_run_target_annotation_table(connection)
        connection.commit()
    finally:
        connection.close()

    return db_file


def history_db_exists(db_path: str | Path) -> bool:
    """Return True when the history database file already exists."""
    return Path(db_path).expanduser().resolve().exists()
# [P0006] end


# [P0015] begin
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _decode_json_object(raw_value: object) -> dict[str, object]:
    if isinstance(raw_value, dict):
        return dict(raw_value)
    if raw_value in (None, ""):
        return {}
    try:
        decoded = json.loads(str(raw_value))
    except Exception:
        return {}
    if isinstance(decoded, dict):
        return decoded
    return {}


def _make_run_id() -> str:
    return datetime.now(timezone.utc).strftime("RUN_%Y%m%dT%H%M%S%fZ")


# [P202c] begin
def _ensure_run_target_annotation_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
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
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_run_target_annotation_run_pk
        ON run_target_annotation(run_pk)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_run_target_annotation_target_id
        ON run_target_annotation(run_pk, target_id, sort_order)
        """
    )

    # [P312] begin
    existing_run_annotation_columns = {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(run_target_annotation)").fetchall()
    }
    if "exclude_design" not in existing_run_annotation_columns:
        connection.execute(
            "ALTER TABLE run_target_annotation ADD COLUMN exclude_design INTEGER NOT NULL DEFAULT 0"
        )
    # [P312] end


def _insert_run_target_annotation_rows(
    connection: sqlite3.Connection,
    *,
    run_pk: int,
    annotations: Iterable[dict[str, object]],
) -> None:
    _ensure_run_target_annotation_table(connection)
    connection.execute("DELETE FROM run_target_annotation WHERE run_pk = ?", (int(run_pk),))
    for index, row in enumerate(annotations, start=1):
        target_id = str(row.get("target_id") or "").strip()
        if not target_id:
            raise ValueError("annotation target_id is required")
        annotation_type = str(row.get("annotation_type") or "").strip()
        if not annotation_type:
            raise ValueError("annotation_type is required")
        start_1based = int(row.get("start_1based") or 0)
        end_1based = int(row.get("end_1based") or 0)
        if start_1based < 1 or end_1based < start_1based:
            raise ValueError(f"invalid annotation interval for target_id={target_id}")

        connection.execute(
            """
            INSERT INTO run_target_annotation (
                run_pk,
                target_id,
                annotation_type,
                start_1based,
                end_1based,
                label,
                sort_order,
                exclude_design
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(run_pk),
                target_id,
                annotation_type,
                start_1based,
                end_1based,
                str(row.get("label") or "").strip(),
                int(row.get("sort_order") or index),
                1 if bool(row.get("exclude_design")) else 0,
            ),
        )


def replace_run_target_annotation_snapshot(
    db_path: str | Path,
    *,
    run_id: str,
    annotations: Iterable[dict[str, object]],
) -> None:
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        raise ValueError("run_id is required")

    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        row = connection.execute(
            "SELECT run_pk FROM run WHERE run_id = ?",
            (normalized_run_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"run not found: {normalized_run_id}")
        _insert_run_target_annotation_rows(
            connection,
            run_pk=int(row["run_pk"]),
            annotations=annotations,
        )
        connection.commit()
    finally:
        connection.close()


def list_run_target_annotations(
    db_path: str | Path,
    *,
    run_id: str,
    target_id: str | None = None,
) -> list[dict[str, object]]:
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        return []

    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        normalized_target_id = str(target_id or "").strip()
        target_filter = ""
        params: list[object] = [normalized_run_id]
        if normalized_target_id:
            target_filter = "AND a.target_id = ?"
            params.append(normalized_target_id)

        rows = connection.execute(
            f"""
            SELECT
                a.target_id,
                a.annotation_type,
                a.start_1based,
                a.end_1based,
                a.label,
                a.sort_order,
                a.exclude_design
            FROM run_target_annotation AS a
            JOIN run AS r
              ON r.run_pk = a.run_pk
            WHERE r.run_id = ?
              {target_filter}
            ORDER BY a.target_id, a.sort_order, a.run_target_annotation_pk
            """,
            params,
        ).fetchall()
        normalized_rows = []
        for row in rows:
            record = dict(row)
            record["exclude_design"] = bool(int(record.get("exclude_design") or 0))
            normalized_rows.append(record)
        return normalized_rows
    finally:
        connection.close()
# [P202c] end


# [P0036] begin
def _ensure_run_resource_columns(connection: sqlite3.Connection) -> None:
    existing_columns = {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(run)").fetchall()
    }
    required_columns = [
        ("genome_resource_id", "TEXT"),
        ("resolved_bowtie2_index_id", "TEXT"),
        ("resolved_blast_db_id", "TEXT"),
        ("source_ready", "INTEGER NOT NULL DEFAULT 0"),
        ("bowtie2_ready", "INTEGER NOT NULL DEFAULT 0"),
        ("blast_ready", "INTEGER NOT NULL DEFAULT 0"),
        ("score_profile_id", "TEXT"),
        ("primer3_profile_id", "TEXT"),
        ("sweep_preset", "TEXT"),
        ("output_dir", "TEXT"),
        ("batch_id", "TEXT"),
        ("batch_index", "INTEGER"),
        ("batch_total", "INTEGER"),
    ]
    for column_name, column_sql in required_columns:
        if column_name in existing_columns:
            continue
        connection.execute(f"ALTER TABLE run ADD COLUMN {column_name} {column_sql}")


def _selector_resource_fields(selector_state: dict[str, object] | None) -> dict[str, object]:
    state = selector_state or {}
    return {
        "genome_resource_id": str(state.get("selected_genome_id", "") or "").strip(),
        "resolved_bowtie2_index_id": str(state.get("resolved_bowtie2_index_id", "") or "").strip(),
        "resolved_blast_db_id": str(state.get("resolved_blast_db_id", "") or "").strip(),
        "source_ready": 1 if bool(state.get("source_ready")) else 0,
        "bowtie2_ready": 1 if bool(state.get("bowtie2_ready")) else 0,
        "blast_ready": 1 if bool(state.get("blast_ready")) else 0,
    }
# [P0036] end


# [P0060b-r3] begin
def _ensure_full_probe_single_structure_qc_tables(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS full_probe_single_structure_qc (
            full_probe_single_structure_qc_pk INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            probe_id TEXT NOT NULL,
            engine TEXT NOT NULL,
            target_id TEXT,
            probe_seq_full_sha256 TEXT NOT NULL,
            self_structure_score_raw REAL NOT NULL,
            self_structure_penalty REAL NOT NULL,
            self_structure_alert_level TEXT NOT NULL,
            self_structure_summary TEXT NOT NULL,
            score_before_self_structure REAL NOT NULL,
            score_after_self_structure REAL NOT NULL,
            is_rejected_by_self_structure INTEGER NOT NULL DEFAULT 0,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(run_id, probe_id, engine)
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_single_structure_qc_run_id
        ON full_probe_single_structure_qc(run_id)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_single_structure_qc_target_id
        ON full_probe_single_structure_qc(target_id)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_single_structure_qc_engine
        ON full_probe_single_structure_qc(engine)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_single_structure_qc_alert
        ON full_probe_single_structure_qc(self_structure_alert_level)
        """
    )

    # [P311] begin
    # These columns were added after the table's original release. The
    # adapter payload (FullProbeSingleResult) has always included them, but
    # the table/INSERT/SELECT did not, so they were silently dropped before
    # ever reaching sqlite. ALTER TABLE here backfills existing databases;
    # for brand-new databases this also fires immediately after CREATE TABLE.
    existing_structure_columns = {
        str(row["name"])
        for row in connection.execute(
            "PRAGMA table_info(full_probe_single_structure_qc)"
        ).fetchall()
    }
    structure_alter_map = {
        "mfe_kcal_mol": "ALTER TABLE full_probe_single_structure_qc ADD COLUMN mfe_kcal_mol REAL",
        "structure_dot_bracket": (
            "ALTER TABLE full_probe_single_structure_qc "
            "ADD COLUMN structure_dot_bracket TEXT NOT NULL DEFAULT ''"
        ),
        "paired_count": (
            "ALTER TABLE full_probe_single_structure_qc "
            "ADD COLUMN paired_count INTEGER NOT NULL DEFAULT 0"
        ),
        "unpaired_count": (
            "ALTER TABLE full_probe_single_structure_qc "
            "ADD COLUMN unpaired_count INTEGER NOT NULL DEFAULT 0"
        ),
        "paired_fraction": "ALTER TABLE full_probe_single_structure_qc ADD COLUMN paired_fraction REAL",
        "max_stem_bp": (
            "ALTER TABLE full_probe_single_structure_qc "
            "ADD COLUMN max_stem_bp INTEGER NOT NULL DEFAULT 0"
        ),
        "max_loop_nt": (
            "ALTER TABLE full_probe_single_structure_qc "
            "ADD COLUMN max_loop_nt INTEGER NOT NULL DEFAULT 0"
        ),
    }
    for column_name, ddl in structure_alter_map.items():
        if column_name not in existing_structure_columns:
            connection.execute(ddl)
    # [P311] end

    old_exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nupack_single_probe_qc'"
    ).fetchone()
    if old_exists:
        connection.execute(
            """
            INSERT OR IGNORE INTO full_probe_single_structure_qc (
                run_id,
                probe_id,
                engine,
                target_id,
                probe_seq_full_sha256,
                self_structure_score_raw,
                self_structure_penalty,
                self_structure_alert_level,
                self_structure_summary,
                score_before_self_structure,
                score_after_self_structure,
                is_rejected_by_self_structure,
                detail_json,
                created_at,
                updated_at
            )
            SELECT
                run_id,
                probe_id,
                'nupack_legacy',
                target_id,
                probe_seq_full_sha256,
                self_structure_score_raw,
                self_structure_penalty,
                self_structure_alert_level,
                self_structure_summary,
                score_before_self_structure,
                score_after_self_structure,
                is_rejected_by_self_structure,
                detail_json,
                created_at,
                updated_at
            FROM nupack_single_probe_qc
            """
        )


def upsert_full_probe_single_structure_qc(
    db_path: str | Path,
    *,
    run_id: str,
    probe_id: str,
    engine: str,
    target_id: str = "",
    probe_seq_full_sha256: str,
    self_structure_score_raw: float,
    self_structure_penalty: float,
    self_structure_alert_level: str,
    self_structure_summary: str,
    score_before_self_structure: float,
    score_after_self_structure: float,
    mfe_kcal_mol: float | None = None,
    structure_dot_bracket: str = "",
    paired_count: int = 0,
    unpaired_count: int = 0,
    paired_fraction: float | None = None,
    max_stem_bp: int = 0,
    max_loop_nt: int = 0,
    is_rejected_by_self_structure: bool = False,
    detail_json: dict[str, object] | str | None = None,
) -> None:
    db_file = initialize_history_db(db_path)
    now = _utc_now_iso()
    if isinstance(detail_json, str):
        detail_payload = detail_json
    else:
        detail_payload = json.dumps(detail_json or {}, ensure_ascii=False, sort_keys=True)

    connection = connect_history_db(db_file)
    try:
        connection.execute(
            """
            INSERT INTO full_probe_single_structure_qc (
                run_id,
                probe_id,
                engine,
                target_id,
                probe_seq_full_sha256,
                self_structure_score_raw,
                self_structure_penalty,
                self_structure_alert_level,
                self_structure_summary,
                score_before_self_structure,
                score_after_self_structure,
                mfe_kcal_mol,
                structure_dot_bracket,
                paired_count,
                unpaired_count,
                paired_fraction,
                max_stem_bp,
                max_loop_nt,
                is_rejected_by_self_structure,
                detail_json,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, probe_id, engine) DO UPDATE SET
                target_id = excluded.target_id,
                probe_seq_full_sha256 = excluded.probe_seq_full_sha256,
                self_structure_score_raw = excluded.self_structure_score_raw,
                self_structure_penalty = excluded.self_structure_penalty,
                self_structure_alert_level = excluded.self_structure_alert_level,
                self_structure_summary = excluded.self_structure_summary,
                score_before_self_structure = excluded.score_before_self_structure,
                score_after_self_structure = excluded.score_after_self_structure,
                mfe_kcal_mol = excluded.mfe_kcal_mol,
                structure_dot_bracket = excluded.structure_dot_bracket,
                paired_count = excluded.paired_count,
                unpaired_count = excluded.unpaired_count,
                paired_fraction = excluded.paired_fraction,
                max_stem_bp = excluded.max_stem_bp,
                max_loop_nt = excluded.max_loop_nt,
                is_rejected_by_self_structure = excluded.is_rejected_by_self_structure,
                detail_json = excluded.detail_json,
                updated_at = excluded.updated_at
            """,
            (
                str(run_id).strip(),
                str(probe_id).strip(),
                str(engine).strip() or "unknown",
                str(target_id).strip(),
                str(probe_seq_full_sha256).strip(),
                float(self_structure_score_raw),
                float(self_structure_penalty),
                str(self_structure_alert_level).strip(),
                str(self_structure_summary),
                float(score_before_self_structure),
                float(score_after_self_structure),
                None if mfe_kcal_mol is None else float(mfe_kcal_mol),
                str(structure_dot_bracket or ""),
                int(paired_count or 0),
                int(unpaired_count or 0),
                None if paired_fraction is None else float(paired_fraction),
                int(max_stem_bp or 0),
                int(max_loop_nt or 0),
                1 if bool(is_rejected_by_self_structure) else 0,
                detail_payload,
                now,
                now,
            ),
        )
        connection.commit()

        # [P311] Verify the row actually persisted with the fields we just
        # wrote, instead of silently reporting success when a future schema
        # drift (e.g. a column dropped again) would otherwise swallow data.
        verify_row = connection.execute(
            """
            SELECT mfe_kcal_mol, structure_dot_bracket, paired_count,
                   unpaired_count, paired_fraction, max_stem_bp, max_loop_nt
            FROM full_probe_single_structure_qc
            WHERE run_id = ? AND probe_id = ? AND engine = ?
            """,
            (str(run_id).strip(), str(probe_id).strip(), str(engine).strip() or "unknown"),
        ).fetchone()
        if verify_row is None:
            raise RuntimeError(
                "full_probe_single_structure_qc upsert verification failed: "
                f"no row found for run_id={run_id!r} probe_id={probe_id!r} engine={engine!r}"
            )
        if int(verify_row["paired_count"]) != int(paired_count or 0):
            raise RuntimeError(
                "full_probe_single_structure_qc upsert verification failed: "
                f"paired_count mismatch for run_id={run_id!r} probe_id={probe_id!r} "
                f"engine={engine!r} (expected {int(paired_count or 0)}, "
                f"stored {int(verify_row['paired_count'])})"
            )
    finally:
        connection.close()


def list_full_probe_single_structure_qc(
    db_path: str | Path,
    *,
    run_id: str,
    engine: str | None = None,
) -> list[dict[str, object]]:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        sql = """
            SELECT
                run_id,
                probe_id,
                engine,
                target_id,
                probe_seq_full_sha256,
                self_structure_score_raw,
                self_structure_penalty,
                self_structure_alert_level,
                self_structure_summary,
                score_before_self_structure,
                score_after_self_structure,
                mfe_kcal_mol,
                structure_dot_bracket,
                paired_count,
                unpaired_count,
                paired_fraction,
                max_stem_bp,
                max_loop_nt,
                is_rejected_by_self_structure,
                detail_json,
                created_at,
                updated_at
            FROM full_probe_single_structure_qc
            WHERE run_id = ?
        """
        params: list[object] = [str(run_id).strip()]
        if engine is not None:
            sql += " AND engine = ?"
            params.append(str(engine).strip())
        sql += " ORDER BY score_after_self_structure ASC, probe_id ASC, engine ASC"
        rows = connection.execute(sql, params).fetchall()
        normalized_rows: list[dict[str, object]] = []
        for row in rows:
            record = dict(row)
            record["detail_json"] = _decode_json_object(record.get("detail_json"))
            record["is_rejected_by_self_structure"] = bool(
                int(record.get("is_rejected_by_self_structure") or 0)
            )
            normalized_rows.append(record)
        return normalized_rows
    finally:
        connection.close()


def delete_full_probe_single_structure_qc(
    db_path: str | Path,
    *,
    run_id: str,
    engine: str | None = None,
) -> None:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        if engine is None:
            connection.execute(
                "DELETE FROM full_probe_single_structure_qc WHERE run_id = ?",
                (str(run_id).strip(),),
            )
        else:
            connection.execute(
                "DELETE FROM full_probe_single_structure_qc WHERE run_id = ? AND engine = ?",
                (str(run_id).strip(), str(engine).strip()),
            )
        connection.commit()
    finally:
        connection.close()


def _ensure_nupack_single_probe_qc_tables(connection: sqlite3.Connection) -> None:
    _ensure_full_probe_single_structure_qc_tables(connection)


def upsert_nupack_single_probe_qc(
    db_path: str | Path,
    *,
    run_id: str,
    probe_id: str,
    target_id: str = "",
    probe_seq_full_sha256: str,
    self_structure_score_raw: float,
    self_structure_penalty: float,
    self_structure_alert_level: str,
    self_structure_summary: str,
    score_before_self_structure: float,
    score_after_self_structure: float,
    is_rejected_by_self_structure: bool,
    detail_json: dict[str, object] | str | None = None,
) -> None:
    upsert_full_probe_single_structure_qc(
        db_path,
        run_id=run_id,
        probe_id=probe_id,
        engine="nupack_legacy",
        target_id=target_id,
        probe_seq_full_sha256=probe_seq_full_sha256,
        self_structure_score_raw=self_structure_score_raw,
        self_structure_penalty=self_structure_penalty,
        self_structure_alert_level=self_structure_alert_level,
        self_structure_summary=self_structure_summary,
        score_before_self_structure=score_before_self_structure,
        score_after_self_structure=score_after_self_structure,
        is_rejected_by_self_structure=is_rejected_by_self_structure,
        detail_json=detail_json,
    )


def list_nupack_single_probe_qc(
    db_path: str | Path,
    *,
    run_id: str,
) -> list[dict[str, object]]:
    return list_full_probe_single_structure_qc(
        db_path,
        run_id=run_id,
        engine="nupack_legacy",
    )


def delete_nupack_single_probe_qc(
    db_path: str | Path,
    *,
    run_id: str,
) -> None:
    delete_full_probe_single_structure_qc(
        db_path,
        run_id=run_id,
        engine="nupack_legacy",
    )
# [P0060b-r3] end




# [P0060b-r5c-2] begin
def _ensure_full_probe_pairwise_interaction_tables(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS full_probe_pairwise_interaction (
            full_probe_pairwise_interaction_pk INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            probe_id_a TEXT NOT NULL,
            probe_id_b TEXT NOT NULL,
            engine TEXT NOT NULL,
            target_id_a TEXT,
            target_id_b TEXT,
            interaction_score_raw REAL NOT NULL,
            alert_level TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(run_id, probe_id_a, probe_id_b, engine)
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_pairwise_interaction_run_id
        ON full_probe_pairwise_interaction(run_id)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_pairwise_interaction_engine
        ON full_probe_pairwise_interaction(engine)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_probe_pairwise_interaction_alert
        ON full_probe_pairwise_interaction(alert_level)
        """
    )


def upsert_full_probe_pairwise_interaction(
    db_path: str | Path,
    *,
    run_id: str,
    probe_id_a: str,
    probe_id_b: str,
    engine: str,
    target_id_a: str = "",
    target_id_b: str = "",
    interaction_score_raw: float,
    alert_level: str,
    summary: str,
    detail_json: dict[str, object] | str | None = None,
) -> None:
    db_file = initialize_history_db(db_path)
    now = _utc_now_iso()
    if isinstance(detail_json, str):
        detail_payload = detail_json
    else:
        detail_payload = json.dumps(detail_json or {}, ensure_ascii=False, sort_keys=True)

    probe_a = str(probe_id_a).strip()
    probe_b = str(probe_id_b).strip()
    if not probe_a:
        raise ValueError("probe_id_a is required")
    if not probe_b:
        raise ValueError("probe_id_b is required")

    if probe_a <= probe_b:
        norm_a, norm_b = probe_a, probe_b
        norm_target_a, norm_target_b = str(target_id_a).strip(), str(target_id_b).strip()
    else:
        norm_a, norm_b = probe_b, probe_a
        norm_target_a, norm_target_b = str(target_id_b).strip(), str(target_id_a).strip()

    connection = connect_history_db(db_file)
    try:
        connection.execute(
            """
            INSERT INTO full_probe_pairwise_interaction (
                run_id,
                probe_id_a,
                probe_id_b,
                engine,
                target_id_a,
                target_id_b,
                interaction_score_raw,
                alert_level,
                summary,
                detail_json,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, probe_id_a, probe_id_b, engine) DO UPDATE SET
                target_id_a = excluded.target_id_a,
                target_id_b = excluded.target_id_b,
                interaction_score_raw = excluded.interaction_score_raw,
                alert_level = excluded.alert_level,
                summary = excluded.summary,
                detail_json = excluded.detail_json,
                updated_at = excluded.updated_at
            """,
            (
                str(run_id).strip(),
                norm_a,
                norm_b,
                str(engine).strip() or "unknown",
                norm_target_a,
                norm_target_b,
                float(interaction_score_raw),
                str(alert_level).strip(),
                str(summary),
                detail_payload,
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def list_full_probe_pairwise_interaction(
    db_path: str | Path,
    *,
    run_id: str,
    engine: str | None = None,
) -> list[dict[str, object]]:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        sql = """
            SELECT
                run_id,
                probe_id_a,
                probe_id_b,
                engine,
                target_id_a,
                target_id_b,
                interaction_score_raw,
                alert_level,
                summary,
                detail_json,
                created_at,
                updated_at
            FROM full_probe_pairwise_interaction
            WHERE run_id = ?
        """
        params: list[object] = [str(run_id).strip()]
        if engine is not None:
            sql += " AND engine = ?"
            params.append(str(engine).strip())
        sql += " ORDER BY interaction_score_raw DESC, probe_id_a ASC, probe_id_b ASC, engine ASC"
        rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def delete_full_probe_pairwise_interaction(
    db_path: str | Path,
    *,
    run_id: str,
    engine: str | None = None,
) -> None:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        if engine is None:
            connection.execute(
                "DELETE FROM full_probe_pairwise_interaction WHERE run_id = ?",
                (str(run_id).strip(),),
            )
        else:
            connection.execute(
                "DELETE FROM full_probe_pairwise_interaction WHERE run_id = ? AND engine = ?",
                (str(run_id).strip(), str(engine).strip()),
            )
        connection.commit()
    finally:
        connection.close()
# [P0060b-r5c-2] end

def save_loaded_targets_snapshot(
    db_path: str | Path,
    targets: Iterable[object],
    *,
    selector_state: dict[str, object] | None = None,
    display_name: str = "",
    target_input_mode: str = "target_input_skeleton",
    notes: str = "Saved from Run Setup skeleton.",
) -> str:
    """Persist the currently loaded targets as a draft run snapshot."""
    db_file = initialize_history_db(db_path)
    run_id = _make_run_id()
    now = _utc_now_iso()

    records = list(targets)
    if not records:
        raise ValueError("No targets available to save.")

    resolved_display_name = display_name.strip() or run_id
    resource_fields = _selector_resource_fields(selector_state)
    selected_genome_id = str(resource_fields["genome_resource_id"] or "").strip()

    connection = connect_history_db(db_file)
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO run (
                run_id,
                display_name,
                genome_id,
                genome_display_name,
                genome_fasta_sha256,
                bowtie2_index_id,
                bowtie2_index_prefix_snapshot,
                blast_db_id,
                blast_db_prefix_snapshot,
                genome_resource_id,
                resolved_bowtie2_index_id,
                resolved_blast_db_id,
                source_ready,
                bowtie2_ready,
                blast_ready,
                adapter_library_id,
                adapter_library_name,
                adapter_library_sha256,
                annotation_mode,
                run_status,
                target_input_mode,
                target_source_path,
                notes,
                started_at,
                finished_at,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                resolved_display_name,
                selected_genome_id or "UNSET",
                "",
                "",
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                "",
                str(resource_fields["resolved_blast_db_id"] or ""),
                "",
                selected_genome_id,
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                str(resource_fields["resolved_blast_db_id"] or ""),
                int(resource_fields["source_ready"]),
                int(resource_fields["bowtie2_ready"]),
                int(resource_fields["blast_ready"]),
                "",
                "",
                "",
                "none",
                "draft",
                target_input_mode,
                "",
                notes,
                None,
                None,
                now,
                now,
            ),
        )
        run_pk = int(cursor.lastrowid)

        for sort_order, record in enumerate(records, start=1):
            cursor.execute(
                """
                INSERT INTO run_target (
                    run_pk,
                    target_id,
                    target_name,
                    sequence,
                    length,
                    canonical_count,
                    ambiguous_count,
                    invalid_count,
                    status,
                    source_type,
                    sort_order,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_pk,
                    str(getattr(record, "target_id")),
                    str(getattr(record, "target_name")),
                    str(getattr(record, "sequence")),
                    int(getattr(record, "length")),
                    int(getattr(record, "canonical_count")),
                    int(getattr(record, "ambiguous_count")),
                    int(getattr(record, "invalid_count")),
                    str(getattr(record, "status")),
                    "loaded_target_snapshot",
                    sort_order,
                    now,
                ),
            )

        connection.commit()
    finally:
        connection.close()

    return run_id
# [P0015] end


# [P0024] begin
def save_preview_setup_snapshot(
    db_path: str | Path,
    targets: Iterable[object],
    *,
    selector_state: dict[str, object],
    preview_text: str,
    display_name: str = "Preview setup snapshot",
    target_input_mode: str = "preview_setup_skeleton",
    notes: str = "Saved from Preview Setup skeleton.",
) -> str:
    """Persist the current previewable setup into run_history as a preview snapshot."""
    db_file = initialize_history_db(db_path)
    run_id = _make_run_id()
    now = _utc_now_iso()

    records = list(targets)
    if not records:
        raise ValueError("No targets available to save preview snapshot.")

    selected_genome_id = str(selector_state.get("selected_genome_id", "") or "").strip()
    selected_adapter_library_id = str(selector_state.get("selected_adapter_library_id", "") or "").strip()
    selected_score_profile_id = str(selector_state.get("selected_score_profile_id", "") or "").strip()
    selected_primer3_profile_id = str(selector_state.get("selected_primer3_profile_id", "") or "").strip()
    selected_annotation_mode = str(selector_state.get("selected_annotation_mode", "none") or "none").strip()
    resource_fields = _selector_resource_fields(selector_state)

    if not selected_genome_id:
        raise ValueError("selected_genome_id is required for preview snapshot.")
    if not selected_adapter_library_id:
        raise ValueError("selected_adapter_library_id is required for preview snapshot.")
    if not selected_score_profile_id:
        raise ValueError("selected_score_profile_id is required for preview snapshot.")
    if not selected_primer3_profile_id:
        raise ValueError("selected_primer3_profile_id is required for preview snapshot.")

    resolved_display_name = display_name.strip() or run_id
    preview_body = str(preview_text or "").strip()
    if not preview_body:
        raise ValueError("preview_text must not be empty.")

    connection = connect_history_db(db_file)
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO run (
                run_id,
                display_name,
                genome_id,
                genome_display_name,
                genome_fasta_sha256,
                bowtie2_index_id,
                bowtie2_index_prefix_snapshot,
                blast_db_id,
                blast_db_prefix_snapshot,
                genome_resource_id,
                resolved_bowtie2_index_id,
                resolved_blast_db_id,
                source_ready,
                bowtie2_ready,
                blast_ready,
                adapter_library_id,
                adapter_library_name,
                adapter_library_sha256,
                annotation_mode,
                run_status,
                target_input_mode,
                target_source_path,
                notes,
                started_at,
                finished_at,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                resolved_display_name,
                selected_genome_id,
                "",
                "",
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                "",
                str(resource_fields["resolved_blast_db_id"] or ""),
                "",
                selected_genome_id,
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                str(resource_fields["resolved_blast_db_id"] or ""),
                int(resource_fields["source_ready"]),
                int(resource_fields["bowtie2_ready"]),
                int(resource_fields["blast_ready"]),
                selected_adapter_library_id,
                selected_score_profile_id,
                "",
                selected_annotation_mode or "none",
                "preview_snapshot",
                target_input_mode,
                "",
                notes,
                None,
                None,
                now,
                now,
            ),
        )
        run_pk = int(cursor.lastrowid)

        for sort_order, record in enumerate(records, start=1):
            cursor.execute(
                """
                INSERT INTO run_target (
                    run_pk,
                    target_id,
                    target_name,
                    sequence,
                    length,
                    canonical_count,
                    ambiguous_count,
                    invalid_count,
                    status,
                    source_type,
                    sort_order,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_pk,
                    str(getattr(record, "target_id")),
                    str(getattr(record, "target_name")),
                    str(getattr(record, "sequence")),
                    int(getattr(record, "length")),
                    int(getattr(record, "canonical_count")),
                    int(getattr(record, "ambiguous_count")),
                    int(getattr(record, "invalid_count")),
                    str(getattr(record, "status")),
                    "preview_setup_snapshot",
                    sort_order,
                    now,
                ),
            )

        cursor.execute(
            """
            INSERT INTO run_preview_snapshot (
                run_pk,
                preview_text,
                created_at
            )
            VALUES (?, ?, ?)
            """,
            (
                run_pk,
                preview_body,
                now,
            ),
        )

        connection.commit()
    finally:
        connection.close()

    return run_id
# [P0024] end


# [P0025] begin


# [P0038] begin
def create_design_run_skeleton(
    db_path: str | Path,
    *,
    run_id: str,
    output_dir: str | Path,
    targets: Iterable[object],
    selector_state: dict[str, object],
    display_name: str = "",
    target_input_mode: str = "run_design_skeleton",
    notes: str = "Created from Run Design skeleton.",
    batch_id: str | None = None,
    batch_index: int | None = None,
    batch_total: int | None = None,
    annotation_rows: Iterable[dict[str, object]] | None = None,
) -> str:
    """Create a concrete run record for the Design Run skeleton.

    This function does not execute the actual design pipeline yet.
    It only freezes the current setup into run_history and marks the run as prepared.
    """
    db_file = initialize_history_db(db_path)
    normalized_run_id = str(run_id).strip()
    if not normalized_run_id:
        raise ValueError("run_id must not be empty.")

    output_dir_path = Path(output_dir).expanduser().resolve()
    records = list(targets)
    if not records:
        raise ValueError("No targets available for Design Run.")

    selected_genome_id = str(selector_state.get("selected_genome_id", "") or "").strip()
    selected_adapter_library_id = str(selector_state.get("selected_adapter_library_id", "") or "").strip()
    selected_score_profile_id = str(selector_state.get("selected_score_profile_id", "") or "").strip()
    selected_primer3_profile_id = str(selector_state.get("selected_primer3_profile_id", "") or "").strip()
    selected_annotation_mode = str(selector_state.get("selected_annotation_mode", "none") or "none").strip()
    selected_sweep_preset = str(selector_state.get("selected_sweep_preset", "") or "").strip()
    resource_fields = _selector_resource_fields(selector_state)

    if not selected_genome_id:
        raise ValueError("selected_genome_id is required for Design Run.")
    # [P0059b-r2c-r1] begin
    if not resource_fields["bowtie2_ready"] or not resource_fields["blast_ready"]:
        raise ValueError("Design Run requires a Bowtie2/BLAST-ready Genome Resource.")
    if not selected_score_profile_id:
        selected_score_profile_id = "managed_in_design_parameters_dialog"
    if not selected_primer3_profile_id:
        selected_primer3_profile_id = "managed_in_design_parameters_dialog"
    if not selected_sweep_preset:
        selected_sweep_preset = "default"
    # [P0059b-r2c-r1] end

    now = _utc_now_iso()
    resolved_display_name = display_name.strip() or normalized_run_id

    connection = connect_history_db(db_file)
    try:
        ensure_run_batch_metadata_columns(connection)
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO run (
                run_id,
                display_name,
                genome_id,
                genome_display_name,
                genome_fasta_sha256,
                bowtie2_index_id,
                bowtie2_index_prefix_snapshot,
                blast_db_id,
                blast_db_prefix_snapshot,
                genome_resource_id,
                resolved_bowtie2_index_id,
                resolved_blast_db_id,
                source_ready,
                bowtie2_ready,
                blast_ready,
                score_profile_id,
                primer3_profile_id,
                sweep_preset,
                output_dir,
                adapter_library_id,
                adapter_library_name,
                adapter_library_sha256,
                annotation_mode,
                run_status,
                target_input_mode,
                target_source_path,
                notes,
                batch_id,
                batch_index,
                batch_total,
                started_at,
                finished_at,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                normalized_run_id,
                resolved_display_name,
                selected_genome_id,
                "",
                "",
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                "",
                str(resource_fields["resolved_blast_db_id"] or ""),
                "",
                selected_genome_id,
                str(resource_fields["resolved_bowtie2_index_id"] or ""),
                str(resource_fields["resolved_blast_db_id"] or ""),
                int(resource_fields["source_ready"]),
                int(resource_fields["bowtie2_ready"]),
                int(resource_fields["blast_ready"]),
                selected_score_profile_id,
                selected_primer3_profile_id,
                selected_sweep_preset,
                str(output_dir_path),
                selected_adapter_library_id,
                "",
                "",
                selected_annotation_mode or "none",
                "prepared",
                target_input_mode,
                "",
                notes,
                str(batch_id or "").strip() or None,
                int(batch_index) if batch_index is not None else None,
                int(batch_total) if batch_total is not None else None,
                None,
                None,
                now,
                now,
            ),
        )
        run_pk = int(cursor.lastrowid)

        for sort_order, record in enumerate(records, start=1):
            cursor.execute(
                """
                INSERT INTO run_target (
                    run_pk,
                    target_id,
                    target_name,
                    sequence,
                    length,
                    canonical_count,
                    ambiguous_count,
                    invalid_count,
                    status,
                    source_type,
                    sort_order,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_pk,
                    str(getattr(record, "target_id", "") or ""),
                    str(getattr(record, "target_name", "") or ""),
                    str(getattr(record, "sequence", "") or ""),
                    int(getattr(record, "length", 0) or 0),
                    int(getattr(record, "canonical_count", 0) or 0),
                    int(getattr(record, "ambiguous_count", 0) or 0),
                    int(getattr(record, "invalid_count", 0) or 0),
                    str(getattr(record, "status", "") or ""),
                    "design_run_skeleton",
                    sort_order,
                    now,
                ),
            )

        if annotation_rows is not None:
            target_ids = {
                str(getattr(record, "target_id", "") or "").strip()
                for record in records
                if str(getattr(record, "target_id", "") or "").strip()
            }
            snapshot_rows = [
                dict(row)
                for row in annotation_rows
                if str(row.get("target_id") or "").strip() in target_ids
            ]
            _insert_run_target_annotation_rows(
                connection,
                run_pk=run_pk,
                annotations=snapshot_rows,
            )

        connection.commit()
    finally:
        connection.close()

    return normalized_run_id
# [P0038] end



# [P0039] begin

def ensure_run_batch_metadata_columns(connection) -> None:
    existing = {
        str(row["name"] or "")
        for row in connection.execute("PRAGMA table_info(run)").fetchall()
    }
    additions = [
        ("batch_id", "TEXT"),
        ("batch_index", "INTEGER"),
        ("batch_total", "INTEGER"),
    ]
    for column_name, column_type in additions:
        if column_name not in existing:
            connection.execute(f"ALTER TABLE run ADD COLUMN {column_name} {column_type}")
    connection.commit()


def update_run_execution_status(
    db_path: str | Path,
    *,
    run_id: str,
    run_status: str,
    notes_append: str = "",
    started_at: str | None = None,
    finished_at: str | None = None,
) -> None:
    db_file = initialize_history_db(db_path)
    normalized_run_id = str(run_id).strip()
    normalized_status = str(run_status).strip()
    if not normalized_run_id:
        raise ValueError("run_id must not be empty.")
    if not normalized_status:
        raise ValueError("run_status must not be empty.")

    connection = connect_history_db(db_file)
    try:
        row = connection.execute(
            "SELECT notes, started_at, finished_at FROM run WHERE run_id = ?",
            (normalized_run_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Run not found: {normalized_run_id}")

        existing_notes = str(row["notes"] or "")
        append_text = str(notes_append or "").strip()
        if append_text:
            merged_notes = existing_notes + ("\n" if existing_notes else "") + append_text
        else:
            merged_notes = existing_notes

        now = _utc_now_iso()
        resolved_started_at = started_at if started_at is not None else row["started_at"]
        resolved_finished_at = finished_at if finished_at is not None else row["finished_at"]

        connection.execute(
            """
            UPDATE run
            SET
                run_status = ?,
                notes = ?,
                started_at = ?,
                finished_at = ?,
                updated_at = ?
            WHERE run_id = ?
            """,
            (
                normalized_status,
                merged_notes,
                resolved_started_at,
                resolved_finished_at,
                now,
                normalized_run_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()
# [P0039] end


def get_run_output_dir_readonly(db_path: str | Path, *, run_id: str) -> str:
    """Look up a run without creating or migrating its history database."""
    from split_probe_designer.db.readonly import ReadonlyDatabaseError, readonly_database

    normalized_run_id = str(run_id).strip()
    if not normalized_run_id:
        return ""
    with readonly_database(db_path) as connection:
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(run)").fetchall()
        }
        if not {"run_id", "output_dir"} <= columns:
            raise ReadonlyDatabaseError("READONLY_HISTORY_SCHEMA_UNAVAILABLE")
        rows = connection.execute(
            "SELECT output_dir FROM run WHERE run_id = ?",
            (normalized_run_id,),
        ).fetchall()
        if len(rows) > 1:
            raise ReadonlyDatabaseError("READONLY_HISTORY_AMBIGUOUS_RUN")
        return str(rows[0]["output_dir"] or "").strip() if rows else ""


def get_run_output_dir(db_path: str | Path, *, run_id: str) -> str:
    normalized_run_id = str(run_id).strip()
    if not normalized_run_id:
        return ""
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        row = connection.execute(
            "SELECT output_dir FROM run WHERE run_id = ?",
            (normalized_run_id,),
        ).fetchone()
        if row is None:
            return ""
        return str(row["output_dir"] or "").strip()
    finally:
        connection.close()


def get_latest_run_record(
    db_path: str | Path,
    *,
    preferred_statuses: Iterable[str] | None = ("completed",),
) -> dict[str, object]:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        status_list = [str(item).strip() for item in (preferred_statuses or []) if str(item).strip()]
        row = None
        if status_list:
            placeholders = ",".join("?" for _ in status_list)
            sql = f"""
                SELECT run_id, run_status, output_dir, created_at, finished_at, updated_at
                FROM run
                WHERE run_status IN ({placeholders})
                ORDER BY created_at DESC
                LIMIT 1
            """
            row = connection.execute(sql, status_list).fetchone()
        if row is None:
            row = connection.execute(
                """
                SELECT run_id, run_status, output_dir, created_at, finished_at, updated_at
                FROM run
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()
        return dict(row) if row is not None else {}
    finally:
        connection.close()




def delete_run_history_records(
    db_path: str | Path,
    *,
    run_ids: Iterable[str],
) -> int:
    normalized_run_ids = [str(item).strip() for item in run_ids if str(item).strip()]
    normalized_run_ids = list(dict.fromkeys(normalized_run_ids))
    if not normalized_run_ids:
        return 0

    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        placeholders = ",".join("?" for _ in normalized_run_ids)
        rows = connection.execute(
            f"SELECT run_pk, run_id FROM run WHERE run_id IN ({placeholders})",
            normalized_run_ids,
        ).fetchall()
        if not rows:
            return 0

        run_ids_found = [str(row["run_id"]) for row in rows]
        run_pks = [int(row["run_pk"]) for row in rows]

        run_id_placeholders = ",".join("?" for _ in run_ids_found)
        run_pk_placeholders = ",".join("?" for _ in run_pks)

        # Remove QC/detail tables keyed by run_id first.
        connection.execute(
            f"DELETE FROM full_probe_single_structure_qc WHERE run_id IN ({run_id_placeholders})",
            run_ids_found,
        )
        connection.execute(
            f"DELETE FROM full_probe_pairwise_interaction WHERE run_id IN ({run_id_placeholders})",
            run_ids_found,
        )

        # Remove snapshot / target tables keyed by run_pk when present in schema.
        existing_tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "run_preview_snapshot" in existing_tables:
            connection.execute(
                f"DELETE FROM run_preview_snapshot WHERE run_pk IN ({run_pk_placeholders})",
                run_pks,
            )
        if "run_target" in existing_tables:
            connection.execute(
                f"DELETE FROM run_target WHERE run_pk IN ({run_pk_placeholders})",
                run_pks,
            )

        connection.execute(
            f"DELETE FROM run WHERE run_id IN ({run_id_placeholders})",
            run_ids_found,
        )
        connection.commit()
        return len(run_ids_found)
    finally:
        connection.close()



def _load_run_adapter_provenance(output_dir: str | Path | None) -> dict[str, str]:
    normalized_output_dir = str(output_dir or "").strip()
    if not normalized_output_dir:
        return {
            "selected_adaptor_pair_id": "",
            "selected_adaptor_pair_name": "Unknown",
        }

    run_context_path = Path(normalized_output_dir) / "run_context.json"
    if not run_context_path.exists():
        return {
            "selected_adaptor_pair_id": "",
            "selected_adaptor_pair_name": "Unknown",
        }

    try:
        payload = json.loads(run_context_path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "selected_adaptor_pair_id": "",
            "selected_adaptor_pair_name": "Unknown",
        }

    pair_id = str(payload.get("selected_adaptor_pair_id", "") or "").strip()

    pair_name = str(payload.get("selected_adaptor_pair_name", "") or "").strip()
    if not pair_name:
        selected_pair = payload.get("selected_adaptor_pair") or {}
        if isinstance(selected_pair, dict):
            pair_name = str(selected_pair.get("pair_name", "") or "").strip()

    adapter_library_id = str(payload.get("adapter_library_id", "") or "").strip()

    display_name = pair_name or pair_id or adapter_library_id or "Unknown"

    return {
        "selected_adaptor_pair_id": pair_id,
        "selected_adaptor_pair_name": display_name,
    }



def _load_run_target_summary(db_path: str | Path, run_id: str | None) -> dict[str, str]:
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        return {
            "target_id": "",
            "target_name": "",
        }

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT rt.target_id, rt.target_name
            FROM run_target rt
            JOIN run r ON rt.run_pk = r.run_pk
            WHERE r.run_id = ?
            ORDER BY rt.run_target_pk
            LIMIT 1
            """,
            (normalized_run_id,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        return {
            "target_id": "",
            "target_name": "",
        }

    return {
        "target_id": str(row["target_id"] or "").strip(),
        "target_name": str(row["target_name"] or "").strip(),
    }


def list_recent_runs(
    db_path: str | Path,
    *,
    limit: int = 100,
) -> list[dict[str, object]]:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        rows = connection.execute(
            """
            SELECT
                run_id,
                run_status,
                output_dir,
                created_at,
                finished_at,
                updated_at,
                genome_resource_id,
                adapter_library_id,
                annotation_mode,
                sweep_preset,
                batch_id,
                batch_index,
                batch_total
            FROM run
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        records: list[dict[str, object]] = []
        for row in rows:
            record = dict(row)
            record.update(_load_run_adapter_provenance(record.get("output_dir")))
            record.update(_load_run_target_summary(db_path, record.get("run_id")))
            records.append(record)
        return records
    finally:
        connection.close()


def list_preview_snapshots(
    db_path: str | Path,
    *,
    limit: int = 50,
) -> list[dict[str, str]]:
    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        rows = connection.execute(
            """
            SELECT
                r.run_id,
                r.display_name,
                COALESCE(r.genome_resource_id, r.genome_id) AS genome_resource_id,
                r.genome_id,
                r.adapter_library_id,
                r.annotation_mode,
                r.created_at,
                substr(ps.preview_text, 1, 120) AS preview_excerpt
            FROM run AS r
            INNER JOIN run_preview_snapshot AS ps
                ON ps.run_pk = r.run_pk
            ORDER BY r.run_pk DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [
            {
                "run_id": str(row["run_id"]),
                "display_name": str(row["display_name"] or ""),
                "genome_resource_id": str(row["genome_resource_id"] or ""),
                "genome_id": str(row["genome_id"] or ""),
                "adapter_library_id": str(row["adapter_library_id"] or ""),
                "annotation_mode": str(row["annotation_mode"] or ""),
                "created_at": str(row["created_at"] or ""),
                "preview_excerpt": str(row["preview_excerpt"] or ""),
            }
            for row in rows
        ]
    finally:
        connection.close()


def _extract_preview_field(preview_text: str, field_name: str) -> str:
    prefix = f"{field_name} = "
    for line in str(preview_text or "").splitlines():
        if line.startswith(prefix):
            return line[len(prefix):].strip()
    return ""


def read_preview_snapshot(
    db_path: str | Path,
    *,
    run_id: str,
) -> dict[str, object]:
    normalized_run_id = str(run_id).strip()
    if not normalized_run_id:
        raise ValueError("run_id must not be empty.")

    db_file = initialize_history_db(db_path)
    connection = connect_history_db(db_file)
    try:
        row = connection.execute(
            """
            SELECT
                r.run_pk,
                r.run_id,
                r.display_name,
                COALESCE(r.genome_resource_id, r.genome_id) AS genome_resource_id,
                r.genome_id,
                r.blast_db_id,
                r.adapter_library_id,
                r.adapter_library_name,
                r.annotation_mode,
                COALESCE(r.resolved_bowtie2_index_id, r.bowtie2_index_id) AS resolved_bowtie2_index_id,
                COALESCE(r.resolved_blast_db_id, r.blast_db_id) AS resolved_blast_db_id,
                COALESCE(r.source_ready, 0) AS source_ready,
                COALESCE(r.bowtie2_ready, 0) AS bowtie2_ready,
                COALESCE(r.blast_ready, 0) AS blast_ready,
                r.run_status,
                r.created_at,
                r.notes,
                ps.preview_text
            FROM run AS r
            INNER JOIN run_preview_snapshot AS ps
                ON ps.run_pk = r.run_pk
            WHERE r.run_id = ?
            """,
            (normalized_run_id,),
        ).fetchone()

        if row is None:
            raise ValueError(f"Preview snapshot not found for run_id={normalized_run_id}")

        preview_text = str(row["preview_text"] or "")

        target_rows = connection.execute(
            """
            SELECT
                target_id,
                target_name,
                sequence,
                length,
                canonical_count,
                ambiguous_count,
                invalid_count,
                status,
                sort_order
            FROM run_target
            WHERE run_pk = ?
            ORDER BY sort_order
            """,
            (int(row["run_pk"]),),
        ).fetchall()

        return {
            "run_id": str(row["run_id"]),
            "display_name": str(row["display_name"] or ""),
            "genome_resource_id": str(row["genome_resource_id"] or ""),
            "genome_id": str(row["genome_id"] or ""),
            "resolved_bowtie2_index_id": str(row["resolved_bowtie2_index_id"] or ""),
            "resolved_blast_db_id": str(row["resolved_blast_db_id"] or ""),
            "source_ready": bool(row["source_ready"]),
            "bowtie2_ready": bool(row["bowtie2_ready"]),
            "blast_ready": bool(row["blast_ready"]),
            "adapter_library_id": str(row["adapter_library_id"] or ""),
            "score_profile_id": (
                _extract_preview_field(preview_text, "selected_score_profile_id")
                or str(row["adapter_library_name"] or "")
            ),
            "primer3_profile_id": (
                _extract_preview_field(preview_text, "selected_primer3_profile_id")
                or str(row["blast_db_id"] or "")
            ),
            "annotation_mode": str(row["annotation_mode"] or ""),
            "sweep_preset": _extract_preview_field(preview_text, "selected_sweep_preset"),
            "run_status": str(row["run_status"] or ""),
            "created_at": str(row["created_at"] or ""),
            "notes": str(row["notes"] or ""),
            "preview_text": preview_text,
            "targets": [
                {
                    "target_id": str(target_row["target_id"]),
                    "target_name": str(target_row["target_name"]),
                    "sequence": str(target_row["sequence"]),
                    "length": int(target_row["length"]),
                    "canonical_count": int(target_row["canonical_count"]),
                    "ambiguous_count": int(target_row["ambiguous_count"]),
                    "invalid_count": int(target_row["invalid_count"]),
                    "status": str(target_row["status"]),
                    "sort_order": int(target_row["sort_order"]),
                }
                for target_row in target_rows
            ],
        }
    finally:
        connection.close()
# [P0025] end
