from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from split_probe_designer.io.annotation_csv import parse_annotation_csv_text
from split_probe_designer.external.tool_profile import (
    PROFILE_SCHEMA_VERSION,
    configuration_fingerprint,
    profile_json as serialize_external_tool_profile,
    validate_profile as validate_external_tool_profile,
)


# [P0006] begin
def connect_asset_db(db_path: str | Path) -> sqlite3.Connection:
    """Open the asset database and enable foreign keys."""
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def initialize_asset_db(
    db_path: str | Path,
    schema_path: Optional[str | Path] = None,
) -> Path:
    """Create the asset database and apply the schema file."""
    db_file = Path(db_path).expanduser().resolve()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    if schema_path is None:
        schema_file = Path(__file__).with_name("asset_schema.sql")
    else:
        schema_file = Path(schema_path).expanduser().resolve()

    if not schema_file.exists():
        raise FileNotFoundError(f"Asset schema file not found: {schema_file}")

    schema_sql = schema_file.read_text(encoding="utf-8")

    connection = connect_asset_db(db_file)
    try:
        connection.executescript(schema_sql)
        connection.commit()
    finally:
        connection.close()

    return db_file


def asset_db_exists(db_path: str | Path) -> bool:
    return Path(db_path).expanduser().resolve().exists()
# [P0006] end


# [P0008] begin
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_app_setting(
    db_path: str | Path,
    setting_key: str,
    default: Optional[str] = None,
) -> Optional[str]:
    connection = connect_asset_db(db_path)
    try:
        try:
            row = connection.execute(
                "SELECT setting_value FROM app_setting WHERE setting_key = ?",
                (setting_key,),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table: app_setting" in str(exc):
                return default
            raise
        if row is None:
            return default
        return str(row["setting_value"])
    finally:
        connection.close()


def set_app_setting(db_path: str | Path, setting_key: str, setting_value: str) -> None:
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO app_setting(setting_key, setting_value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = excluded.updated_at
            """,
            (setting_key, setting_value, _utc_now_iso()),
        )
        connection.commit()
    finally:
        connection.close()
# [P0008] end


# [P202b] begin
def ensure_target_annotation_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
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
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_target_annotation_target_id
            ON target_annotation(target_id)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_target_annotation_sort
            ON target_annotation(target_id, sort_order, annotation_pk)
            """
        )

        # [P312] begin
        existing_annotation_columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(target_annotation)").fetchall()
        }
        if "exclude_design" not in existing_annotation_columns:
            connection.execute(
                "ALTER TABLE target_annotation ADD COLUMN exclude_design INTEGER NOT NULL DEFAULT 0"
            )
        # [P312] end

        connection.commit()
    finally:
        connection.close()


def replace_target_annotations(
    db_path: str | Path,
    annotations: list[dict[str, Any]],
    *,
    target_ids: list[str] | set[str] | tuple[str, ...] | None = None,
    source: str = "csv_import",
) -> None:
    ensure_target_annotation_schema(db_path)
    normalized_rows = [dict(row or {}) for row in annotations]
    replace_ids = {
        str(target_id or "").strip()
        for target_id in (target_ids or [])
        if str(target_id or "").strip()
    }
    if not replace_ids:
        replace_ids = {
            str(row.get("target_id") or "").strip()
            for row in normalized_rows
            if str(row.get("target_id") or "").strip()
        }

    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        for target_id in sorted(replace_ids):
            connection.execute("DELETE FROM target_annotation WHERE target_id = ?", (target_id,))

        for index, row in enumerate(normalized_rows, start=1):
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
                INSERT INTO target_annotation (
                    target_id,
                    annotation_type,
                    start_1based,
                    end_1based,
                    label,
                    source,
                    sort_order,
                    exclude_design,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_id,
                    annotation_type,
                    start_1based,
                    end_1based,
                    str(row.get("label") or "").strip(),
                    str(row.get("source") or source or "csv_import").strip() or "csv_import",
                    int(row.get("sort_order") or index),
                    1 if bool(row.get("exclude_design")) else 0,
                    now,
                    now,
                ),
            )
        connection.commit()
    finally:
        connection.close()


def list_target_annotations(
    db_path: str | Path,
    *,
    target_id: str | None = None,
    target_ids: list[str] | set[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    ensure_target_annotation_schema(db_path)
    normalized_target_id = str(target_id or "").strip()
    normalized_target_ids = [
        str(value or "").strip()
        for value in (target_ids or [])
        if str(value or "").strip()
    ]

    where = ""
    params: list[object] = []
    if normalized_target_id:
        where = "WHERE target_id = ?"
        params.append(normalized_target_id)
    elif normalized_target_ids:
        placeholders = ",".join("?" for _ in normalized_target_ids)
        where = f"WHERE target_id IN ({placeholders})"
        params.extend(normalized_target_ids)

    connection = connect_asset_db(db_path)
    try:
        rows = connection.execute(
            f"""
            SELECT
                target_id,
                annotation_type,
                start_1based,
                end_1based,
                label,
                source,
                sort_order,
                exclude_design
            FROM target_annotation
            {where}
            ORDER BY target_id, sort_order, annotation_pk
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


def import_target_annotation_csv(
    db_path: str | Path,
    csv_text: str,
    *,
    target_lengths: dict[str, int] | list[dict[str, Any]],
    source: str = "csv_import",
) -> tuple[list[dict[str, Any]], list[str]]:
    annotations, warnings = parse_annotation_csv_text(
        csv_text,
        target_lengths=target_lengths,
    )
    replace_target_annotations(
        db_path,
        annotations,
        target_ids={str(row.get("target_id") or "").strip() for row in annotations},
        source=source,
    )
    return annotations, warnings
# [P202b] end


# [P0053c] begin
_ADAPTOR_REGISTRY_SETTING_KEY = "adaptor_registry_json"
_ADAPTOR_SELECTED_5P_SETTING_KEY = "selected_adaptor_5p_id"
_ADAPTOR_SELECTED_3P_SETTING_KEY = "selected_adaptor_3p_id"
_ADAPTOR_SELECTED_PAIR_SETTING_KEY = "selected_adaptor_pair_id"


def _load_json_setting(db_path: str | Path, setting_key: str, default):
    raw = get_app_setting(db_path, setting_key, None)
    if raw is None or not str(raw).strip():
        return default
    try:
        return json.loads(str(raw))
    except Exception:
        return default


def _save_json_setting(db_path: str | Path, setting_key: str, payload: Any) -> None:
    set_app_setting(db_path, setting_key, json.dumps(payload, indent=2, ensure_ascii=False))


def _parse_fasta_records_preserve_case(fasta_path: str | Path) -> list[dict[str, str]]:
    path = Path(fasta_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Adaptor FASTA not found: {path}")

    records: list[dict[str, str]] = []
    current_name = ""
    current_lines: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if current_name:
                sequence = "".join(current_lines).strip()
                if not sequence:
                    raise ValueError(f"Empty adaptor FASTA sequence for record: {current_name}")
                records.append({"name": current_name, "sequence": sequence})
            current_name = line[1:].strip()
            current_lines = []
            continue
        if not current_name:
            raise ValueError("Adaptor FASTA must start with a header line ('>').")
        current_lines.append(line)

    if current_name:
        sequence = "".join(current_lines).strip()
        if not sequence:
            raise ValueError(f"Empty adaptor FASTA sequence for record: {current_name}")
        records.append({"name": current_name, "sequence": sequence})

    if not records:
        raise ValueError(f"No adaptor FASTA records were found in: {path}")
    return records


def _extract_lowercase_spacer(sequence: str) -> str:
    seq = str(sequence or "").strip()
    blocks: list[str] = []
    block = ""
    for char in seq:
        if char.islower():
            block += char
        else:
            if block:
                blocks.append(block)
                block = ""
    if block:
        blocks.append(block)

    if len(blocks) != 1:
        raise ValueError("Adaptor sequence must contain exactly one lowercase spacer block.")
    spacer = blocks[0]
    if len(spacer) != 2:
        raise ValueError("Adaptor spacer block must be exactly 2 nt long.")
    if any(base.upper() not in {"A", "C", "G", "T"} for base in spacer):
        raise ValueError("Adaptor spacer block must contain only A/C/G/T.")
    return spacer.upper()


def _infer_adaptor_probe_side(record_name: str) -> str:
    name = str(record_name or "").strip().lower()
    if any(token in name for token in ("5p", "5-prime", "5prime", "left", "five")):
        return "5p"
    if any(token in name for token in ("3p", "3-prime", "3prime", "right", "three")):
        return "3p"
    raise ValueError(
        "Could not infer adaptor probe side from FASTA record name. "
        "Include 5p/3p or left/right in the record name."
    )


def get_adaptor_registry(db_path: str | Path) -> list[dict[str, Any]]:
    payload = _load_json_setting(db_path, _ADAPTOR_REGISTRY_SETTING_KEY, [])
    if not isinstance(payload, list):
        return []
    rows: list[dict[str, Any]] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "record_id": str(row.get("record_id") or row.get("id") or row.get("name") or "").strip(),
                "name": str(row.get("name") or row.get("record_id") or "").strip(),
                "probe_side": str(row.get("probe_side") or row.get("side") or "").strip().lower(),
                "sequence": str(row.get("sequence") or row.get("seq") or "").strip(),
                "spacer_seq": str(row.get("spacer_seq") or row.get("spacer") or "").strip().upper(),
                "source_path": str(row.get("source_path") or "").strip(),
                "updated_at": str(row.get("updated_at") or "").strip(),
            }
        )
    return rows


def save_adaptor_registry(db_path: str | Path, records: list[dict[str, Any]]) -> None:
    _save_json_setting(db_path, _ADAPTOR_REGISTRY_SETTING_KEY, records)


def import_adaptor_fasta_records(db_path: str | Path, fasta_path: str | Path) -> list[dict[str, Any]]:
    source_path = str(Path(fasta_path).expanduser().resolve())
    imported_rows = _parse_fasta_records_preserve_case(source_path)
    existing = {
        str(row["record_id"]): row
        for row in get_adaptor_registry(db_path)
        if str(row.get("record_id") or "").strip()
    }

    for record in imported_rows:
        record_name = str(record["name"]).strip()
        sequence = str(record["sequence"]).strip()
        if any(base.upper() not in {"A", "C", "G", "T"} for base in sequence):
            raise ValueError(f"Adaptor record contains invalid base(s): {record_name}")
        side = _infer_adaptor_probe_side(record_name)
        spacer_seq = _extract_lowercase_spacer(sequence)
        record_id = record_name.split()[0]
        existing[record_id] = {
            "record_id": record_id,
            "name": record_name,
            "probe_side": side,
            "sequence": sequence,
            "spacer_seq": spacer_seq,
            "source_path": source_path,
            "updated_at": _utc_now_iso(),
        }

    merged = sorted(
        existing.values(),
        key=lambda row: (str(row.get("probe_side") or ""), str(row.get("record_id") or "")),
    )
    save_adaptor_registry(db_path, merged)
    return merged


def get_selected_adaptor_ids(db_path: str | Path) -> dict[str, str]:
    return {
        "5p": str(get_app_setting(db_path, _ADAPTOR_SELECTED_5P_SETTING_KEY, "") or "").strip(),
        "3p": str(get_app_setting(db_path, _ADAPTOR_SELECTED_3P_SETTING_KEY, "") or "").strip(),
    }


def set_selected_adaptor_ids(
    db_path: str | Path,
    *,
    adaptor_5p_id: str = "",
    adaptor_3p_id: str = "",
) -> None:
    set_app_setting(db_path, _ADAPTOR_SELECTED_5P_SETTING_KEY, str(adaptor_5p_id or "").strip())
    set_app_setting(db_path, _ADAPTOR_SELECTED_3P_SETTING_KEY, str(adaptor_3p_id or "").strip())


def get_selected_adaptor_pair_id(db_path: str | Path) -> str:
    return str(get_app_setting(db_path, _ADAPTOR_SELECTED_PAIR_SETTING_KEY, "") or "").strip()


def set_selected_adaptor_pair_id(db_path: str | Path, pair_id: str = "") -> None:
    set_app_setting(db_path, _ADAPTOR_SELECTED_PAIR_SETTING_KEY, str(pair_id or "").strip())


def get_selected_adaptor_records(db_path: str | Path) -> list[dict[str, Any]]:
    pair_id = get_selected_adaptor_pair_id(db_path)
    if pair_id:
        try:
            pair = get_adaptor_pair_details(db_path, pair_id)
            rows: list[dict[str, Any]] = []
            for side in ("5p", "3p"):
                asset_id = str(pair.get(f"adaptor_{side}_asset_id") or "").strip()
                if not asset_id:
                    continue
                details = get_sequence_asset_details(db_path, asset_id)
                rows.append(
                    {
                        "record_id": str(details["asset_id"]),
                        "name": str(details["display_name"]),
                        "probe_side": side,
                        "sequence": str(details["raw_sequence"]),
                        "spacer_seq": str(details.get("spacer_seq") or ""),
                        "source_path": str(details.get("source_path") or ""),
                        "updated_at": str(details.get("updated_at") or ""),
                    }
                )
            if rows:
                return rows
        except Exception:
            pass

    selected = get_selected_adaptor_ids(db_path)
    rows: list[dict[str, Any]] = []

    try:
        ensure_sequence_asset_schema(db_path)
        kind_map = {"5p": "adaptor_5p", "3p": "adaptor_3p"}
        for side in ("5p", "3p"):
            asset_id = str(selected.get(side) or "").strip()
            if not asset_id:
                continue
            try:
                details = get_sequence_asset_details(db_path, asset_id)
            except Exception:
                continue
            if str(details.get("asset_kind") or "").strip() != kind_map[side]:
                continue
            rows.append(
                {
                    "record_id": str(details["asset_id"]),
                    "name": str(details["display_name"]),
                    "probe_side": side,
                    "sequence": str(details["raw_sequence"]),
                    "spacer_seq": str(details.get("spacer_seq") or ""),
                    "source_path": str(details.get("source_path") or ""),
                    "updated_at": str(details.get("updated_at") or ""),
                }
            )
        if rows:
            return rows
    except Exception:
        pass

    registry = {str(row["record_id"]): row for row in get_adaptor_registry(db_path)}
    for side in ("5p", "3p"):
        record_id = str(selected.get(side) or "").strip()
        if not record_id:
            continue
        row = registry.get(record_id)
        if row is None:
            continue
        rows.append(dict(row))
    return rows


def get_selected_sequence_asset_records(db_path: str | Path) -> list[dict[str, Any]]:
    return list(get_selected_adaptor_records(db_path) or [])
# [P0053c] end


# [P0053d-1] begin
_SEQUENCE_ASSET_KIND_ALIASES: dict[str, str] = {
    "5' adaptor": "adaptor_5p",
    "5' adaptor": "adaptor_5p",
    "5p adaptor": "adaptor_5p",
    "adaptor_5p": "adaptor_5p",
    "adapter_5p": "adaptor_5p",
    "3' adaptor": "adaptor_3p",
    "3' adaptor": "adaptor_3p",
    "3p adaptor": "adaptor_3p",
    "adaptor_3p": "adaptor_3p",
    "adapter_3p": "adaptor_3p",
    "initiator": "initiator",
    "hairpin": "hairpin",
    "other": "other",
    "others": "other",
}


def _normalize_sequence_asset_kind(asset_kind: str) -> str:
    normalized = str(asset_kind or "").strip().lower()
    if not normalized:
        raise ValueError("asset_kind must not be empty.")
    resolved = _SEQUENCE_ASSET_KIND_ALIASES.get(normalized, normalized)
    if resolved not in {"adaptor_5p", "adaptor_3p", "initiator", "hairpin", "other"}:
        raise ValueError(
            "asset_kind must be one of adaptor_5p, adaptor_3p, initiator, hairpin, other."
        )
    return resolved


def _normalize_sequence_asset_raw_sequence(raw_sequence: str) -> str:
    sequence = "".join(str(raw_sequence or "").split())
    if not sequence:
        raise ValueError("raw_sequence must not be empty.")
    valid = {"A", "C", "G", "T", "a", "c", "g", "t"}
    invalid = sorted({char for char in sequence if char not in valid})
    if invalid:
        raise ValueError(
            f"Sequence asset contains invalid base(s): {''.join(invalid)}. Only A/C/G/T with optional lowercase spacer are allowed."
        )
    return sequence


def _extract_lowercase_spacer_info(sequence: str) -> dict[str, Any]:
    seq = str(sequence or "").strip()
    blocks: list[tuple[int, int, str]] = []
    block = ""
    block_start = -1
    for idx, char in enumerate(seq, start=1):
        if char.islower():
            if not block:
                block_start = idx
            block += char
        else:
            if block:
                blocks.append((block_start, block_start + len(block) - 1, block))
                block = ""
                block_start = -1
    if block:
        blocks.append((block_start, block_start + len(block) - 1, block))

    if not blocks:
        return {
            "spacer_seq": "",
            "spacer_start_1based": None,
            "spacer_end_1based": None,
            "validation_status": "valid",
            "validation_message": "",
        }

    if len(blocks) != 1:
        return {
            "spacer_seq": "",
            "spacer_start_1based": None,
            "spacer_end_1based": None,
            "validation_status": "invalid",
            "validation_message": "Sequence asset contains multiple lowercase spacer blocks.",
        }

    spacer_start, spacer_end, spacer = blocks[0]
    if len(spacer) != 2:
        return {
            "spacer_seq": spacer.upper(),
            "spacer_start_1based": spacer_start,
            "spacer_end_1based": spacer_end,
            "validation_status": "invalid",
            "validation_message": "Spacer block must be exactly 2 nt long.",
        }

    return {
        "spacer_seq": spacer.upper(),
        "spacer_start_1based": spacer_start,
        "spacer_end_1based": spacer_end,
        "validation_status": "valid",
        "validation_message": "",
    }


def _slugify_sequence_asset_id(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "").strip()).strip("_").lower()
    return slug or "sequence_asset"


def _next_sequence_asset_id(connection: sqlite3.Connection, base_id: str) -> str:
    candidate = str(base_id or "").strip() or "sequence_asset"
    suffix = 1
    while True:
        row = connection.execute(
            "SELECT 1 FROM sequence_asset WHERE asset_id = ?",
            (candidate,),
        ).fetchone()
        if row is None:
            return candidate
        suffix += 1
        candidate = f"{base_id}_{suffix}"


def ensure_sequence_asset_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    ensure_genome_asset_schema(db_path)
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sequence_asset (
                sequence_asset_pk INTEGER PRIMARY KEY,
                asset_id TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                asset_kind TEXT NOT NULL,
                raw_sequence TEXT NOT NULL,
                normalized_sequence TEXT NOT NULL,
                spacer_seq TEXT,
                spacer_start_1based INTEGER,
                spacer_end_1based INTEGER,
                notes TEXT,
                source_path TEXT,
                validation_status TEXT NOT NULL DEFAULT 'valid',
                validation_message TEXT,
                status TEXT NOT NULL DEFAULT 'registered',
                is_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS adaptor_pair (
                adaptor_pair_pk INTEGER PRIMARY KEY,
                pair_id TEXT NOT NULL UNIQUE,
                pair_name TEXT NOT NULL,
                adaptor_5p_asset_id TEXT NOT NULL,
                adaptor_3p_asset_id TEXT NOT NULL,
                notes TEXT,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(adaptor_5p_asset_id) REFERENCES sequence_asset(asset_id) ON DELETE RESTRICT,
                FOREIGN KEY(adaptor_3p_asset_id) REFERENCES sequence_asset(asset_id) ON DELETE RESTRICT
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sequence_asset_genome_audit (
                sequence_asset_genome_audit_pk INTEGER PRIMARY KEY,
                asset_id TEXT NOT NULL,
                genome_id TEXT NOT NULL,
                audit_tool TEXT NOT NULL,
                audit_status TEXT NOT NULL,
                off_target_detected INTEGER NOT NULL DEFAULT 0,
                exact_hit_count INTEGER NOT NULL DEFAULT 0,
                near_hit_count INTEGER NOT NULL DEFAULT 0,
                total_hit_count INTEGER NOT NULL DEFAULT 0,
                max_identity REAL,
                max_qcov REAL,
                summary_json TEXT,
                notes TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(asset_id, genome_id),
                FOREIGN KEY(asset_id) REFERENCES sequence_asset(asset_id) ON DELETE CASCADE,
                FOREIGN KEY(genome_id) REFERENCES genome_asset(genome_id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sequence_asset_kind ON sequence_asset(asset_kind)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sequence_asset_display_name ON sequence_asset(display_name)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sequence_asset_enabled ON sequence_asset(is_enabled)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_adaptor_pair_name ON adaptor_pair(pair_name)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_adaptor_pair_enabled ON adaptor_pair(is_enabled)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sequence_asset_genome_audit_asset_id ON sequence_asset_genome_audit(asset_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sequence_asset_genome_audit_genome_id ON sequence_asset_genome_audit(genome_id)"
        )

        columns = _table_columns(connection, "sequence_asset")
        alter_map = {
            "raw_sequence": "ALTER TABLE sequence_asset ADD COLUMN raw_sequence TEXT",
            "normalized_sequence": "ALTER TABLE sequence_asset ADD COLUMN normalized_sequence TEXT",
            "spacer_seq": "ALTER TABLE sequence_asset ADD COLUMN spacer_seq TEXT",
            "spacer_start_1based": "ALTER TABLE sequence_asset ADD COLUMN spacer_start_1based INTEGER",
            "spacer_end_1based": "ALTER TABLE sequence_asset ADD COLUMN spacer_end_1based INTEGER",
            "notes": "ALTER TABLE sequence_asset ADD COLUMN notes TEXT",
            "source_path": "ALTER TABLE sequence_asset ADD COLUMN source_path TEXT",
            "validation_status": "ALTER TABLE sequence_asset ADD COLUMN validation_status TEXT NOT NULL DEFAULT 'valid'",
            "validation_message": "ALTER TABLE sequence_asset ADD COLUMN validation_message TEXT",
            "status": "ALTER TABLE sequence_asset ADD COLUMN status TEXT NOT NULL DEFAULT 'registered'",
            "is_enabled": "ALTER TABLE sequence_asset ADD COLUMN is_enabled INTEGER NOT NULL DEFAULT 1",
            "created_at": "ALTER TABLE sequence_asset ADD COLUMN created_at TEXT",
            "updated_at": "ALTER TABLE sequence_asset ADD COLUMN updated_at TEXT",
        }
        for column_name, ddl in alter_map.items():
            if column_name not in columns:
                connection.execute(ddl)

        audit_columns = _table_columns(connection, "sequence_asset_genome_audit")
        audit_alter_map = {
            "exact_hit_count": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN exact_hit_count INTEGER NOT NULL DEFAULT 0",
            "near_hit_count": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN near_hit_count INTEGER NOT NULL DEFAULT 0",
            "total_hit_count": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN total_hit_count INTEGER NOT NULL DEFAULT 0",
            "max_identity": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN max_identity REAL",
            "max_qcov": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN max_qcov REAL",
            "summary_json": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN summary_json TEXT",
            "notes": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN notes TEXT",
            "created_at": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN created_at TEXT",
            "updated_at": "ALTER TABLE sequence_asset_genome_audit ADD COLUMN updated_at TEXT",
        }
        for column_name, ddl in audit_alter_map.items():
            if column_name not in audit_columns:
                connection.execute(ddl)

        connection.commit()
    finally:
        connection.close()


def register_sequence_asset(
    db_path: str | Path,
    *,
    asset_name: str,
    asset_kind: str,
    raw_sequence: str,
    asset_id: Optional[str] = None,
    notes: str = "",
    source_path: str = "",
    status: str = "registered",
    is_enabled: int = 1,
) -> str:
    ensure_sequence_asset_schema(db_path)

    normalized_name = str(asset_name or "").strip()
    if not normalized_name:
        raise ValueError("asset_name must not be empty.")
    normalized_kind = _normalize_sequence_asset_kind(asset_kind)
    normalized_raw = _normalize_sequence_asset_raw_sequence(raw_sequence)
    normalized_sequence = normalized_raw.upper()
    spacer_info = _extract_lowercase_spacer_info(normalized_raw)

    validation_status = "valid"
    validation_message = ""
    if normalized_kind in {"adaptor_5p", "adaptor_3p"}:
        validation_status = str(spacer_info["validation_status"])
        validation_message = str(spacer_info["validation_message"])
        if not spacer_info["spacer_seq"]:
            validation_status = "invalid"
            validation_message = "Adaptor assets must contain exactly one lowercase 2-nt spacer block."
    else:
        spacer_info = {
            "spacer_seq": "",
            "spacer_start_1based": None,
            "spacer_end_1based": None,
            "validation_status": "valid",
            "validation_message": "",
        }

    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        normalized_asset_id = str(asset_id or "").strip()
        if not normalized_asset_id:
            normalized_asset_id = _next_sequence_asset_id(
                connection,
                _slugify_sequence_asset_id(f"{normalized_kind}_{normalized_name}"),
            )

        connection.execute(
            """
            INSERT INTO sequence_asset (
                asset_id,
                display_name,
                asset_kind,
                raw_sequence,
                normalized_sequence,
                spacer_seq,
                spacer_start_1based,
                spacer_end_1based,
                notes,
                source_path,
                validation_status,
                validation_message,
                status,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                display_name = excluded.display_name,
                asset_kind = excluded.asset_kind,
                raw_sequence = excluded.raw_sequence,
                normalized_sequence = excluded.normalized_sequence,
                spacer_seq = excluded.spacer_seq,
                spacer_start_1based = excluded.spacer_start_1based,
                spacer_end_1based = excluded.spacer_end_1based,
                notes = excluded.notes,
                source_path = excluded.source_path,
                validation_status = excluded.validation_status,
                validation_message = excluded.validation_message,
                status = excluded.status,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                normalized_asset_id,
                normalized_name,
                normalized_kind,
                normalized_raw,
                normalized_sequence,
                str(spacer_info["spacer_seq"] or ""),
                spacer_info["spacer_start_1based"],
                spacer_info["spacer_end_1based"],
                str(notes or "").strip(),
                str(source_path or "").strip(),
                validation_status,
                validation_message,
                str(status or "registered").strip() or "registered",
                int(is_enabled),
                now,
                now,
            ),
        )
        connection.commit()
        return normalized_asset_id
    finally:
        connection.close()


def import_sequence_asset_fasta_records(
    db_path: str | Path,
    *,
    fasta_path: str | Path,
    asset_kind: str,
    notes: str = "",
    source_path: str | None = None,
) -> list[dict[str, Any]]:
    ensure_sequence_asset_schema(db_path)

    normalized_kind = _normalize_sequence_asset_kind(asset_kind)
    resolved_source_path = str(Path(source_path or fasta_path).expanduser().resolve())
    records = _parse_fasta_records_preserve_case(fasta_path)

    imported_ids: list[str] = []
    for record in records:
        record_name = str(record["name"]).strip()
        record_sequence = str(record["sequence"]).strip()
        record_id = record_name.split()[0]
        imported_ids.append(
            register_sequence_asset(
                db_path,
                asset_name=record_name,
                asset_kind=normalized_kind,
                raw_sequence=record_sequence,
                asset_id=record_id,
                notes=notes,
                source_path=resolved_source_path,
            )
        )

    imported_ids_set = set(imported_ids)
    return [
        row for row in list_sequence_assets(db_path)
        if str(row["asset_id"]) in imported_ids_set
    ]


def list_sequence_assets(
    db_path: str | Path,
    *,
    asset_kind: Optional[str] = None,
    is_enabled: Optional[bool] = None,
) -> list[dict[str, Any]]:
    ensure_sequence_asset_schema(db_path)

    clauses: list[str] = []
    params: list[Any] = []
    if asset_kind is not None:
        clauses.append("asset_kind = ?")
        params.append(_normalize_sequence_asset_kind(asset_kind))
    if is_enabled is not None:
        clauses.append("is_enabled = ?")
        params.append(1 if bool(is_enabled) else 0)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    connection = connect_asset_db(db_path)
    try:
        rows = connection.execute(
            f"""
            SELECT
                asset_id,
                display_name,
                asset_kind,
                raw_sequence,
                normalized_sequence,
                COALESCE(spacer_seq, '') AS spacer_seq,
                spacer_start_1based,
                spacer_end_1based,
                COALESCE(notes, '') AS notes,
                COALESCE(source_path, '') AS source_path,
                COALESCE(validation_status, '') AS validation_status,
                COALESCE(validation_message, '') AS validation_message,
                status,
                is_enabled,
                created_at,
                updated_at
            FROM sequence_asset
            {where_sql}
            ORDER BY asset_kind, display_name, asset_id
            """,
            tuple(params),
        ).fetchall()
        return [
            {
                "asset_id": str(row["asset_id"]),
                "display_name": str(row["display_name"]),
                "asset_kind": str(row["asset_kind"]),
                "raw_sequence": str(row["raw_sequence"]),
                "normalized_sequence": str(row["normalized_sequence"]),
                "spacer_seq": str(row["spacer_seq"]),
                "spacer_start_1based": row["spacer_start_1based"],
                "spacer_end_1based": row["spacer_end_1based"],
                "notes": str(row["notes"]),
                "source_path": str(row["source_path"]),
                "validation_status": str(row["validation_status"]),
                "validation_message": str(row["validation_message"]),
                "status": str(row["status"]),
                "is_enabled": int(row["is_enabled"]),
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_sequence_asset_details(db_path: str | Path, asset_id: str) -> dict[str, Any]:
    ensure_sequence_asset_schema(db_path)

    normalized_asset_id = str(asset_id or "").strip()
    if not normalized_asset_id:
        raise ValueError("asset_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                asset_id,
                display_name,
                asset_kind,
                raw_sequence,
                normalized_sequence,
                COALESCE(spacer_seq, '') AS spacer_seq,
                spacer_start_1based,
                spacer_end_1based,
                COALESCE(notes, '') AS notes,
                COALESCE(source_path, '') AS source_path,
                COALESCE(validation_status, '') AS validation_status,
                COALESCE(validation_message, '') AS validation_message,
                status,
                is_enabled,
                created_at,
                updated_at
            FROM sequence_asset
            WHERE asset_id = ?
            """,
            (normalized_asset_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Sequence asset not found: {normalized_asset_id}")
        return {
            "asset_id": str(row["asset_id"]),
            "display_name": str(row["display_name"]),
            "asset_kind": str(row["asset_kind"]),
            "raw_sequence": str(row["raw_sequence"]),
            "normalized_sequence": str(row["normalized_sequence"]),
            "spacer_seq": str(row["spacer_seq"]),
            "spacer_start_1based": row["spacer_start_1based"],
            "spacer_end_1based": row["spacer_end_1based"],
            "notes": str(row["notes"]),
            "source_path": str(row["source_path"]),
            "validation_status": str(row["validation_status"]),
            "validation_message": str(row["validation_message"]),
            "status": str(row["status"]),
            "is_enabled": int(row["is_enabled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
    finally:
        connection.close()


def set_sequence_asset_enabled(db_path: str | Path, asset_id: str, is_enabled: bool) -> None:
    ensure_sequence_asset_schema(db_path)

    normalized_asset_id = str(asset_id or "").strip()
    if not normalized_asset_id:
        raise ValueError("asset_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            UPDATE sequence_asset
            SET is_enabled = ?, updated_at = ?
            WHERE asset_id = ?
            """,
            (1 if bool(is_enabled) else 0, _utc_now_iso(), normalized_asset_id),
        )
        connection.commit()
    finally:
        connection.close()


def delete_sequence_asset(db_path: str | Path, asset_id: str) -> None:
    ensure_sequence_asset_schema(db_path)

    normalized_asset_id = str(asset_id or "").strip()
    if not normalized_asset_id:
        raise ValueError("asset_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        pair_rows = connection.execute(
            """
            SELECT pair_id, pair_name
            FROM adaptor_pair
            WHERE adaptor_5p_asset_id = ? OR adaptor_3p_asset_id = ?
            ORDER BY pair_name, pair_id
            """,
            (normalized_asset_id, normalized_asset_id),
        ).fetchall()
        if pair_rows:
            pair_names = ", ".join(
                str(row["pair_name"]) or str(row["pair_id"])
                for row in pair_rows[:10]
            )
            raise ValueError(
                "Sequence asset is referenced by adaptor_pair rows and cannot be deleted until those pairs are removed: "
                f"{pair_names}"
            )

        connection.execute("DELETE FROM sequence_asset WHERE asset_id = ?", (normalized_asset_id,))
        connection.commit()
    finally:
        connection.close()


def register_adaptor_pair(
    db_path: str | Path,
    *,
    pair_name: str,
    adaptor_5p_asset_id: str,
    adaptor_3p_asset_id: str,
    pair_id: Optional[str] = None,
    notes: str = "",
    is_enabled: int = 1,
) -> str:
    ensure_sequence_asset_schema(db_path)

    normalized_pair_name = str(pair_name or "").strip()
    if not normalized_pair_name:
        raise ValueError("pair_name must not be empty.")

    normalized_5p = str(adaptor_5p_asset_id or "").strip()
    normalized_3p = str(adaptor_3p_asset_id or "").strip()
    if not normalized_5p or not normalized_3p:
        raise ValueError("Both adaptor_5p_asset_id and adaptor_3p_asset_id must be set.")
    if normalized_5p == normalized_3p:
        raise ValueError("Adaptor pair must use two distinct sequence assets.")

    details_5p = get_sequence_asset_details(db_path, normalized_5p)
    details_3p = get_sequence_asset_details(db_path, normalized_3p)
    if str(details_5p.get("asset_kind") or "").strip() != "adaptor_5p":
        raise ValueError(f"Selected 5' adaptor asset is not adaptor_5p: {normalized_5p}")
    if str(details_3p.get("asset_kind") or "").strip() != "adaptor_3p":
        raise ValueError(f"Selected 3' adaptor asset is not adaptor_3p: {normalized_3p}")

    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        if pair_id is None:
            base_id = _slugify_sequence_asset_id(f"pair_{normalized_pair_name}")
            normalized_pair_id = base_id
            suffix = 1
            while connection.execute(
                "SELECT 1 FROM adaptor_pair WHERE pair_id = ?",
                (normalized_pair_id,),
            ).fetchone() is not None:
                suffix += 1
                normalized_pair_id = f"{base_id}_{suffix}"
        else:
            normalized_pair_id = str(pair_id or "").strip()
            if not normalized_pair_id:
                raise ValueError("pair_id must not be empty when provided.")

        connection.execute(
            """
            INSERT INTO adaptor_pair (
                pair_id,
                pair_name,
                adaptor_5p_asset_id,
                adaptor_3p_asset_id,
                notes,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(pair_id) DO UPDATE SET
                pair_name = excluded.pair_name,
                adaptor_5p_asset_id = excluded.adaptor_5p_asset_id,
                adaptor_3p_asset_id = excluded.adaptor_3p_asset_id,
                notes = excluded.notes,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                normalized_pair_id,
                normalized_pair_name,
                normalized_5p,
                normalized_3p,
                str(notes or "").strip(),
                1 if bool(is_enabled) else 0,
                now,
                now,
            ),
        )
        connection.commit()
        return normalized_pair_id
    finally:
        connection.close()


def list_adaptor_pairs(
    db_path: str | Path,
    *,
    is_enabled: Optional[bool] = None,
) -> list[dict[str, Any]]:
    ensure_sequence_asset_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if is_enabled is not None:
        clauses.append("pair.is_enabled = ?")
        params.append(1 if bool(is_enabled) else 0)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    connection = connect_asset_db(db_path)
    try:
        rows = connection.execute(
            f"""
            SELECT
                pair.pair_id,
                pair.pair_name,
                pair.adaptor_5p_asset_id,
                pair.adaptor_3p_asset_id,
                COALESCE(asset5.display_name, '') AS adaptor_5p_display_name,
                COALESCE(asset3.display_name, '') AS adaptor_3p_display_name,
                COALESCE(asset5.spacer_seq, '') AS adaptor_5p_spacer_seq,
                COALESCE(asset3.spacer_seq, '') AS adaptor_3p_spacer_seq,
                LENGTH(COALESCE(asset5.normalized_sequence, '')) AS adaptor_5p_length_nt,
                LENGTH(COALESCE(asset3.normalized_sequence, '')) AS adaptor_3p_length_nt,
                COALESCE(pair.notes, '') AS notes,
                pair.is_enabled,
                pair.created_at,
                pair.updated_at
            FROM adaptor_pair AS pair
            LEFT JOIN sequence_asset AS asset5
              ON asset5.asset_id = pair.adaptor_5p_asset_id
            LEFT JOIN sequence_asset AS asset3
              ON asset3.asset_id = pair.adaptor_3p_asset_id
            {where_sql}
            ORDER BY pair.pair_name, pair.pair_id
            """,
            tuple(params),
        ).fetchall()
        return [
            {
                "pair_id": str(row["pair_id"]),
                "pair_name": str(row["pair_name"]),
                "adaptor_5p_asset_id": str(row["adaptor_5p_asset_id"]),
                "adaptor_3p_asset_id": str(row["adaptor_3p_asset_id"]),
                "adaptor_5p_display_name": str(row["adaptor_5p_display_name"]),
                "adaptor_3p_display_name": str(row["adaptor_3p_display_name"]),
                "adaptor_5p_spacer_seq": str(row["adaptor_5p_spacer_seq"]),
                "adaptor_3p_spacer_seq": str(row["adaptor_3p_spacer_seq"]),
                "adaptor_5p_length_nt": int(row["adaptor_5p_length_nt"]),
                "adaptor_3p_length_nt": int(row["adaptor_3p_length_nt"]),
                "notes": str(row["notes"]),
                "is_enabled": int(row["is_enabled"]),
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_adaptor_pair_details(db_path: str | Path, pair_id: str) -> dict[str, Any]:
    ensure_sequence_asset_schema(db_path)
    normalized_pair_id = str(pair_id or "").strip()
    if not normalized_pair_id:
        raise ValueError("pair_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                pair.pair_id,
                pair.pair_name,
                pair.adaptor_5p_asset_id,
                pair.adaptor_3p_asset_id,
                COALESCE(asset5.display_name, '') AS adaptor_5p_display_name,
                COALESCE(asset3.display_name, '') AS adaptor_3p_display_name,
                COALESCE(asset5.spacer_seq, '') AS adaptor_5p_spacer_seq,
                COALESCE(asset3.spacer_seq, '') AS adaptor_3p_spacer_seq,
                LENGTH(COALESCE(asset5.normalized_sequence, '')) AS adaptor_5p_length_nt,
                LENGTH(COALESCE(asset3.normalized_sequence, '')) AS adaptor_3p_length_nt,
                COALESCE(pair.notes, '') AS notes,
                pair.is_enabled,
                pair.created_at,
                pair.updated_at
            FROM adaptor_pair AS pair
            LEFT JOIN sequence_asset AS asset5
              ON asset5.asset_id = pair.adaptor_5p_asset_id
            LEFT JOIN sequence_asset AS asset3
              ON asset3.asset_id = pair.adaptor_3p_asset_id
            WHERE pair.pair_id = ?
            """,
            (normalized_pair_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Adaptor pair not found: {normalized_pair_id}")
        return {
            "pair_id": str(row["pair_id"]),
            "pair_name": str(row["pair_name"]),
            "adaptor_5p_asset_id": str(row["adaptor_5p_asset_id"]),
            "adaptor_3p_asset_id": str(row["adaptor_3p_asset_id"]),
            "adaptor_5p_display_name": str(row["adaptor_5p_display_name"]),
            "adaptor_3p_display_name": str(row["adaptor_3p_display_name"]),
            "adaptor_5p_spacer_seq": str(row["adaptor_5p_spacer_seq"]),
            "adaptor_3p_spacer_seq": str(row["adaptor_3p_spacer_seq"]),
            "adaptor_5p_length_nt": int(row["adaptor_5p_length_nt"]),
            "adaptor_3p_length_nt": int(row["adaptor_3p_length_nt"]),
            "notes": str(row["notes"]),
            "is_enabled": int(row["is_enabled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
    finally:
        connection.close()


def set_adaptor_pair_enabled(db_path: str | Path, pair_id: str, is_enabled: bool) -> None:
    ensure_sequence_asset_schema(db_path)
    normalized_pair_id = str(pair_id or "").strip()
    if not normalized_pair_id:
        raise ValueError("pair_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            UPDATE adaptor_pair
            SET is_enabled = ?, updated_at = ?
            WHERE pair_id = ?
            """,
            (1 if bool(is_enabled) else 0, _utc_now_iso(), normalized_pair_id),
        )
        connection.commit()
    finally:
        connection.close()


def delete_adaptor_pair(db_path: str | Path, pair_id: str) -> None:
    ensure_sequence_asset_schema(db_path)
    normalized_pair_id = str(pair_id or "").strip()
    if not normalized_pair_id:
        raise ValueError("pair_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        connection.execute("DELETE FROM adaptor_pair WHERE pair_id = ?", (normalized_pair_id,))
        connection.commit()
    finally:
        connection.close()


def record_sequence_asset_genome_audit(
    db_path: str | Path,
    *,
    asset_id: str,
    genome_id: str,
    audit_tool: str,
    audit_status: str,
    off_target_detected: bool,
    exact_hit_count: int = 0,
    near_hit_count: int = 0,
    total_hit_count: int = 0,
    max_identity: Optional[float] = None,
    max_qcov: Optional[float] = None,
    summary_json: Any = None,
    notes: str = "",
) -> None:
    ensure_sequence_asset_schema(db_path)
    get_sequence_asset_details(db_path, asset_id)
    get_genome_asset_details(db_path, genome_id)

    normalized_asset_id = str(asset_id or "").strip()
    normalized_genome_id = str(genome_id or "").strip()
    normalized_audit_tool = str(audit_tool or "").strip()
    normalized_audit_status = str(audit_status or "").strip()
    if not normalized_audit_tool:
        raise ValueError("audit_tool must not be empty.")
    if not normalized_audit_status:
        raise ValueError("audit_status must not be empty.")

    if summary_json is None:
        summary_payload = ""
    elif isinstance(summary_json, str):
        summary_payload = summary_json
    else:
        summary_payload = json.dumps(summary_json, indent=2, ensure_ascii=False)

    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO sequence_asset_genome_audit (
                asset_id,
                genome_id,
                audit_tool,
                audit_status,
                off_target_detected,
                exact_hit_count,
                near_hit_count,
                total_hit_count,
                max_identity,
                max_qcov,
                summary_json,
                notes,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id, genome_id) DO UPDATE SET
                audit_tool = excluded.audit_tool,
                audit_status = excluded.audit_status,
                off_target_detected = excluded.off_target_detected,
                exact_hit_count = excluded.exact_hit_count,
                near_hit_count = excluded.near_hit_count,
                total_hit_count = excluded.total_hit_count,
                max_identity = excluded.max_identity,
                max_qcov = excluded.max_qcov,
                summary_json = excluded.summary_json,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (
                normalized_asset_id,
                normalized_genome_id,
                normalized_audit_tool,
                normalized_audit_status,
                1 if bool(off_target_detected) else 0,
                int(exact_hit_count),
                int(near_hit_count),
                int(total_hit_count),
                max_identity,
                max_qcov,
                summary_payload,
                str(notes or "").strip(),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def list_sequence_asset_genome_audits(
    db_path: str | Path,
    *,
    asset_id: Optional[str] = None,
    genome_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    ensure_sequence_asset_schema(db_path)

    clauses: list[str] = []
    params: list[Any] = []
    if asset_id is not None:
        clauses.append("audit.asset_id = ?")
        params.append(str(asset_id).strip())
    if genome_id is not None:
        clauses.append("audit.genome_id = ?")
        params.append(str(genome_id).strip())
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    connection = connect_asset_db(db_path)
    try:
        rows = connection.execute(
            f"""
            SELECT
                audit.asset_id,
                asset.display_name AS asset_display_name,
                asset.asset_kind,
                audit.genome_id,
                genome.display_name AS genome_display_name,
                audit.audit_tool,
                audit.audit_status,
                audit.off_target_detected,
                audit.exact_hit_count,
                audit.near_hit_count,
                audit.total_hit_count,
                audit.max_identity,
                audit.max_qcov,
                COALESCE(audit.summary_json, '') AS summary_json,
                COALESCE(audit.notes, '') AS notes,
                audit.created_at,
                audit.updated_at
            FROM sequence_asset_genome_audit AS audit
            JOIN sequence_asset AS asset
              ON asset.asset_id = audit.asset_id
            JOIN genome_asset AS genome
              ON genome.genome_id = audit.genome_id
            {where_sql}
            ORDER BY asset.display_name, audit.genome_id
            """,
            tuple(params),
        ).fetchall()

        payload: list[dict[str, Any]] = []
        for row in rows:
            raw_summary = str(row["summary_json"])
            try:
                parsed_summary = json.loads(raw_summary) if raw_summary else None
            except Exception:
                parsed_summary = None

            payload.append(
                {
                    "asset_id": str(row["asset_id"]),
                    "asset_display_name": str(row["asset_display_name"]),
                    "asset_kind": str(row["asset_kind"]),
                    "genome_id": str(row["genome_id"]),
                    "genome_display_name": str(row["genome_display_name"]),
                    "audit_tool": str(row["audit_tool"]),
                    "audit_status": str(row["audit_status"]),
                    "off_target_detected": int(row["off_target_detected"]),
                    "exact_hit_count": int(row["exact_hit_count"]),
                    "near_hit_count": int(row["near_hit_count"]),
                    "total_hit_count": int(row["total_hit_count"]),
                    "max_identity": row["max_identity"],
                    "max_qcov": row["max_qcov"],
                    "summary_json": raw_summary,
                    "summary_payload": parsed_summary,
                    "notes": str(row["notes"]),
                    "created_at": str(row["created_at"]),
                    "updated_at": str(row["updated_at"]),
                }
            )
        return payload
    finally:
        connection.close()
_SEQUENCE_ASSET_AUDIT_DEFAULTS: dict[str, Any] = {
    "task": "blastn-short",
    "perc_identity": 95.0,
    "qcov_hsp_perc": 100.0,
    "max_hsps": 1,
    "max_target_seqs": 10,
    "threads": 1,
    "dust": "no",
    "soft_masking": "false",
}


def get_sequence_asset_audit_settings(db_path: str | Path) -> dict[str, Any]:
    payload = _load_json_setting(db_path, "sequence_asset_audit_settings_json", {})
    if not isinstance(payload, dict):
        payload = {}
    merged = dict(_SEQUENCE_ASSET_AUDIT_DEFAULTS)
    merged.update(payload)
    merged["task"] = str(merged.get("task") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["task"]).strip()
    merged["perc_identity"] = float(merged.get("perc_identity") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["perc_identity"])
    merged["qcov_hsp_perc"] = float(merged.get("qcov_hsp_perc") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["qcov_hsp_perc"])
    merged["max_hsps"] = int(merged.get("max_hsps") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["max_hsps"])
    merged["max_target_seqs"] = int(merged.get("max_target_seqs") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["max_target_seqs"])
    merged["threads"] = int(merged.get("threads") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["threads"])
    merged["dust"] = str(merged.get("dust") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["dust"]).strip()
    merged["soft_masking"] = str(merged.get("soft_masking") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["soft_masking"]).strip()
    return merged


def get_sequence_asset_audit_settings_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    merged = dict(_SEQUENCE_ASSET_AUDIT_DEFAULTS)
    merged.update(payload or {})
    merged["task"] = str(merged.get("task") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["task"]).strip()
    merged["perc_identity"] = float(merged.get("perc_identity") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["perc_identity"])
    merged["qcov_hsp_perc"] = float(merged.get("qcov_hsp_perc") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["qcov_hsp_perc"])
    merged["max_hsps"] = int(merged.get("max_hsps") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["max_hsps"])
    merged["max_target_seqs"] = int(merged.get("max_target_seqs") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["max_target_seqs"])
    merged["threads"] = int(merged.get("threads") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["threads"])
    merged["dust"] = str(merged.get("dust") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["dust"]).strip()
    merged["soft_masking"] = str(merged.get("soft_masking") or _SEQUENCE_ASSET_AUDIT_DEFAULTS["soft_masking"]).strip()
    return merged


def set_sequence_asset_audit_settings(db_path: str | Path, settings: dict[str, Any]) -> dict[str, Any]:
    normalized = get_sequence_asset_audit_settings_from_payload(settings or {})
    _save_json_setting(db_path, "sequence_asset_audit_settings_json", normalized)
    return normalized


# [P0053d-1] end


# [P0043b] begin
_DESIGN_RUN_SETTING_KEYS: dict[str, dict[str, object]] = {
    "candidate_generation": {
        "gap_nt": "design_gap_nt",
        "anchor_step_nt": "design_anchor_step_nt",
        "half_len_min_nt": "design_half_len_min_nt",
        "half_len_max_nt": "design_half_len_max_nt",
        "gc_min_fraction": "design_gc_min_fraction",
        "gc_max_fraction": "design_gc_max_fraction",
        "max_homopolymer_nt": "design_max_homopolymer_nt",
        "low_complexity_entropy_min": "design_low_complexity_entropy_min",
        "repeat_motif_min_repeats_2mer": "design_repeat_motif_min_repeats_2mer",
        "repeat_motif_min_repeats_3mer": "design_repeat_motif_min_repeats_3mer",
        "repeat_motif_min_repeats_4mer": "design_repeat_motif_min_repeats_4mer",
    },
    "search_defaults": {
        "bowtie2": {
            "alignment_mode": "search_bowtie2_alignment_mode",
            "sensitivity_preset": "search_bowtie2_sensitivity_preset",
            "no_unaligned": "search_bowtie2_no_unaligned",
        },
        "blast_short": {
            "task": "search_blast_task",
            "dust": "search_blast_dust",
            "soft_masking": "search_blast_soft_masking",
            "outfmt": "search_blast_outfmt",
            "perc_identity": "search_blast_perc_identity",
        },
    },
}


def _packaged_design_defaults_path() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "resources"
        / "defaults"
        / "design_search_defaults.json"
    )


def _load_packaged_design_defaults() -> dict[str, Any]:
    from split_probe_designer.scientific_contracts import BLAST_OUTFMT
    path = _packaged_design_defaults_path()
    if not path.exists():
        raise FileNotFoundError(f"Packaged design defaults file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Packaged design defaults must be a JSON object.")
    payload['search_defaults']['blast_short']['outfmt'] = BLAST_OUTFMT
    return payload


def _coerce_setting_string(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def _coerce_setting_bool(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


S1_V200_ARM_DEFAULTS_MIGRATION_ID = "S1_V200_ARM_DEFAULTS_MIGRATION_V1"
S1_V200_LEGACY_APP_HALF_LENGTHS = (18, 23)
S1_V200_CURRENT_APP_HALF_LENGTHS = (23, 27)


def _s1_v200_current_default_sections() -> dict[str, dict[str, object]]:
    return {
        "sweep": {
            "probe_len_min": 48,
            "probe_len_pref": 52,
            "probe_len_max": 56,
            "half_len_min": 23,
            "half_len_pref": 25,
            "half_len_max": 27,
            "scan_step": 1,
            "gap_nt": 2,
        },
        "search": {
            "bt2_enabled": True,
            "blast_enabled": True,
            "percent_identity": 85.0,
            "query_coverage": 100.0,
            "max_hsps": 1,
            "full_length_mode": True,
        },
        "primer3": {
            "tm_min": 58.0,
            "tm_pref": 60.0,
            "tm_max": 64.0,
            "gc_min": 40.0,
            "gc_max": 65.0,
            "salt_monovalent_mM": 50.0,
            "salt_divalent_mM": 1.5,
            "dntp_mM": 0.6,
            "dna_concentration_nM": 50.0,
            "tm_formula": 1,
            "salt_corrections": 1,
        },
        "scoring": {
            "offtarget_penalty": 100.0,
            "tm_penalty": 10.0,
            "gc_penalty": 10.0,
            "repeat_penalty": 25.0,
        },
    }


def _current_design_parameter_default_sections() -> dict[str, dict[str, object]]:
    sections = _s1_v200_current_default_sections()
    sections["primer3"].update(
        tm_min=61.5,
        tm_pref=64.0,
        tm_max=66.5,
    )
    sections["search"].pop("max_hsps", None)
    sections["search"]["max_qualifying_loci"] = 1
    for stale_key in ("probe_len_min", "probe_len_pref", "probe_len_max", "half_len_pref"):
        sections["sweep"].pop(stale_key, None)
    sections["scoring"] = {
        "score_contract_version": "weighted_score_v1",
        "tm_quality_weight": 1.0,
        "primer3_quality_weight": 1.0,
        "repeat_quality_weight": 1.0,
        "structure_quality_weight": 1.0,
        "primer3_penalty_reference_max": 150.0,
        "primer3_normalization_method": "fixed_reference",
        "primer3_reference_basis": "empirical_multi_run_p95_v1",
        "structure_alert_threshold": 3.0,
        "structure_score_reference": 8.0,
    }
    return sections


def _s1_v200_legacy_default_sections() -> dict[str, dict[str, object]]:
    return {
        "sweep": {
            "probe_len_min": 18,
            "probe_len_pref": 20,
            "probe_len_max": 24,
            "half_len_min": 9,
            "half_len_pref": 10,
            "half_len_max": 12,
            "scan_step": 1,
        },
        "search": {
            "bt2_enabled": True,
            "blast_enabled": True,
            "percent_identity": 85.0,
            "query_coverage": 100.0,
            "max_hsps": 1,
            "full_length_mode": True,
        },
        "primer3": {
            "tm_min": 58.0,
            "tm_pref": 60.0,
            "tm_max": 64.0,
            "gc_min": 35.0,
            "gc_max": 65.0,
            "adaptor_aware_quality": True,
        },
        "scoring": {
            "offtarget_penalty": 100.0,
            "tm_penalty": 10.0,
            "gc_penalty": 10.0,
            "repeat_penalty": 25.0,
        },
    }


def _s1_v200_legacy_stringent_sections() -> dict[str, dict[str, object]]:
    sections = _s1_v200_legacy_default_sections()
    sections["search"] = {
        "bt2_enabled": True,
        "blast_enabled": True,
        "percent_identity": 90.0,
        "query_coverage": 100.0,
        "max_hsps": 1,
        "full_length_mode": True,
    }
    return sections


def _s1_v200_current_stringent_sections() -> dict[str, dict[str, object]]:
    sections = _s1_v200_current_default_sections()
    sections["search"] = {
        "bt2_enabled": True,
        "blast_enabled": True,
        "percent_identity": 90.0,
        "query_coverage": 100.0,
        "max_hsps": 1,
        "full_length_mode": True,
    }
    return sections


S1_V200_BUILTIN_PRESET_MIGRATION_SEEDS: dict[str, dict[str, dict[str, dict[str, object]]]] = {
    "default": {"old": _s1_v200_legacy_default_sections(), "new": _s1_v200_current_default_sections()},
    "stringent_offtarget": {"old": _s1_v200_legacy_stringent_sections(), "new": _s1_v200_current_stringent_sections()},
}


def _s1_json_loads_object(raw: object) -> dict[str, object]:
    try:
        payload = json.loads(str(raw or "{}"))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _s1_sections_from_preset_row(row: sqlite3.Row | dict[str, object]) -> dict[str, dict[str, object]]:
    return {
        "sweep": _s1_json_loads_object(row["sweep_json"]),
        "search": _s1_json_loads_object(row["search_json"]),
        "primer3": _s1_json_loads_object(row["primer3_json"]),
        "scoring": _s1_json_loads_object(row["scoring_json"]),
    }


def _s1_sections_equal(left: dict[str, dict[str, object]], right: dict[str, dict[str, object]]) -> bool:
    return json.dumps(left, ensure_ascii=False, sort_keys=True, separators=(",", ":")) == json.dumps(
        right, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _s1_table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _s1_create_migration_audit_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS app_migration_audit (
            migration_audit_pk INTEGER PRIMARY KEY,
            migration_id TEXT NOT NULL,
            status TEXT NOT NULL,
            dry_run INTEGER NOT NULL DEFAULT 0,
            planned_json TEXT NOT NULL,
            changed_json TEXT NOT NULL,
            skipped_json TEXT NOT NULL,
            errors_json TEXT NOT NULL,
            backup_path TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_migration_audit_id ON app_migration_audit(migration_id)"
    )


def _s1_read_app_setting_from_connection(connection: sqlite3.Connection, key: str) -> str | None:
    if not _s1_table_exists(connection, "app_setting"):
        return None
    row = connection.execute(
        "SELECT setting_value FROM app_setting WHERE setting_key = ?",
        (key,),
    ).fetchone()
    if row is None:
        return None
    return str(row["setting_value"])


def _s1_set_app_setting_in_connection(connection: sqlite3.Connection, key: str, value: str, now: str) -> None:
    connection.execute(
        """
        INSERT INTO app_setting(setting_key, setting_value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(setting_key) DO UPDATE SET
            setting_value = excluded.setting_value,
            updated_at = excluded.updated_at
        """,
        (key, value, now),
    )


def _s1_migration_marker(connection: sqlite3.Connection) -> dict[str, object] | None:
    raw = _s1_read_app_setting_from_connection(connection, S1_V200_ARM_DEFAULTS_MIGRATION_ID)
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"status": "malformed", "raw": raw}
    return payload if isinstance(payload, dict) else {"status": "malformed", "raw": raw}


def _s1_backup_sqlite_db(db_path: Path, backup_dir: Path | None = None) -> Path:
    if not db_path.exists():
        raise FileNotFoundError(f"Cannot back up missing database: {db_path}")
    destination_dir = backup_dir or db_path.parent
    destination_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # Reserve a unique name, including retries in the same second. Never
    # overwrite an earlier recovery image.
    with tempfile.NamedTemporaryFile(
        prefix=f"{db_path.stem}.{S1_V200_ARM_DEFAULTS_MIGRATION_ID}.{stamp}.",
        suffix=".sqlite3", dir=destination_dir, delete=False,
    ) as reserved:
        backup_path = Path(reserved.name)
    try:
        # A separate reader includes committed WAL frames. The migration holds
        # BEGIN IMMEDIATE against other writers before reading/planning.
        source = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
        try:
            destination = sqlite3.connect(str(backup_path))
            try:
                source.backup(destination)
                destination.commit()
                if destination.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError(f"SQLite backup integrity check failed: {backup_path}")
            finally:
                destination.close()
        finally:
            source.close()
        with backup_path.open("rb") as durable:
            os.fsync(durable.fileno())
        directory_fd = os.open(destination_dir, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            backup_path.unlink()
        except OSError as cleanup_error:
            logging.getLogger(__name__).warning("Could not remove incomplete migration backup %s: %s", backup_path, cleanup_error)
        raise
    return backup_path


def _s1_open_db_for_dry_run(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"Dry-run database does not exist: {db_path}")
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _s1_plan_app_setting_migration(connection: sqlite3.Connection) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    changes: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    min_raw = _s1_read_app_setting_from_connection(connection, "design_half_len_min_nt")
    max_raw = _s1_read_app_setting_from_connection(connection, "design_half_len_max_nt")
    if min_raw is None and max_raw is None:
        skipped.append({"target": "app_settings", "reason": "missing_half_length_settings"})
        return changes, skipped
    try:
        min_value = int(str(min_raw))
        max_value = int(str(max_raw))
    except (TypeError, ValueError):
        skipped.append({"target": "app_settings", "reason": "malformed_half_length_settings", "old": {"design_half_len_min_nt": min_raw, "design_half_len_max_nt": max_raw}})
        return changes, skipped
    if (min_value, max_value) == S1_V200_LEGACY_APP_HALF_LENGTHS:
        changes.append({"target": "app_settings", "kind": "legacy_app_half_lengths", "old": {"design_half_len_min_nt": min_value, "design_half_len_max_nt": max_value}, "new": {"design_half_len_min_nt": S1_V200_CURRENT_APP_HALF_LENGTHS[0], "design_half_len_max_nt": S1_V200_CURRENT_APP_HALF_LENGTHS[1]}})
    elif (min_value, max_value) == S1_V200_CURRENT_APP_HALF_LENGTHS:
        skipped.append({"target": "app_settings", "reason": "already_current", "old": {"design_half_len_min_nt": min_value, "design_half_len_max_nt": max_value}})
    else:
        skipped.append({"target": "app_settings", "reason": "custom_or_partial_override_preserved", "old": {"design_half_len_min_nt": min_value, "design_half_len_max_nt": max_value}})
    return changes, skipped


def _s1_plan_preset_migration(connection: sqlite3.Connection) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    changes: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    if not (_s1_table_exists(connection, "design_parameter_preset") and _s1_table_exists(connection, "design_parameter_preset_values")):
        skipped.append({"target": "presets", "reason": "preset_tables_absent"})
        return changes, skipped
    rows = connection.execute(
        """
        SELECT p.preset_id, p.preset_name, p.is_enabled,
               v.sweep_json, v.search_json, v.primer3_json, v.scoring_json
          FROM design_parameter_preset AS p
          JOIN design_parameter_preset_values AS v ON v.preset_id = p.preset_id
         ORDER BY p.preset_id
        """
    ).fetchall()
    for row in rows:
        preset_id = str(row["preset_id"] or "")
        sections = _s1_sections_from_preset_row(row)
        seed = S1_V200_BUILTIN_PRESET_MIGRATION_SEEDS.get(preset_id)
        if seed is None:
            skipped.append({"target": f"preset:{preset_id}", "reason": "user_or_non_s1_builtin_preset_preserved"})
            continue
        if _s1_sections_equal(sections, seed["new"]):
            skipped.append({"target": f"preset:{preset_id}", "reason": "already_current_builtin_seed"})
            continue
        if not _s1_sections_equal(sections, seed["old"]):
            skipped.append({"target": f"preset:{preset_id}", "reason": "builtin_preset_payload_not_exact_legacy_seed_preserved"})
            continue
        changes.append({"target": f"preset:{preset_id}", "kind": "legacy_builtin_preset_seed", "preset_id": preset_id, "old": seed["old"], "new": seed["new"]})
    return changes, skipped


def _s1_apply_change(connection: sqlite3.Connection, change: dict[str, object], now: str) -> None:
    if change.get("target") == "app_settings":
        new_values = dict(change.get("new") or {})
        _s1_set_app_setting_in_connection(connection, "design_half_len_min_nt", str(new_values["design_half_len_min_nt"]), now)
        _s1_set_app_setting_in_connection(connection, "design_half_len_max_nt", str(new_values["design_half_len_max_nt"]), now)
        return
    if change.get("kind") == "legacy_builtin_preset_seed":
        preset_id = str(change["preset_id"])
        new_sections = dict(change.get("new") or {})
        if _s1_sections_equal(new_sections, _s1_v200_current_default_sections()) or _s1_sections_equal(new_sections, _s1_v200_current_stringent_sections()):
            sanitized = _current_design_parameter_default_sections()
            if preset_id == "stringent_offtarget":
                sanitized["search"] = dict(_s1_v200_current_stringent_sections()["search"])
            new_sections = sanitized
        connection.execute(
            """
            UPDATE design_parameter_preset_values
               SET sweep_json = ?, search_json = ?, primer3_json = ?, scoring_json = ?, updated_at = ?
             WHERE preset_id = ?
            """,
            (_json_dumps_sorted(dict(new_sections["sweep"])), _json_dumps_sorted(dict(new_sections["search"])), _json_dumps_sorted(dict(new_sections["primer3"])), _json_dumps_sorted(dict(new_sections["scoring"])), now, preset_id),
        )
        connection.execute("UPDATE design_parameter_preset SET updated_at = ? WHERE preset_id = ?", (now, preset_id))
        return
    raise ValueError(f"Unknown S1 migration change: {change}")


def migrate_s1_v200_arm_defaults(
    db_path: str | Path,
    *,
    dry_run: bool = False,
    create_backup: bool = True,
    backup_dir: str | Path | None = None,
    _inject_failure_after_changes: bool = False,
    _force_backup_error: bool = False,
) -> dict[str, object]:
    """Migrate exact-match legacy S1 arm-length defaults to v2.0.0 defaults.

    Dry-run is strictly read-only: it does not create schema, markers, backups,
    or audit rows. Non-dry runs are idempotent. A write reservation stabilizes
    planning and the committed preimage; when requested, a durable SQLite
    backup precedes all schema/data changes, which share one transaction.
    """
    path = Path(db_path).expanduser().resolve()
    report: dict[str, object] = {
        "migration_id": S1_V200_ARM_DEFAULTS_MIGRATION_ID,
        "dry_run": bool(dry_run),
        "already_applied": False,
        "planned_changes": [],
        "changed": [],
        "skipped": [],
        "errors": [],
        "backup_path": "",
        "status": "planned" if dry_run else "not_started",
    }
    connection: sqlite3.Connection | None = None
    try:
        if dry_run:
            connection = _s1_open_db_for_dry_run(path)
        else:
            connection = connect_asset_db(path)
            # Lock out competing writers before planning, but do not prepare
            # or commit schema until the committed preimage is durable.
            connection.execute("BEGIN IMMEDIATE")
            marker = _s1_migration_marker(connection)
        app_changes, app_skipped = _s1_plan_app_setting_migration(connection)
        preset_changes, preset_skipped = _s1_plan_preset_migration(connection)
        planned_changes = app_changes + preset_changes
        skipped = app_skipped + preset_skipped
        report["planned_changes"] = planned_changes
        report["skipped"] = skipped
        if dry_run:
            report["status"] = "planned"
            return report
        if marker and marker.get("status") == "success" and not planned_changes:
            report["already_applied"] = True
            report["status"] = "already_applied"
            report["skipped"] = skipped + [{"target": "migration", "reason": "success_marker_present"}]
            return report
        if not planned_changes:
            report["status"] = "success"
            return report
        if _force_backup_error and planned_changes:
            raise RuntimeError("Forced S1 backup failure for test")
        backup_path = ""
        if create_backup and planned_changes:
            backup_destination = Path(backup_dir).expanduser().resolve() if backup_dir else None
            backup_path = str(_s1_backup_sqlite_db(path, backup_destination))
            report["backup_path"] = backup_path
        now = _utc_now_iso()
        changed: list[dict[str, object]] = []
        # executescript would implicitly commit the outer transaction. Execute
        # complete schema statements individually so DDL and data roll back
        # together, including an interrupted first migration of a legacy DB.
        statement = ""
        for line in Path(__file__).with_name("asset_schema.sql").read_text(encoding="utf-8").splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                connection.execute(statement)
                statement = ""
        _s1_create_migration_audit_schema(connection)
        for change in planned_changes:
            _s1_apply_change(connection, change, now)
            changed.append(change)
            if _inject_failure_after_changes:
                raise RuntimeError("Injected S1 migration failure after applying changes")
        marker_payload = {
            "migration_id": S1_V200_ARM_DEFAULTS_MIGRATION_ID,
            "status": "success",
            "changed_count": len(changed),
            "completed_at": now,
            "backup_path": backup_path,
        }
        _s1_set_app_setting_in_connection(connection, S1_V200_ARM_DEFAULTS_MIGRATION_ID, json.dumps(marker_payload, sort_keys=True), now)
        connection.execute(
            """
            INSERT INTO app_migration_audit(
                migration_id, status, dry_run, planned_json, changed_json, skipped_json,
                errors_json, backup_path, started_at, completed_at
            ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
            """,
            (S1_V200_ARM_DEFAULTS_MIGRATION_ID, "success", _json_dumps_sorted({"planned_changes": planned_changes}), _json_dumps_sorted({"changed": changed}), _json_dumps_sorted({"skipped": skipped}), _json_dumps_sorted({"errors": []}), backup_path, now, now),
        )
        connection.commit()
        report["changed"] = changed
        report["status"] = "success"
        return report
    except Exception as exc:
        if connection is not None and not dry_run:
            connection.rollback()
        report["status"] = "failed"
        report["errors"] = [{"message": str(exc), "type": type(exc).__name__}]
        return report
    finally:
        if connection is not None:
            connection.close()


def _flatten_design_run_defaults(payload: dict[str, Any]) -> dict[str, str]:
    candidate = dict(payload.get("candidate_generation") or {})
    search_defaults = dict(payload.get("search_defaults") or {})
    bowtie2 = dict(search_defaults.get("bowtie2") or {})
    blast_short = dict(search_defaults.get("blast_short") or {})

    return {
        "design_gap_nt": _coerce_setting_string(candidate["gap_nt"]),
        "design_anchor_step_nt": _coerce_setting_string(candidate["anchor_step_nt"]),
        "design_half_len_min_nt": _coerce_setting_string(candidate["half_len_min_nt"]),
        "design_half_len_max_nt": _coerce_setting_string(candidate["half_len_max_nt"]),
        "design_gc_min_fraction": _coerce_setting_string(candidate["gc_min_fraction"]),
        "design_gc_max_fraction": _coerce_setting_string(candidate["gc_max_fraction"]),
        "design_max_homopolymer_nt": _coerce_setting_string(candidate["max_homopolymer_nt"]),
        "design_low_complexity_entropy_min": _coerce_setting_string(candidate["low_complexity_entropy_min"]),
        "design_repeat_motif_min_repeats_2mer": _coerce_setting_string(candidate["repeat_motif_min_repeats_2mer"]),
        "design_repeat_motif_min_repeats_3mer": _coerce_setting_string(candidate["repeat_motif_min_repeats_3mer"]),
        "design_repeat_motif_min_repeats_4mer": _coerce_setting_string(candidate["repeat_motif_min_repeats_4mer"]),
        "search_bowtie2_alignment_mode": _coerce_setting_string(bowtie2["alignment_mode"]),
        "search_bowtie2_sensitivity_preset": _coerce_setting_string(bowtie2["sensitivity_preset"]),
        "search_bowtie2_no_unaligned": _coerce_setting_string(bowtie2["no_unaligned"]),
        "search_blast_task": _coerce_setting_string(blast_short["task"]),
        "search_blast_dust": _coerce_setting_string(blast_short["dust"]),
        "search_blast_soft_masking": _coerce_setting_string(blast_short["soft_masking"]),
        "search_blast_outfmt": _coerce_setting_string(blast_short["outfmt"]),
        "search_blast_perc_identity": _coerce_setting_string(blast_short["perc_identity"]),
    }


def ensure_design_run_defaults(db_path: str | Path) -> None:
    connection = connect_asset_db(db_path)
    try:
        if not _s1_table_exists(connection, "app_setting"):
            return
    finally:
        connection.close()
    flat_defaults = _flatten_design_run_defaults(_load_packaged_design_defaults())
    for setting_key, default_value in flat_defaults.items():
        current = get_app_setting(db_path, setting_key, None)
        if current is None:
            set_app_setting(db_path, setting_key, default_value)


    # [P0060b-r4] begin
    if get_app_setting(db_path, "full_probe_qc_engine", None) is None:
        set_app_setting(db_path, "full_probe_qc_engine", "viennarna")
    # [P0060b-r4] end
    migrate_s1_v200_arm_defaults(db_path)

def get_design_run_defaults(db_path: str | Path) -> dict[str, Any]:
    ensure_design_run_defaults(db_path)
    packaged_defaults = _flatten_design_run_defaults(_load_packaged_design_defaults())

    return {
        "candidate_generation": {
            "gap_nt": int(get_app_setting(db_path, "design_gap_nt", packaged_defaults["design_gap_nt"]) or packaged_defaults["design_gap_nt"]),
            "anchor_step_nt": int(get_app_setting(db_path, "design_anchor_step_nt", packaged_defaults["design_anchor_step_nt"]) or packaged_defaults["design_anchor_step_nt"]),
            "half_len_min_nt": int(get_app_setting(db_path, "design_half_len_min_nt", packaged_defaults["design_half_len_min_nt"]) or packaged_defaults["design_half_len_min_nt"]),
            "half_len_max_nt": int(get_app_setting(db_path, "design_half_len_max_nt", packaged_defaults["design_half_len_max_nt"]) or packaged_defaults["design_half_len_max_nt"]),
            "gc_min_fraction": float(get_app_setting(db_path, "design_gc_min_fraction", packaged_defaults["design_gc_min_fraction"]) or packaged_defaults["design_gc_min_fraction"]),
            "gc_max_fraction": float(get_app_setting(db_path, "design_gc_max_fraction", packaged_defaults["design_gc_max_fraction"]) or packaged_defaults["design_gc_max_fraction"]),
            "max_homopolymer_nt": int(get_app_setting(db_path, "design_max_homopolymer_nt", packaged_defaults["design_max_homopolymer_nt"]) or packaged_defaults["design_max_homopolymer_nt"]),
            "low_complexity_entropy_min": float(get_app_setting(db_path, "design_low_complexity_entropy_min", packaged_defaults["design_low_complexity_entropy_min"]) or packaged_defaults["design_low_complexity_entropy_min"]),
            "repeat_motif_min_repeats_2mer": int(get_app_setting(db_path, "design_repeat_motif_min_repeats_2mer", packaged_defaults["design_repeat_motif_min_repeats_2mer"]) or packaged_defaults["design_repeat_motif_min_repeats_2mer"]),
            "repeat_motif_min_repeats_3mer": int(get_app_setting(db_path, "design_repeat_motif_min_repeats_3mer", packaged_defaults["design_repeat_motif_min_repeats_3mer"]) or packaged_defaults["design_repeat_motif_min_repeats_3mer"]),
            "repeat_motif_min_repeats_4mer": int(get_app_setting(db_path, "design_repeat_motif_min_repeats_4mer", packaged_defaults["design_repeat_motif_min_repeats_4mer"]) or packaged_defaults["design_repeat_motif_min_repeats_4mer"]),
        },
        "search_defaults": {
            "bowtie2": {
                "alignment_mode": str(get_app_setting(db_path, "search_bowtie2_alignment_mode", packaged_defaults["search_bowtie2_alignment_mode"]) or packaged_defaults["search_bowtie2_alignment_mode"]).strip(),
                "sensitivity_preset": str(get_app_setting(db_path, "search_bowtie2_sensitivity_preset", packaged_defaults["search_bowtie2_sensitivity_preset"]) or packaged_defaults["search_bowtie2_sensitivity_preset"]).strip(),
                "no_unaligned": _coerce_setting_bool(get_app_setting(db_path, "search_bowtie2_no_unaligned", packaged_defaults["search_bowtie2_no_unaligned"]) or packaged_defaults["search_bowtie2_no_unaligned"]),
            },
            "blast_short": {
                "task": str(get_app_setting(db_path, "search_blast_task", packaged_defaults["search_blast_task"]) or packaged_defaults["search_blast_task"]).strip(),
                "dust": str(get_app_setting(db_path, "search_blast_dust", packaged_defaults["search_blast_dust"]) or packaged_defaults["search_blast_dust"]).strip(),
                "soft_masking": str(get_app_setting(db_path, "search_blast_soft_masking", packaged_defaults["search_blast_soft_masking"]) or packaged_defaults["search_blast_soft_masking"]).strip(),
                "outfmt": str(get_app_setting(db_path, "search_blast_outfmt", packaged_defaults["search_blast_outfmt"]) or packaged_defaults["search_blast_outfmt"]).strip(),
                "perc_identity": float(get_app_setting(db_path, "search_blast_perc_identity", packaged_defaults["search_blast_perc_identity"]) or packaged_defaults["search_blast_perc_identity"]),
            },
        },
    }


def set_design_run_defaults(db_path: str | Path, defaults_payload: dict[str, Any]) -> None:
    flat_defaults = _flatten_design_run_defaults(defaults_payload)
    for setting_key, setting_value in flat_defaults.items():
        set_app_setting(db_path, setting_key, setting_value)


def reset_design_run_defaults_to_packaged(db_path: str | Path) -> dict[str, Any]:
    defaults_payload = _load_packaged_design_defaults()
    set_design_run_defaults(db_path, defaults_payload)
    return get_design_run_defaults(db_path)
# [P0043b] end


# [P0010] begin
def get_environment_config(db_path: str | Path, config_name: str = "default") -> dict[str, Any]:
    default_config = {
        "config_name": config_name,
        "resolution_mode": "conda_env",
        "conda_executable_path": "",
        "conda_env_name": "split-probe-designer",
        "env_python_path": "",
        "auto_detect_on_startup": 1,
        "last_test_status": "",
        "last_test_message": "",
        "last_detected_tools_json": "",
        "updated_at": "",
    }
    connection = connect_asset_db(db_path)
    try:
        try:
            row = connection.execute(
                """
                SELECT
                    config_name,
                    resolution_mode,
                    conda_executable_path,
                    conda_env_name,
                    env_python_path,
                    auto_detect_on_startup,
                    last_test_status,
                    last_test_message,
                    last_detected_tools_json,
                    updated_at
                FROM environment_config
                WHERE config_name = ?
                """,
                (config_name,),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table: environment_config" in str(exc):
                return default_config
            raise

        if row is None:
            return default_config

        return {key: row[key] for key in row.keys()}
    finally:
        connection.close()


def set_environment_config(
    db_path: str | Path,
    *,
    config_name: str = "default",
    resolution_mode: str,
    conda_executable_path: str,
    conda_env_name: str,
    env_python_path: str,
    auto_detect_on_startup: int,
    last_test_status: str = "",
    last_test_message: str = "",
    last_detected_tools_json: str = "",
) -> None:
    if resolution_mode not in {"conda_env", "external_path"}:
        raise ValueError(f"Unsupported resolution_mode: {resolution_mode}")

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO environment_config(
                config_name,
                resolution_mode,
                conda_executable_path,
                conda_env_name,
                env_python_path,
                auto_detect_on_startup,
                last_test_status,
                last_test_message,
                last_detected_tools_json,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(config_name) DO UPDATE SET
                resolution_mode = excluded.resolution_mode,
                conda_executable_path = excluded.conda_executable_path,
                conda_env_name = excluded.conda_env_name,
                env_python_path = excluded.env_python_path,
                auto_detect_on_startup = excluded.auto_detect_on_startup,
                last_test_status = excluded.last_test_status,
                last_test_message = excluded.last_test_message,
                last_detected_tools_json = excluded.last_detected_tools_json,
                updated_at = excluded.updated_at
            """,
            (
                config_name,
                resolution_mode,
                conda_executable_path,
                conda_env_name,
                env_python_path,
                int(auto_detect_on_startup),
                last_test_status,
                last_test_message,
                last_detected_tools_json,
                _utc_now_iso(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


_EXTERNAL_PROFILE_COLUMNS = {
    "profile_schema_version": "INTEGER",
    "config_fingerprint": "TEXT",
    "profile_json": "TEXT",
    "verified_fingerprint": "TEXT",
    "last_verified_at": "TEXT",
    "validation_method": "TEXT",
}


def _environment_config_columns(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(environment_config)").fetchall()
    }


def get_external_tool_profile(
    db_path: str | Path,
    config_name: str = "default",
) -> dict[str, Any] | None:
    """Read a v2 profile without mutating a legacy database."""
    connection = connect_asset_db(db_path)
    try:
        columns = _environment_config_columns(connection)
        if not set(_EXTERNAL_PROFILE_COLUMNS).issubset(columns):
            return None
        row = connection.execute(
            """
            SELECT profile_schema_version, config_fingerprint, profile_json,
                   verified_fingerprint, last_verified_at, validation_method
            FROM environment_config WHERE config_name = ?
            """,
            (config_name,),
        ).fetchone()
        if row is None or not str(row["profile_json"] or "").strip():
            return None
        payload = json.loads(str(row["profile_json"]))
        profile = validate_external_tool_profile(payload)
        profile["verified_fingerprint"] = str(row["verified_fingerprint"] or "")
        profile["last_verified_at"] = str(row["last_verified_at"] or "")
        profile["validation_method"] = str(row["validation_method"] or "")
        return profile
    finally:
        connection.close()


def save_external_tool_profile(
    db_path: str | Path,
    profile: dict[str, Any],
) -> None:
    """Explicitly migrate/write one named profile; callers invoke this on Save only."""
    payload = validate_external_tool_profile(profile)
    config_name = str(payload.get("config_name") or "default").strip() or "default"
    fingerprint = str(payload["configuration_fingerprint"])
    validation = dict(payload.get("validation") or {})
    verified_fingerprint = str(validation.get("verified_fingerprint") or "")
    last_verified_at = str(validation.get("last_verified_at") or "")
    validation_method = str(validation.get("validation_method") or "")

    connection = connect_asset_db(db_path)
    try:
        columns = _environment_config_columns(connection)
        for column_name, column_type in _EXTERNAL_PROFILE_COLUMNS.items():
            if column_name not in columns:
                connection.execute(
                    f"ALTER TABLE environment_config ADD COLUMN {column_name} {column_type}"
                )
        cursor = connection.execute(
            """
            UPDATE environment_config
            SET profile_schema_version = ?, config_fingerprint = ?, profile_json = ?,
                verified_fingerprint = ?, last_verified_at = ?, validation_method = ?,
                updated_at = ?
            WHERE config_name = ?
            """,
            (
                PROFILE_SCHEMA_VERSION,
                fingerprint,
                serialize_external_tool_profile(payload),
                verified_fingerprint,
                last_verified_at,
                validation_method,
                _utc_now_iso(),
                config_name,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError(
                f"Environment configuration must be saved before its profile: {config_name}"
            )
        connection.commit()
    finally:
        connection.close()


# [P0060b-r5b-4a-rev] begin
def _read_external_tool_config_rows(db_path: str | Path) -> dict[str, dict[str, Any]]:
    connection = connect_asset_db(db_path)
    try:
        try:
            rows = connection.execute(
                """
                SELECT
                    tool_name,
                    executable_path,
                    resolution_mode,
                    is_enabled,
                    detected_version,
                    last_test_status,
                    last_test_message,
                    updated_at
                FROM external_tool_config
                ORDER BY tool_name
                """
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table: external_tool_config" in str(exc):
                return {}
            raise

        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            result[str(row["tool_name"])] = {key: row[key] for key in row.keys()}
        return result
    finally:
        connection.close()


_EXTERNAL_TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "primer3_python": {
        "display_name": "primer3_python",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "executables": {
            "primer3_python": {
                "label": "Python executable",
                "executable_name": "python",
                "aliases": ("primer3_python", "primer3", "python", "python3"),
            },
        },
    },
    "bowtie2": {
        "display_name": "bowtie2",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "executables": {
            "bowtie2": {
                "label": "bowtie2",
                "executable_name": "bowtie2",
                "aliases": ("bowtie2",),
            },
        },
    },
    "bowtie2-build": {
        "display_name": "bowtie2-build",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "executables": {
            "bowtie2-build": {
                "label": "bowtie2-build",
                "executable_name": "bowtie2-build",
                "aliases": ("bowtie2-build", "bowtie2_build", "bowtie2build", "bowtie2-build-s"),
            },
        },
    },
    "blastn": {
        "display_name": "blastn",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "executables": {
            "blastn": {
                "label": "blastn",
                "executable_name": "blastn",
                "aliases": ("blastn",),
            },
        },
    },
    "makeblastdb": {
        "display_name": "makeblastdb",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "executables": {
            "makeblastdb": {
                "label": "makeblastdb",
                "executable_name": "makeblastdb",
                "aliases": ("makeblastdb", "make_blast_db"),
            },
        },
    },
    "viennarna": {
        "display_name": "ViennaRNA",
        "allowed_modes": ("conda_env", "external_path"),
        "default_mode": "conda_env",
        "install_mode_key": "viennarna_install_mode",
        "conda_env_key": "viennarna_conda_env",
        "executables": {
            "RNAfold": {
                "label": "RNAfold",
                "executable_name": "RNAfold",
                "path_key": "viennarna_rnafold_path",
                "aliases": ("RNAfold", "rnafold", "viennarna", "ViennaRNA"),
            },
            "RNAduplex": {
                "label": "RNAduplex",
                "executable_name": "RNAduplex",
                "path_key": "viennarna_rnaduplex_path",
                "aliases": ("RNAduplex", "rnaduplex"),
            },
        },
    },
    "rnastructure": {
        "display_name": "RNAstructure",
        "allowed_modes": ("external_path",),
        "default_mode": "external_path",
        "install_mode_key": "rnastructure_install_mode",
        "executable_dir_key": "rnastructure_executable_dir",
        "executables": {
            "Fold": {
                "label": "Fold",
                "executable_name": "Fold",
                "path_key": "rnastructure_fold_path",
                "aliases": ("Fold", "fold", "RNAstructure", "rnastructure"),
            },
            "efn2": {
                "label": "efn2",
                "executable_name": "efn2",
                "path_key": "rnastructure_efn2_path",
                "aliases": ("efn2",),
            },
            "bifold": {
                "label": "bifold",
                "executable_name": "bifold",
                "path_key": "rnastructure_bifold_path",
                "aliases": ("bifold",),
            },
        },
    },
}


def get_external_tool_definitions() -> dict[str, dict[str, Any]]:
    return json.loads(json.dumps(_EXTERNAL_TOOL_DEFINITIONS))


def _normalize_tool_mode(raw_mode: str, allowed_modes: tuple[str, ...], default_mode: str) -> str:
    mode = str(raw_mode or "").strip()
    if mode == "explicit_paths":
        mode = "external_path"
    if mode in allowed_modes:
        return mode
    return default_mode


def get_external_tool_configs(db_path: str | Path) -> dict[str, dict[str, Any]]:
    environment = get_environment_config(db_path)
    raw_rows = _read_external_tool_config_rows(db_path)
    definitions = get_external_tool_definitions()
    result: dict[str, dict[str, Any]] = {}

    for tool_id, spec in definitions.items():
        allowed_modes = tuple(spec.get("allowed_modes") or ())
        default_mode = str(spec.get("default_mode") or (allowed_modes[0] if allowed_modes else ""))
        install_mode = default_mode
        conda_env_name = ""

        if "install_mode_key" in spec:
            install_mode = _normalize_tool_mode(
                str(get_app_setting(db_path, str(spec["install_mode_key"]), default_mode) or default_mode),
                allowed_modes,
                default_mode,
            )
            conda_env_key = str(spec.get("conda_env_key") or "").strip()
            if conda_env_key:
                conda_env_name = str(get_app_setting(db_path, conda_env_key, "") or "").strip()
            if tool_id == "viennarna" and not conda_env_name:
                conda_env_name = str(environment.get("conda_env_name") or "").strip()
        else:
            row = raw_rows.get(tool_id, {})
            install_mode = _normalize_tool_mode(
                str(row.get("resolution_mode") or environment.get("resolution_mode") or default_mode),
                allowed_modes,
                default_mode,
            )

        executable_dir = ""
        executable_dir_key = str(spec.get("executable_dir_key") or "").strip()
        if executable_dir_key:
            executable_dir = str(get_app_setting(db_path, executable_dir_key, "") or "").strip()

        tool_entry: dict[str, Any] = {
            "tool_id": tool_id,
            "display_name": str(spec.get("display_name") or tool_id),
            "allowed_modes": list(allowed_modes),
            "install_mode": install_mode,
            "default_mode": default_mode,
            "conda_env_name": conda_env_name,
            "executable_dir": executable_dir,
            "executables": {},
        }

        for executable_id, executable_spec in dict(spec.get("executables") or {}).items():
            row = raw_rows.get(executable_id, {})
            explicit_path = str(row.get("executable_path") or "").strip()
            path_key = str(executable_spec.get("path_key") or "").strip()
            if path_key:
                explicit_path = str(get_app_setting(db_path, path_key, explicit_path) or explicit_path).strip()
            tool_entry["executables"][executable_id] = {
                "tool_name": executable_id,
                "logical_tool_id": tool_id,
                "label": str(executable_spec.get("label") or executable_id),
                "executable_name": str(executable_spec.get("executable_name") or executable_id),
                "path_key": path_key,
                "executable_path": explicit_path,
                "detected_version": str(row.get("detected_version") or ""),
                "last_test_status": str(row.get("last_test_status") or ""),
                "last_test_message": str(row.get("last_test_message") or ""),
                "updated_at": str(row.get("updated_at") or ""),
            }

        result[tool_id] = tool_entry

    return result


def set_external_tool_config(
    db_path: str | Path,
    *,
    tool_name: str,
    executable_path: str,
    resolution_mode: str,
    is_enabled: int = 1,
    detected_version: str = "",
    last_test_status: str = "",
    last_test_message: str = "",
) -> None:
    if resolution_mode not in {"conda_env", "external_path"}:
        raise ValueError(f"Unsupported resolution_mode: {resolution_mode}")

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO external_tool_config(
                tool_name,
                executable_path,
                resolution_mode,
                is_enabled,
                detected_version,
                last_test_status,
                last_test_message,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tool_name) DO UPDATE SET
                executable_path = excluded.executable_path,
                resolution_mode = excluded.resolution_mode,
                is_enabled = excluded.is_enabled,
                detected_version = excluded.detected_version,
                last_test_status = excluded.last_test_status,
                last_test_message = excluded.last_test_message,
                updated_at = excluded.updated_at
            """,
            (
                tool_name,
                executable_path,
                resolution_mode,
                int(is_enabled),
                detected_version,
                last_test_status,
                last_test_message,
                _utc_now_iso(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def set_rna_tool_config(
    db_path: str | Path,
    *,
    tool_id: str,
    install_mode: str,
    conda_env_name: str = "",
    executable_paths: dict[str, str] | None = None,
    detected_versions: dict[str, str] | None = None,
    last_test_statuses: dict[str, str] | None = None,
    last_test_messages: dict[str, str] | None = None,
) -> None:
    definitions = get_external_tool_definitions()
    spec = definitions.get(tool_id)
    if spec is None or "install_mode_key" not in spec:
        raise ValueError(f"Unsupported RNA tool id: {tool_id}")

    allowed_modes = tuple(spec.get("allowed_modes") or ())
    normalized_mode = _normalize_tool_mode(
        install_mode,
        allowed_modes,
        str(spec.get("default_mode") or allowed_modes[0]),
    )
    if normalized_mode not in allowed_modes:
        raise ValueError(f"Unsupported install_mode for {tool_id}: {install_mode}")

    set_app_setting(db_path, str(spec["install_mode_key"]), normalized_mode)
    conda_env_key = str(spec.get("conda_env_key") or "").strip()
    if conda_env_key:
        set_app_setting(db_path, conda_env_key, str(conda_env_name or "").strip())
    executable_dir_key = str(spec.get("executable_dir_key") or "").strip()
    if executable_dir_key:
        set_app_setting(db_path, executable_dir_key, str((executable_paths or {}).get("__executable_dir__") or "").strip())

    executable_paths = dict(executable_paths or {})
    detected_versions = dict(detected_versions or {})
    last_test_statuses = dict(last_test_statuses or {})
    last_test_messages = dict(last_test_messages or {})
    for executable_id, executable_spec in dict(spec.get("executables") or {}).items():
        path_key = str(executable_spec.get("path_key") or "").strip()
        explicit_path = str(executable_paths.get(executable_id) or "").strip()
        if path_key:
            set_app_setting(db_path, path_key, explicit_path)
        set_external_tool_config(
            db_path,
            tool_name=executable_id,
            executable_path=explicit_path,
            resolution_mode=normalized_mode,
            is_enabled=1,
            detected_version=str(detected_versions.get(executable_id) or ""),
            last_test_status=str(last_test_statuses.get(executable_id) or ""),
            last_test_message=str(last_test_messages.get(executable_id) or ""),
        )
# [P0060b-r5b-4a-rev] end
# [P0056b] begin
_EXTERNAL_TOOL_NAME_ALIASES: dict[str, tuple[str, str]] = {}
for _logical_tool_id, _logical_spec in _EXTERNAL_TOOL_DEFINITIONS.items():
    for _executable_id, _executable_spec in dict(_logical_spec.get("executables") or {}).items():
        for _alias in tuple(_executable_spec.get("aliases") or ()) + (_executable_id, _logical_tool_id):
            _raw_alias = str(_alias or "").strip()
            if not _raw_alias:
                continue
            _EXTERNAL_TOOL_NAME_ALIASES[_raw_alias] = (_logical_tool_id, _executable_id)
            _EXTERNAL_TOOL_NAME_ALIASES[_raw_alias.lower()] = (_logical_tool_id, _executable_id)
            _EXTERNAL_TOOL_NAME_ALIASES[_raw_alias.replace("_", "-")] = (_logical_tool_id, _executable_id)
            _EXTERNAL_TOOL_NAME_ALIASES[_raw_alias.replace("-", "_")] = (_logical_tool_id, _executable_id)


def _normalized_external_tool_aliases(tool_name: str) -> tuple[str, ...]:
    raw = str(tool_name or "").strip()
    if not raw:
        return tuple()
    candidates = [raw, raw.lower(), raw.replace("_", "-"), raw.replace("-", "_")]
    unique: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        unique.append(candidate)
    return tuple(unique)


def _parse_last_detected_tools_json(payload: str) -> dict[str, dict[str, Any]]:
    raw = str(payload or "").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("last_detected_tools_json must decode to an object mapping tool name to probe result.")
    result: dict[str, dict[str, Any]] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            result[str(key)] = value
    return result


def _resolve_tool_path_from_conda_environment(environment: dict[str, Any], executable_name: str) -> str:
    # [P0056c] begin
    conda_executable = str(environment.get("conda_executable_path") or "").strip()
    env_python_path = str(environment.get("env_python_path") or "").strip()
    conda_env_name = str(environment.get("conda_env_name") or "").strip()

    if not conda_executable:
        detected_conda = shutil.which("conda")
        if detected_conda:
            conda_executable = detected_conda

    if env_python_path:
        python_path = Path(env_python_path).expanduser().resolve()
        bin_dir = python_path.parent
        direct_candidate = shutil.which(executable_name, path=str(bin_dir))
        if direct_candidate:
            return str(Path(direct_candidate).expanduser().resolve())

    if not conda_executable:
        raise ValueError("Conda executable path is empty and could not be auto-resolved from PATH.")
    if not conda_env_name:
        raise ValueError("Conda environment name is empty.")

    code = (
        "import shutil, sys; "
        f"p = shutil.which({executable_name!r}); "
        "print(p or ''); "
        "sys.exit(0 if p else 2)"
    )
    command = [
        str(Path(conda_executable).expanduser().resolve()),
        "run",
        "-n",
        conda_env_name,
        "python",
        "-s",
        "-c",
        code,
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    combined = "\n".join(
        part for part in ((completed.stdout or "").strip(), (completed.stderr or "").strip()) if part
    ).strip()
    if completed.returncode != 0:
        raise FileNotFoundError(
            f"Could not resolve {executable_name} inside conda env. rc={completed.returncode}. {combined[:300]}"
        )
    resolved = (completed.stdout or "").strip().splitlines()
    path_text = resolved[0].strip() if resolved else ""
    if not path_text:
        raise FileNotFoundError(f"Could not resolve {executable_name} inside conda env.")
    return path_text
    # [P0056c] end


def _resolve_external_tool_request(tool_name: str) -> tuple[str, str]:
    aliases = _normalized_external_tool_aliases(tool_name)
    if not aliases:
        raise ValueError("Tool name is empty.")
    for alias in aliases:
        request = _EXTERNAL_TOOL_NAME_ALIASES.get(alias)
        if request is not None:
            return request
    raise KeyError(f"Unknown external tool alias: {tool_name}")


def resolve_external_tool_executable(db_path: str | Path, tool_name: str) -> str:
    environment = get_environment_config(db_path)
    tool_configs = get_external_tool_configs(db_path)
    profile = get_external_tool_profile(db_path)
    logical_tool_id, executable_id = _resolve_external_tool_request(tool_name)
    logical_tool = tool_configs.get(logical_tool_id)
    if logical_tool is None:
        raise KeyError(f"Tool config missing for logical tool: {logical_tool_id}")

    executable_info = dict(logical_tool.get("executables") or {}).get(executable_id)
    if executable_info is None:
        raise KeyError(f"Executable config missing for: {executable_id}")

    explicit_path = str(executable_info.get("executable_path") or "").strip()
    install_mode = str(logical_tool.get("install_mode") or logical_tool.get("default_mode") or "").strip()
    allowed_modes = set(str(mode) for mode in logical_tool.get("allowed_modes") or [])
    executable_name = str(executable_info.get("executable_name") or executable_id)

    if profile is not None:
        fingerprint = str(profile.get("configuration_fingerprint") or "")
        verified_fingerprint = str(profile.get("verified_fingerprint") or "")
        profile_configuration = dict(profile.get("configuration") or {})
        current_environment = {
            key: environment.get(key, "")
            for key in (
                "resolution_mode",
                "conda_executable_path",
                "conda_env_name",
                "env_python_path",
            )
        }
        raw_rows = _read_external_tool_config_rows(db_path)
        current_tool_forms: dict[str, dict[str, Any]] = {}
        for saved_tool_id in dict(profile_configuration.get("tools") or {}):
            current_config = tool_configs.get(saved_tool_id)
            if current_config is None and saved_tool_id in {"RNAfold", "RNAduplex"}:
                current_config = tool_configs.get("viennarna")
            current_config = dict(current_config or {})
            executable_info = dict(
                dict(current_config.get("executables") or {}).get(saved_tool_id) or {}
            )
            raw_row = dict(raw_rows.get(saved_tool_id) or {})
            current_tool_forms[saved_tool_id] = {
                "executable_path": str(executable_info.get("executable_path") or ""),
                "resolution_mode": str(current_config.get("install_mode") or ""),
                "is_enabled": int(raw_row.get("is_enabled", 1) or 0),
            }

        current_rna_forms: dict[str, dict[str, Any]] = {}
        for saved_logical_id in dict(profile_configuration.get("rna_tools") or {}):
            current_config = dict(tool_configs.get(saved_logical_id) or {})
            executable_paths = {
                str(executable_id): str(executable_info.get("executable_path") or "")
                for executable_id, executable_info in dict(
                    current_config.get("executables") or {}
                ).items()
            }
            if "__executable_dir__" in dict(
                (profile_configuration.get("rna_tools") or {})
                .get(saved_logical_id, {})
                .get("executable_paths", {})
            ):
                executable_paths["__executable_dir__"] = str(
                    current_config.get("executable_dir") or ""
                )
            current_rna_forms[saved_logical_id] = {
                "install_mode": str(current_config.get("install_mode") or ""),
                "conda_env_name": str(current_config.get("conda_env_name") or ""),
                "executable_paths": executable_paths,
            }
        current_fingerprint = configuration_fingerprint(
            current_environment,
            current_tool_forms,
            current_rna_forms,
        )
        if (
            fingerprint
            and fingerprint == verified_fingerprint
            and fingerprint == current_fingerprint
        ):
            if logical_tool_id == "rnastructure":
                saved_result = dict(
                    (profile.get("resolved_rna_tools") or {})
                    .get(logical_tool_id, {})
                    .get(executable_id, {})
                )
            else:
                saved_result = dict((profile.get("resolved_tools") or {}).get(executable_id, {}))
            saved_path = str(saved_result.get("resolved_path") or "").strip()
            if saved_path:
                saved_candidate = Path(saved_path).expanduser().resolve()
                if saved_candidate.is_file() and os.access(saved_candidate, os.X_OK):
                    return str(saved_candidate)

    if install_mode == "external_path" and explicit_path:
        return str(Path(explicit_path).expanduser().resolve())

    if install_mode == "conda_env" and "conda_env" in allowed_modes:
        conda_environment = dict(environment)
        conda_env_name = str(logical_tool.get("conda_env_name") or "").strip()
        if conda_env_name:
            conda_environment["conda_env_name"] = conda_env_name
        try:
            return _resolve_tool_path_from_conda_environment(conda_environment, executable_name)
        except Exception:
            pass

    fallback = shutil.which(executable_name)
    if fallback:
        return str(Path(fallback).expanduser().resolve())

    aliases = tuple(executable_info.get("aliases") or ())
    for alias in aliases:
        fallback = shutil.which(str(alias))
        if fallback:
            return str(Path(fallback).expanduser().resolve())

    raise FileNotFoundError(f"Could not resolve external tool executable for: {tool_name}")
# [P0056b] end


# [P0017] begin
def _list_registered_assets(
    db_path: str | Path,
    *,
    table_name: str,
    id_column: str,
    include_disabled: bool = False,
) -> list[dict[str, str]]:
    connection = connect_asset_db(db_path)
    try:
        if include_disabled:
            rows = connection.execute(
                f"""
                SELECT
                    {id_column} AS asset_id,
                    display_name,
                    status,
                    is_enabled
                FROM {table_name}
                ORDER BY display_name COLLATE NOCASE, {id_column}
                """
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT
                    {id_column} AS asset_id,
                    display_name,
                    status,
                    is_enabled
                FROM {table_name}
                WHERE is_enabled = 1
                ORDER BY display_name COLLATE NOCASE, {id_column}
                """
            ).fetchall()

        return [
            {
                "asset_id": str(row["asset_id"]),
                "display_name": str(row["display_name"]),
                "status": str(row["status"]),
                "is_enabled": str(row["is_enabled"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def list_genome_assets(db_path: str | Path, include_disabled: bool = False) -> list[dict[str, str]]:
    ensure_genome_asset_schema(db_path)
    return _list_registered_assets(
        db_path,
        table_name="genome_asset",
        id_column="genome_id",
        include_disabled=include_disabled,
    )


def set_genome_asset_enabled(db_path: str | Path, genome_id: str, is_enabled: bool) -> None:
    ensure_genome_asset_schema(db_path)
    normalized_genome_id = str(genome_id).strip()
    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        cursor = connection.execute(
            """
            UPDATE genome_asset
            SET is_enabled = ?, updated_at = ?
            WHERE genome_id = ?
            """,
            (1 if is_enabled else 0, _utc_now_iso(), normalized_genome_id),
        )
        if cursor.rowcount <= 0:
            raise ValueError(f"Genome asset not found: {normalized_genome_id}")
        connection.commit()
    finally:
        connection.close()


def delete_genome_asset(db_path: str | Path, genome_id: str) -> None:
    ensure_genome_asset_schema(db_path)
    ensure_bowtie2_index_asset_schema(db_path)
    ensure_blast_db_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        bt2_count = int(connection.execute(
            "SELECT COUNT(*) FROM bowtie2_index_asset WHERE genome_id = ?",
            (normalized_genome_id,),
        ).fetchone()[0])
        blast_count = int(connection.execute(
            "SELECT COUNT(*) FROM blast_db_asset WHERE genome_id = ?",
            (normalized_genome_id,),
        ).fetchone()[0])
        if bt2_count or blast_count:
            raise ValueError(
                "Cannot delete genome asset while linked Bowtie2 index or BLAST DB assets remain. "
                f"genome_id={normalized_genome_id} bowtie2={bt2_count} blast={blast_count}"
            )

        cursor = connection.execute(
            "DELETE FROM genome_asset WHERE genome_id = ?",
            (normalized_genome_id,),
        )
        if cursor.rowcount <= 0:
            raise ValueError(f"Genome asset not found: {normalized_genome_id}")
        connection.commit()
    finally:
        connection.close()


def list_adapter_library_assets(db_path: str | Path, include_disabled: bool = False) -> list[dict[str, str]]:
    return _list_registered_assets(
        db_path,
        table_name="adapter_library_asset",
        id_column="adapter_library_id",
        include_disabled=include_disabled,
    )


def list_score_profile_assets(db_path: str | Path, include_disabled: bool = False) -> list[dict[str, str]]:
    return _list_registered_assets(
        db_path,
        table_name="score_profile_asset",
        id_column="score_profile_id",
        include_disabled=include_disabled,
    )


def list_primer3_profile_assets(db_path: str | Path, include_disabled: bool = False) -> list[dict[str, str]]:
    return _list_registered_assets(
        db_path,
        table_name="primer3_profile_asset",
        id_column="primer3_profile_id",
        include_disabled=include_disabled,
    )


def get_run_selector_state(db_path: str | Path) -> dict[str, str]:
    return {
        "selected_genome_id": str(get_app_setting(db_path, "selected_genome_id", "") or ""),
        "selected_adapter_library_id": str(get_app_setting(db_path, "selected_adapter_library_id", "") or ""),
        "selected_score_profile_id": str(get_app_setting(db_path, "selected_score_profile_id", "") or ""),
        "selected_primer3_profile_id": str(get_app_setting(db_path, "selected_primer3_profile_id", "") or ""),
        "selected_annotation_mode": str(get_app_setting(db_path, "selected_annotation_mode", "none") or "none"),
        "selected_sweep_preset": str(get_app_setting(db_path, "selected_sweep_preset", "") or ""),
        # [P0060b-r4] begin
        "full_probe_qc_engine": str(get_app_setting(db_path, "full_probe_qc_engine", "viennarna") or "viennarna"),
        # [P0060b-r4] end
    }
# [P0017] end


# [P0018] begin
def set_run_selector_state(
    db_path: str | Path,
    *,
    selected_genome_id: str,
    selected_adapter_library_id: str,
    selected_score_profile_id: str,
    selected_primer3_profile_id: str,
    selected_annotation_mode: str,
    selected_sweep_preset: str,
    full_probe_qc_engine: str = "viennarna",
) -> None:
    values = {
        "selected_genome_id": str(selected_genome_id or ""),
        "selected_adapter_library_id": str(selected_adapter_library_id or ""),
        "selected_score_profile_id": str(selected_score_profile_id or ""),
        "selected_primer3_profile_id": str(selected_primer3_profile_id or ""),
        "selected_annotation_mode": str(selected_annotation_mode or "none"),
        "selected_sweep_preset": str(selected_sweep_preset or ""),
        # [P0060b-r4] begin
        "full_probe_qc_engine": str(full_probe_qc_engine or "viennarna"),
        # [P0060b-r4] end
    }

    for key, value in values.items():
        set_app_setting(db_path, key, value)
# [P0018] end


# [P0019] begin
ASSET_TABLE_MAP = {
    "genome": ("genome_asset", "genome_id"),
    "adapter_library": ("adapter_library_asset", "adapter_library_id"),
    "score_profile": ("score_profile_asset", "score_profile_id"),
    "primer3_profile": ("primer3_profile_asset", "primer3_profile_id"),
}


def register_placeholder_asset(
    db_path: str | Path,
    *,
    asset_type: str,
    asset_id: str,
    display_name: str,
    status: str = "registered",
    is_enabled: int = 1,
) -> None:
    asset_key = str(asset_type).strip()
    if asset_key not in ASSET_TABLE_MAP:
        raise ValueError(f"Unsupported asset_type: {asset_type}")

    normalized_id = str(asset_id).strip()
    normalized_name = str(display_name).strip()
    if not normalized_id:
        raise ValueError("asset_id must not be empty.")
    if not normalized_name:
        raise ValueError("display_name must not be empty.")

    table_name, id_column = ASSET_TABLE_MAP[asset_key]
    now = _utc_now_iso()

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            f"""
            INSERT INTO {table_name}(
                {id_column},
                display_name,
                status,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT({id_column}) DO UPDATE SET
                display_name = excluded.display_name,
                status = excluded.status,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                normalized_id,
                normalized_name,
                str(status).strip() or "registered",
                int(is_enabled),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()
# [P0019] end


# [P0020] begin
def set_placeholder_asset_enabled(
    db_path: str | Path,
    *,
    asset_type: str,
    asset_id: str,
    is_enabled: int,
) -> None:
    asset_key = str(asset_type).strip()
    if asset_key not in ASSET_TABLE_MAP:
        raise ValueError(f"Unsupported asset_type: {asset_type}")

    normalized_id = str(asset_id).strip()
    if not normalized_id:
        raise ValueError("asset_id must not be empty.")

    table_name, id_column = ASSET_TABLE_MAP[asset_key]
    now = _utc_now_iso()

    connection = connect_asset_db(db_path)
    try:
        cursor = connection.execute(
            f"""
            UPDATE {table_name}
            SET is_enabled = ?, updated_at = ?
            WHERE {id_column} = ?
            """,
            (int(is_enabled), now, normalized_id),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"Asset not found: type={asset_type}, asset_id={asset_id}")
        connection.commit()
    finally:
        connection.close()


def delete_placeholder_asset(
    db_path: str | Path,
    *,
    asset_type: str,
    asset_id: str,
) -> None:
    asset_key = str(asset_type).strip()
    if asset_key not in ASSET_TABLE_MAP:
        raise ValueError(f"Unsupported asset_type: {asset_type}")

    normalized_id = str(asset_id).strip()
    if not normalized_id:
        raise ValueError("asset_id must not be empty.")

    table_name, id_column = ASSET_TABLE_MAP[asset_key]

    connection = connect_asset_db(db_path)
    try:
        cursor = connection.execute(
            f"""
            DELETE FROM {table_name}
            WHERE {id_column} = ?
            """,
            (normalized_id,),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"Asset not found: type={asset_type}, asset_id={asset_id}")
        connection.commit()
    finally:
        connection.close()
# [P0020] end


# [P0021] begin
SELECTOR_KEY_MAP = {
    "selected_genome_id": "genome",
    "selected_adapter_library_id": "adapter_library",
    "selected_score_profile_id": "score_profile",
    "selected_primer3_profile_id": "primer3_profile",
}

VALID_ANNOTATION_MODES = {
    "none",
}

VALID_SWEEP_PRESETS = {
    "",
    "<sweep presets not implemented yet>",
}


def _enabled_asset_ids(db_path: str | Path, asset_type: str) -> set[str]:
    asset_key = str(asset_type).strip()
    if asset_key not in ASSET_TABLE_MAP:
        raise ValueError(f"Unsupported asset_type: {asset_type}")

    table_name, id_column = ASSET_TABLE_MAP[asset_key]
    connection = connect_asset_db(db_path)
    try:
        rows = connection.execute(
            f"""
            SELECT {id_column} AS asset_id
            FROM {table_name}
            WHERE is_enabled = 1
            """
        ).fetchall()
        return {str(row["asset_id"]).strip() for row in rows}
    finally:
        connection.close()


def _enabled_design_parameter_preset_ids(db_path: str | Path) -> set[str]:
    return {
        str(row.get("preset_id") or "").strip()
        for row in list_design_parameter_presets(db_path, is_enabled=True)
        if str(row.get("preset_id") or "").strip()
    }


def reconcile_run_selector_state(db_path: str | Path) -> tuple[dict[str, str], list[str]]:
    current = get_run_selector_state(db_path)
    corrected = dict(current)
    corrected_keys: list[str] = []

    for selector_key, asset_type in SELECTOR_KEY_MAP.items():
        selected_id = str(current.get(selector_key, "") or "").strip()
        if not selected_id:
            continue
        enabled_ids = _enabled_asset_ids(db_path, asset_type)
        if selected_id not in enabled_ids:
            corrected[selector_key] = ""
            corrected_keys.append(selector_key)

    annotation_mode = str(current.get("selected_annotation_mode", "none") or "none").strip()
    if annotation_mode not in VALID_ANNOTATION_MODES:
        corrected["selected_annotation_mode"] = "none"
        corrected_keys.append("selected_annotation_mode")

    sweep_preset = str(current.get("selected_sweep_preset", "") or "").strip()
    valid_sweep_presets = set(VALID_SWEEP_PRESETS)
    valid_sweep_presets.update(_enabled_design_parameter_preset_ids(db_path))
    if sweep_preset not in valid_sweep_presets:
        corrected["selected_sweep_preset"] = ""
        corrected_keys.append("selected_sweep_preset")

    if corrected_keys:
        full_probe_qc_engine = str(current.get("full_probe_qc_engine", "none") or "none").strip() or "none"
        set_run_selector_state(
            db_path,
            selected_genome_id=corrected["selected_genome_id"],
            selected_adapter_library_id=corrected["selected_adapter_library_id"],
            selected_score_profile_id=corrected["selected_score_profile_id"],
            selected_primer3_profile_id=corrected["selected_primer3_profile_id"],
            selected_annotation_mode=corrected["selected_annotation_mode"],
            selected_sweep_preset=corrected["selected_sweep_preset"],
            full_probe_qc_engine=full_probe_qc_engine,
        )

    return corrected, corrected_keys
# [P0021] end

# [P0029] begin
def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (str(table_name),),
    ).fetchone()
    return row is not None


def _table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    rows = connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(row['name']) for row in rows}


def ensure_genome_asset_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    connection = connect_asset_db(db_path)
    try:
        if not _table_exists(connection, "genome_asset"):
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS genome_asset (
                    genome_asset_pk INTEGER PRIMARY KEY,
                    genome_id TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    genome_fasta_path TEXT,
                    genome_fasta_sha256 TEXT,
                    sequence_count INTEGER NOT NULL DEFAULT 0,
                    total_bases INTEGER NOT NULL DEFAULT 0,
                    validation_status TEXT,
                    validation_message TEXT,
                    status TEXT NOT NULL,
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_genome_asset_genome_id ON genome_asset(genome_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_genome_asset_display_name ON genome_asset(display_name)"
            )
            connection.commit()

        columns = _table_columns(connection, "genome_asset")
        if "genome_fasta_path" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN genome_fasta_path TEXT")
        if "genome_fasta_sha256" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN genome_fasta_sha256 TEXT")
        if "sequence_count" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN sequence_count INTEGER NOT NULL DEFAULT 0")
        if "total_bases" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN total_bases INTEGER NOT NULL DEFAULT 0")
        if "validation_status" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN validation_status TEXT")
        if "validation_message" not in columns:
            connection.execute("ALTER TABLE genome_asset ADD COLUMN validation_message TEXT")
        connection.commit()
    finally:
        connection.close()


_VALID_FASTA_BASES = set("ACGTURYKMSWBDHVN.-")


def _validate_fasta_path(fasta_path: str | Path) -> Path:
    path = Path(fasta_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Genome FASTA not found: {path}")
    if not path.is_file():
        raise ValueError(f"Genome FASTA path is not a file: {path}")
    if path.stat().st_size <= 0:
        raise ValueError(f"Genome FASTA file is empty: {path}")

    with path.open("r", encoding="utf-8", errors="strict") as handle:
        first_nonempty = ""
        for _ in range(64):
            line = handle.readline()
            if line == "":
                break
            stripped = line.strip()
            if stripped:
                first_nonempty = stripped
                break

    if not first_nonempty:
        raise ValueError(f"Genome FASTA file does not contain readable text: {path}")
    if not first_nonempty.startswith(">"):
        raise ValueError(
            "Genome FASTA must start with a FASTA header line beginning with '>'. "
            f"First non-empty line was: {first_nonempty[:80]}"
        )
    return path


def _compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_sequence_line_characters(line: str, *, line_number: int) -> None:
    stripped = "".join(line.split()).upper()
    invalid_chars = sorted({char for char in stripped if char not in _VALID_FASTA_BASES})
    if invalid_chars:
        raise ValueError(
            "Genome FASTA contains invalid sequence characters. "
            f"line={line_number} invalid={''.join(invalid_chars[:16])}"
        )


def analyze_genome_fasta(fasta_path: str | Path) -> dict[str, str | int]:
    resolved_path = _validate_fasta_path(fasta_path)

    sequence_count = 0
    total_bases = 0
    saw_sequence_line = False

    with resolved_path.open("r", encoding="utf-8", errors="strict") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            line = raw_line.strip()
            if not line:
                continue

            if line.startswith(">"):
                header = line[1:].strip()
                if not header:
                    raise ValueError(f"Genome FASTA header is empty at line {line_number}")
                sequence_count += 1
                continue

            if sequence_count == 0:
                raise ValueError(
                    "Genome FASTA contains sequence text before the first header. "
                    f"line={line_number}"
                )

            _validate_sequence_line_characters(line, line_number=line_number)
            total_bases += len("".join(line.split()))
            saw_sequence_line = True

    if sequence_count == 0:
        raise ValueError("Genome FASTA does not contain any FASTA records.")
    if not saw_sequence_line:
        raise ValueError("Genome FASTA contains headers but no sequence lines.")
    if total_bases <= 0:
        raise ValueError("Genome FASTA total_bases evaluated to zero.")

    sha256_value = _compute_file_sha256(resolved_path)
    validation_message = (
        f"Validated FASTA. sequences={sequence_count} total_bases={total_bases} "
        f"sha256={sha256_value[:16]}..."
    )

    return {
        "genome_fasta_path": str(resolved_path),
        "genome_fasta_sha256": sha256_value,
        "sequence_count": int(sequence_count),
        "total_bases": int(total_bases),
        "validation_status": "validated",
        "validation_message": validation_message,
    }


def register_genome_asset(
    db_path: str | Path,
    *,
    genome_id: str,
    display_name: str,
    fasta_path: str | Path,
    status: str = "registered",
    is_enabled: int = 1,
) -> None:
    ensure_genome_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    normalized_display_name = str(display_name).strip()
    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")
    if not normalized_display_name:
        raise ValueError("display_name must not be empty.")

    analysis = analyze_genome_fasta(fasta_path)
    now = _utc_now_iso()

    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO genome_asset(
                genome_id,
                display_name,
                genome_fasta_path,
                genome_fasta_sha256,
                sequence_count,
                total_bases,
                validation_status,
                validation_message,
                status,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(genome_id) DO UPDATE SET
                display_name = excluded.display_name,
                genome_fasta_path = excluded.genome_fasta_path,
                genome_fasta_sha256 = excluded.genome_fasta_sha256,
                sequence_count = excluded.sequence_count,
                total_bases = excluded.total_bases,
                validation_status = excluded.validation_status,
                validation_message = excluded.validation_message,
                status = excluded.status,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                normalized_genome_id,
                normalized_display_name,
                str(analysis["genome_fasta_path"]),
                str(analysis["genome_fasta_sha256"]),
                int(analysis["sequence_count"]),
                int(analysis["total_bases"]),
                str(analysis["validation_status"]),
                str(analysis["validation_message"]),
                str(status).strip() or "registered",
                int(is_enabled),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def get_genome_asset_details(
    db_path: str | Path,
    genome_id: str,
) -> dict[str, str]:
    ensure_genome_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                genome_id,
                display_name,
                COALESCE(genome_fasta_path, '') AS genome_fasta_path,
                COALESCE(genome_fasta_sha256, '') AS genome_fasta_sha256,
                COALESCE(sequence_count, 0) AS sequence_count,
                COALESCE(total_bases, 0) AS total_bases,
                COALESCE(validation_status, '') AS validation_status,
                COALESCE(validation_message, '') AS validation_message,
                status,
                is_enabled,
                created_at,
                updated_at
            FROM genome_asset
            WHERE genome_id = ?
            """,
            (normalized_genome_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Genome asset not found: {normalized_genome_id}")

        return {
            "genome_id": str(row["genome_id"]),
            "display_name": str(row["display_name"]),
            "genome_fasta_path": str(row["genome_fasta_path"]),
            "genome_fasta_sha256": str(row["genome_fasta_sha256"]),
            "sequence_count": str(row["sequence_count"]),
            "total_bases": str(row["total_bases"]),
            "validation_status": str(row["validation_status"]),
            "validation_message": str(row["validation_message"]),
            "status": str(row["status"]),
            "is_enabled": str(row["is_enabled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
    finally:
        connection.close()
# [P0029] end

# [P0031] begin
def ensure_bowtie2_index_asset_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    connection = connect_asset_db(db_path)
    try:
        if not _table_exists(connection, "bowtie2_index_asset"):
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS bowtie2_index_asset (
                    bowtie2_index_asset_pk INTEGER PRIMARY KEY,
                    bowtie2_index_id TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    genome_id TEXT NOT NULL,
                    genome_fasta_sha256_snapshot TEXT NOT NULL,
                    index_dir TEXT NOT NULL,
                    index_prefix TEXT NOT NULL,
                    build_status TEXT NOT NULL,
                    build_message TEXT,
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_bowtie2_index_asset_id ON bowtie2_index_asset(bowtie2_index_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_bowtie2_index_asset_genome_id ON bowtie2_index_asset(genome_id)"
            )
            connection.commit()
    finally:
        connection.close()


def _safe_path_component(value: str) -> str:
    stripped = str(value).strip()
    if not stripped:
        return "unset"
    return "".join(char if char.isalnum() or char in "._-" else "_" for char in stripped)


def get_bowtie2_index_store_root(asset_store_path: str | Path) -> Path:
    return Path(asset_store_path).expanduser().resolve() / "bowtie2_index_store"


def plan_bowtie2_index_paths(
    asset_store_path: str | Path,
    *,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    bowtie2_index_id: str,
) -> dict[str, str]:
    safe_genome_id = _safe_path_component(genome_id)
    safe_sha = _safe_path_component(str(genome_fasta_sha256_snapshot)[:12] or "no_sha")
    safe_index_id = _safe_path_component(bowtie2_index_id)

    index_dir = (
        get_bowtie2_index_store_root(asset_store_path)
        / safe_genome_id
        / safe_sha
        / safe_index_id
    )
    index_prefix = index_dir / "index"

    return {
        "index_dir": str(index_dir),
        "index_prefix": str(index_prefix),
    }


def _upsert_bowtie2_index_asset(
    db_path: str | Path,
    *,
    bowtie2_index_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    index_dir: str,
    index_prefix: str,
    build_status: str,
    build_message: str,
    is_enabled: int = 1,
) -> None:
    ensure_bowtie2_index_asset_schema(db_path)
    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO bowtie2_index_asset(
                bowtie2_index_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                index_dir,
                index_prefix,
                build_status,
                build_message,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(bowtie2_index_id) DO UPDATE SET
                display_name = excluded.display_name,
                genome_id = excluded.genome_id,
                genome_fasta_sha256_snapshot = excluded.genome_fasta_sha256_snapshot,
                index_dir = excluded.index_dir,
                index_prefix = excluded.index_prefix,
                build_status = excluded.build_status,
                build_message = excluded.build_message,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                bowtie2_index_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                index_dir,
                index_prefix,
                build_status,
                build_message,
                int(is_enabled),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _detect_bowtie2_build_executable(explicit_path: str = "") -> str:
    explicit = str(explicit_path).strip()
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        if not candidate.exists():
            raise FileNotFoundError(f"bowtie2-build executable not found: {candidate}")
        if not candidate.is_file():
            raise ValueError(f"bowtie2-build path is not a file: {candidate}")
        return str(candidate)

    for name in ("bowtie2-build", "bowtie2-build-s"):
        found = shutil.which(name)
        if found:
            return found

    raise FileNotFoundError("bowtie2-build executable could not be detected.")


def _clear_existing_bowtie2_index_outputs(index_dir: Path) -> None:
    for path in index_dir.glob("index*.bt2*"):
        if path.is_file():
            path.unlink()


def _collect_bowtie2_index_outputs(index_prefix: str | Path) -> list[str]:
    prefix_path = Path(index_prefix)
    parent = prefix_path.parent
    stem = prefix_path.name
    files = sorted(
        str(path.resolve())
        for path in parent.glob(f"{stem}*.bt2*")
        if path.is_file()
    )
    return files


def _validate_bowtie2_index_outputs(index_prefix: str | Path) -> list[str]:
    files = _collect_bowtie2_index_outputs(index_prefix)
    if len(files) < 6:
        raise RuntimeError(
            "bowtie2-build did not generate the expected index files. "
            f"found={len(files)} prefix={index_prefix}"
        )
    return files


def list_bowtie2_index_assets(
    db_path: str | Path,
    include_disabled: bool = False,
) -> list[dict[str, str]]:
    ensure_bowtie2_index_asset_schema(db_path)
    connection = connect_asset_db(db_path)
    try:
        if include_disabled:
            rows = connection.execute(
                """
                SELECT
                    bowtie2_index_id,
                    display_name,
                    genome_id,
                    build_status,
                    is_enabled
                FROM bowtie2_index_asset
                ORDER BY display_name COLLATE NOCASE, bowtie2_index_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT
                    bowtie2_index_id,
                    display_name,
                    genome_id,
                    build_status,
                    is_enabled
                FROM bowtie2_index_asset
                WHERE is_enabled = 1
                ORDER BY display_name COLLATE NOCASE, bowtie2_index_id
                """
            ).fetchall()

        return [
            {
                "bowtie2_index_id": str(row["bowtie2_index_id"]),
                "display_name": str(row["display_name"]),
                "genome_id": str(row["genome_id"]),
                "build_status": str(row["build_status"]),
                "is_enabled": str(row["is_enabled"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_bowtie2_index_asset_details(
    db_path: str | Path,
    bowtie2_index_id: str,
) -> dict[str, str]:
    ensure_bowtie2_index_asset_schema(db_path)
    normalized_index_id = str(bowtie2_index_id).strip()
    if not normalized_index_id:
        raise ValueError("bowtie2_index_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                bowtie2_index_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                index_dir,
                index_prefix,
                build_status,
                COALESCE(build_message, '') AS build_message,
                is_enabled,
                created_at,
                updated_at
            FROM bowtie2_index_asset
            WHERE bowtie2_index_id = ?
            """,
            (normalized_index_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Bowtie2 index asset not found: {normalized_index_id}")

        return {
            "bowtie2_index_id": str(row["bowtie2_index_id"]),
            "display_name": str(row["display_name"]),
            "genome_id": str(row["genome_id"]),
            "genome_fasta_sha256_snapshot": str(row["genome_fasta_sha256_snapshot"]),
            "index_dir": str(row["index_dir"]),
            "index_prefix": str(row["index_prefix"]),
            "build_status": str(row["build_status"]),
            "build_message": str(row["build_message"]),
            "is_enabled": str(row["is_enabled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
    finally:
        connection.close()


def build_and_register_bowtie2_index_asset(
    db_path: str | Path,
    *,
    asset_store_path: str | Path,
    genome_id: str,
    bowtie2_index_id: str,
    display_name: str = "",
    bowtie2_build_executable: str = "",
    is_enabled: int = 1,
) -> dict[str, str]:
    ensure_bowtie2_index_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    normalized_index_id = str(bowtie2_index_id).strip()
    normalized_display_name = str(display_name).strip() or normalized_index_id

    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")
    if not normalized_index_id:
        raise ValueError("bowtie2_index_id must not be empty.")

    genome_details = get_genome_asset_details(db_path, normalized_genome_id)
    fasta_path = str(genome_details["genome_fasta_path"]).strip()
    genome_sha256 = str(genome_details["genome_fasta_sha256"]).strip()
    if not fasta_path:
        raise ValueError(f"Genome asset has no FASTA path: {normalized_genome_id}")
    if not genome_sha256:
        raise ValueError(f"Genome asset has no SHA256 snapshot: {normalized_genome_id}")

    path_plan = plan_bowtie2_index_paths(
        asset_store_path,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        bowtie2_index_id=normalized_index_id,
    )
    index_dir = Path(path_plan["index_dir"])
    index_prefix = str(path_plan["index_prefix"])

    index_dir.mkdir(parents=True, exist_ok=True)
    _clear_existing_bowtie2_index_outputs(index_dir)

    executable = _detect_bowtie2_build_executable(bowtie2_build_executable)
    command = [executable, fasta_path, index_prefix]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    combined_output = "\n".join(
        part for part in (result.stdout.strip(), result.stderr.strip()) if part
    ).strip()

    if result.returncode != 0:
        message = (
            f"bowtie2-build failed rc={result.returncode}. "
            f"{combined_output[:400]}"
        ).strip()
        _upsert_bowtie2_index_asset(
            db_path,
            bowtie2_index_id=normalized_index_id,
            display_name=normalized_display_name,
            genome_id=normalized_genome_id,
            genome_fasta_sha256_snapshot=genome_sha256,
            index_dir=str(index_dir),
            index_prefix=index_prefix,
            build_status="failed",
            build_message=message,
            is_enabled=is_enabled,
        )
        raise RuntimeError(message)

    outputs = _validate_bowtie2_index_outputs(index_prefix)
    message = (
        f"bowtie2-build completed. files={len(outputs)} "
        f"prefix={index_prefix}"
    )

    _upsert_bowtie2_index_asset(
        db_path,
        bowtie2_index_id=normalized_index_id,
        display_name=normalized_display_name,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        index_dir=str(index_dir),
        index_prefix=index_prefix,
        build_status="ready",
        build_message=message,
        is_enabled=is_enabled,
    )

    return get_bowtie2_index_asset_details(db_path, normalized_index_id)
# [P0031] end

# [P0031b] begin
def prepare_bowtie2_index_asset_build(
    db_path: str | Path,
    *,
    asset_store_path: str | Path,
    genome_id: str,
    bowtie2_index_id: str,
    display_name: str = "",
    bowtie2_build_executable: str = "",
    is_enabled: int = 1,
) -> dict[str, str]:
    ensure_bowtie2_index_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    normalized_index_id = str(bowtie2_index_id).strip()
    normalized_display_name = str(display_name).strip() or normalized_index_id

    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")
    if not normalized_index_id:
        raise ValueError("bowtie2_index_id must not be empty.")

    genome_details = get_genome_asset_details(db_path, normalized_genome_id)
    fasta_path = str(genome_details["genome_fasta_path"]).strip()
    genome_sha256 = str(genome_details["genome_fasta_sha256"]).strip()
    if not fasta_path:
        raise ValueError(f"Genome asset has no FASTA path: {normalized_genome_id}")
    if not genome_sha256:
        raise ValueError(f"Genome asset has no SHA256 snapshot: {normalized_genome_id}")

    path_plan = plan_bowtie2_index_paths(
        asset_store_path,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        bowtie2_index_id=normalized_index_id,
    )
    index_dir = Path(path_plan["index_dir"])
    index_prefix = str(path_plan["index_prefix"])

    index_dir.mkdir(parents=True, exist_ok=True)
    _clear_existing_bowtie2_index_outputs(index_dir)

    executable = _detect_bowtie2_build_executable(bowtie2_build_executable)
    build_message = (
        "Bowtie2 index build started. "
        f"executable={executable} fasta={fasta_path} prefix={index_prefix}"
    )
    _upsert_bowtie2_index_asset(
        db_path,
        bowtie2_index_id=normalized_index_id,
        display_name=normalized_display_name,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        index_dir=str(index_dir),
        index_prefix=index_prefix,
        build_status="building",
        build_message=build_message,
        is_enabled=is_enabled,
    )

    return {
        "bowtie2_index_id": normalized_index_id,
        "display_name": normalized_display_name,
        "genome_id": normalized_genome_id,
        "genome_fasta_sha256_snapshot": genome_sha256,
        "index_dir": str(index_dir),
        "index_prefix": index_prefix,
        "fasta_path": fasta_path,
        "executable": executable,
    }


def finalize_bowtie2_index_asset_build(
    db_path: str | Path,
    *,
    bowtie2_index_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    index_dir: str,
    index_prefix: str,
    is_enabled: int = 1,
) -> dict[str, str]:
    outputs = _validate_bowtie2_index_outputs(index_prefix)
    message = (
        f"bowtie2-build completed. files={len(outputs)} "
        f"prefix={index_prefix}"
    )
    _upsert_bowtie2_index_asset(
        db_path,
        bowtie2_index_id=str(bowtie2_index_id).strip(),
        display_name=str(display_name).strip() or str(bowtie2_index_id).strip(),
        genome_id=str(genome_id).strip(),
        genome_fasta_sha256_snapshot=str(genome_fasta_sha256_snapshot).strip(),
        index_dir=str(index_dir),
        index_prefix=str(index_prefix),
        build_status="ready",
        build_message=message,
        is_enabled=is_enabled,
    )
    return get_bowtie2_index_asset_details(db_path, str(bowtie2_index_id).strip())


def mark_bowtie2_index_asset_build_failed(
    db_path: str | Path,
    *,
    bowtie2_index_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    index_dir: str,
    index_prefix: str,
    build_message: str,
    is_enabled: int = 1,
) -> None:
    _upsert_bowtie2_index_asset(
        db_path,
        bowtie2_index_id=str(bowtie2_index_id).strip(),
        display_name=str(display_name).strip() or str(bowtie2_index_id).strip(),
        genome_id=str(genome_id).strip(),
        genome_fasta_sha256_snapshot=str(genome_fasta_sha256_snapshot).strip(),
        index_dir=str(index_dir),
        index_prefix=str(index_prefix),
        build_status="failed",
        build_message=str(build_message).strip(),
        is_enabled=is_enabled,
    )
# [P0031b] end

# [P0032] begin
def ensure_blast_db_asset_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    connection = connect_asset_db(db_path)
    try:
        if not _table_exists(connection, "blast_db_asset"):
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS blast_db_asset (
                    blast_db_asset_pk INTEGER PRIMARY KEY,
                    blast_db_id TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    genome_id TEXT NOT NULL,
                    genome_fasta_sha256_snapshot TEXT NOT NULL,
                    db_dir TEXT NOT NULL,
                    db_prefix TEXT NOT NULL,
                    dbtype TEXT NOT NULL,
                    build_status TEXT NOT NULL,
                    build_message TEXT,
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_blast_db_asset_id ON blast_db_asset(blast_db_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_blast_db_asset_genome_id ON blast_db_asset(genome_id)"
            )
            connection.commit()
    finally:
        connection.close()


def get_blast_db_store_root(asset_store_path: str | Path) -> Path:
    return Path(asset_store_path).expanduser().resolve() / "blast_db_store"


def plan_blast_db_paths(
    asset_store_path: str | Path,
    *,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    blast_db_id: str,
) -> dict[str, str]:
    safe_genome_id = _safe_path_component(genome_id)
    safe_sha = _safe_path_component(str(genome_fasta_sha256_snapshot)[:12] or "no_sha")
    safe_db_id = _safe_path_component(blast_db_id)

    db_dir = (
        get_blast_db_store_root(asset_store_path)
        / safe_genome_id
        / safe_sha
        / safe_db_id
    )
    db_prefix = db_dir / "db"

    return {
        "db_dir": str(db_dir),
        "db_prefix": str(db_prefix),
    }


def _upsert_blast_db_asset(
    db_path: str | Path,
    *,
    blast_db_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    db_dir: str,
    db_prefix: str,
    dbtype: str,
    build_status: str,
    build_message: str,
    is_enabled: int = 1,
) -> None:
    ensure_blast_db_asset_schema(db_path)
    now = _utc_now_iso()
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO blast_db_asset(
                blast_db_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                db_dir,
                db_prefix,
                dbtype,
                build_status,
                build_message,
                is_enabled,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(blast_db_id) DO UPDATE SET
                display_name = excluded.display_name,
                genome_id = excluded.genome_id,
                genome_fasta_sha256_snapshot = excluded.genome_fasta_sha256_snapshot,
                db_dir = excluded.db_dir,
                db_prefix = excluded.db_prefix,
                dbtype = excluded.dbtype,
                build_status = excluded.build_status,
                build_message = excluded.build_message,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                blast_db_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                db_dir,
                db_prefix,
                dbtype,
                build_status,
                build_message,
                int(is_enabled),
                now,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _detect_makeblastdb_executable(explicit_path: str = "") -> str:
    explicit = str(explicit_path).strip()
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        if not candidate.exists():
            raise FileNotFoundError(f"makeblastdb executable not found: {candidate}")
        if not candidate.is_file():
            raise ValueError(f"makeblastdb path is not a file: {candidate}")
        return str(candidate)

    found = shutil.which("makeblastdb")
    if found:
        return found

    raise FileNotFoundError("makeblastdb executable could not be detected.")


def _clear_existing_blast_db_outputs(db_dir: Path) -> None:
    for path in db_dir.glob("db*"):
        if path.is_file():
            path.unlink()


def _collect_blast_db_outputs(db_prefix: str | Path) -> list[str]:
    prefix_path = Path(db_prefix)
    parent = prefix_path.parent
    stem = prefix_path.name
    files = sorted(
        str(path.resolve())
        for path in parent.glob(f"{stem}*")
        if path.is_file()
    )
    return files


def _validate_blast_db_outputs(db_prefix: str | Path, *, dbtype: str) -> list[str]:
    files = _collect_blast_db_outputs(db_prefix)
    required_suffixes = [".nhr", ".nin", ".nsq"] if str(dbtype) == "nucl" else [".phr", ".pin", ".psq"]
    missing = []
    for suffix in required_suffixes:
        target = str(Path(f"{db_prefix}{suffix}").resolve())
        if target not in files:
            missing.append(suffix)
    if missing:
        raise RuntimeError(
            "makeblastdb did not generate the expected DB files. "
            f"missing={','.join(missing)} prefix={db_prefix}"
        )
    return files


def list_blast_db_assets(
    db_path: str | Path,
    include_disabled: bool = False,
) -> list[dict[str, str]]:
    ensure_blast_db_asset_schema(db_path)
    connection = connect_asset_db(db_path)
    try:
        if include_disabled:
            rows = connection.execute(
                """
                SELECT
                    blast_db_id,
                    display_name,
                    genome_id,
                    dbtype,
                    build_status,
                    is_enabled
                FROM blast_db_asset
                ORDER BY display_name COLLATE NOCASE, blast_db_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT
                    blast_db_id,
                    display_name,
                    genome_id,
                    dbtype,
                    build_status,
                    is_enabled
                FROM blast_db_asset
                WHERE is_enabled = 1
                ORDER BY display_name COLLATE NOCASE, blast_db_id
                """
            ).fetchall()

        return [
            {
                "blast_db_id": str(row["blast_db_id"]),
                "display_name": str(row["display_name"]),
                "genome_id": str(row["genome_id"]),
                "dbtype": str(row["dbtype"]),
                "build_status": str(row["build_status"]),
                "is_enabled": str(row["is_enabled"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_blast_db_asset_details(
    db_path: str | Path,
    blast_db_id: str,
) -> dict[str, str]:
    ensure_blast_db_asset_schema(db_path)
    normalized_db_id = str(blast_db_id).strip()
    if not normalized_db_id:
        raise ValueError("blast_db_id must not be empty.")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                blast_db_id,
                display_name,
                genome_id,
                genome_fasta_sha256_snapshot,
                db_dir,
                db_prefix,
                dbtype,
                build_status,
                COALESCE(build_message, '') AS build_message,
                is_enabled,
                created_at,
                updated_at
            FROM blast_db_asset
            WHERE blast_db_id = ?
            """,
            (normalized_db_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"BLAST DB asset not found: {normalized_db_id}")

        return {
            "blast_db_id": str(row["blast_db_id"]),
            "display_name": str(row["display_name"]),
            "genome_id": str(row["genome_id"]),
            "genome_fasta_sha256_snapshot": str(row["genome_fasta_sha256_snapshot"]),
            "db_dir": str(row["db_dir"]),
            "db_prefix": str(row["db_prefix"]),
            "dbtype": str(row["dbtype"]),
            "build_status": str(row["build_status"]),
            "build_message": str(row["build_message"]),
            "is_enabled": str(row["is_enabled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
    finally:
        connection.close()


def prepare_blast_db_asset_build(
    db_path: str | Path,
    *,
    asset_store_path: str | Path,
    genome_id: str,
    blast_db_id: str,
    display_name: str = "",
    dbtype: str = "nucl",
    makeblastdb_executable: str = "",
    is_enabled: int = 1,
) -> dict[str, str]:
    ensure_blast_db_asset_schema(db_path)

    normalized_genome_id = str(genome_id).strip()
    normalized_db_id = str(blast_db_id).strip()
    normalized_display_name = str(display_name).strip() or normalized_db_id
    normalized_dbtype = str(dbtype).strip() or "nucl"

    if not normalized_genome_id:
        raise ValueError("genome_id must not be empty.")
    if not normalized_db_id:
        raise ValueError("blast_db_id must not be empty.")
    if normalized_dbtype not in {"nucl", "prot"}:
        raise ValueError(f"Unsupported BLAST dbtype: {normalized_dbtype}")

    genome_details = get_genome_asset_details(db_path, normalized_genome_id)
    fasta_path = str(genome_details["genome_fasta_path"]).strip()
    genome_sha256 = str(genome_details["genome_fasta_sha256"]).strip()
    if not fasta_path:
        raise ValueError(f"Genome asset has no FASTA path: {normalized_genome_id}")
    if not genome_sha256:
        raise ValueError(f"Genome asset has no SHA256 snapshot: {normalized_genome_id}")

    path_plan = plan_blast_db_paths(
        asset_store_path,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        blast_db_id=normalized_db_id,
    )
    db_dir = Path(path_plan["db_dir"])
    db_prefix = str(path_plan["db_prefix"])

    db_dir.mkdir(parents=True, exist_ok=True)
    _clear_existing_blast_db_outputs(db_dir)

    executable = _detect_makeblastdb_executable(makeblastdb_executable)
    build_message = (
        "BLAST DB build started. "
        f"executable={executable} fasta={fasta_path} db_prefix={db_prefix} dbtype={normalized_dbtype}"
    )
    _upsert_blast_db_asset(
        db_path,
        blast_db_id=normalized_db_id,
        display_name=normalized_display_name,
        genome_id=normalized_genome_id,
        genome_fasta_sha256_snapshot=genome_sha256,
        db_dir=str(db_dir),
        db_prefix=db_prefix,
        dbtype=normalized_dbtype,
        build_status="building",
        build_message=build_message,
        is_enabled=is_enabled,
    )

    return {
        "blast_db_id": normalized_db_id,
        "display_name": normalized_display_name,
        "genome_id": normalized_genome_id,
        "genome_fasta_sha256_snapshot": genome_sha256,
        "db_dir": str(db_dir),
        "db_prefix": db_prefix,
        "dbtype": normalized_dbtype,
        "fasta_path": fasta_path,
        "executable": executable,
    }


def finalize_blast_db_asset_build(
    db_path: str | Path,
    *,
    blast_db_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    db_dir: str,
    db_prefix: str,
    dbtype: str,
    is_enabled: int = 1,
) -> dict[str, str]:
    outputs = _validate_blast_db_outputs(db_prefix, dbtype=dbtype)
    message = (
        f"makeblastdb completed. files={len(outputs)} "
        f"db_prefix={db_prefix} dbtype={dbtype}"
    )
    _upsert_blast_db_asset(
        db_path,
        blast_db_id=str(blast_db_id).strip(),
        display_name=str(display_name).strip() or str(blast_db_id).strip(),
        genome_id=str(genome_id).strip(),
        genome_fasta_sha256_snapshot=str(genome_fasta_sha256_snapshot).strip(),
        db_dir=str(db_dir),
        db_prefix=str(db_prefix),
        dbtype=str(dbtype).strip() or "nucl",
        build_status="ready",
        build_message=message,
        is_enabled=is_enabled,
    )
    return get_blast_db_asset_details(db_path, str(blast_db_id).strip())


def mark_blast_db_asset_build_failed(
    db_path: str | Path,
    *,
    blast_db_id: str,
    display_name: str,
    genome_id: str,
    genome_fasta_sha256_snapshot: str,
    db_dir: str,
    db_prefix: str,
    dbtype: str,
    build_message: str,
    is_enabled: int = 1,
) -> None:
    _upsert_blast_db_asset(
        db_path,
        blast_db_id=str(blast_db_id).strip(),
        display_name=str(display_name).strip() or str(blast_db_id).strip(),
        genome_id=str(genome_id).strip(),
        genome_fasta_sha256_snapshot=str(genome_fasta_sha256_snapshot).strip(),
        db_dir=str(db_dir),
        db_prefix=str(db_prefix),
        dbtype=str(dbtype).strip() or "nucl",
        build_status="failed",
        build_message=str(build_message).strip(),
        is_enabled=is_enabled,
    )
# [P0032] end



# [P0059b-r2a] begin
def ensure_design_parameter_preset_schema(db_path: str | Path) -> None:
    initialize_asset_db(db_path)
    connection = connect_asset_db(db_path)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS design_parameter_preset (
                design_parameter_preset_pk INTEGER PRIMARY KEY,
                preset_id TEXT NOT NULL UNIQUE,
                preset_name TEXT NOT NULL,
                notes TEXT,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS design_parameter_preset_values (
                design_parameter_preset_values_pk INTEGER PRIMARY KEY,
                preset_id TEXT NOT NULL UNIQUE,
                sweep_json TEXT NOT NULL,
                search_json TEXT NOT NULL,
                primer3_json TEXT NOT NULL,
                scoring_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(preset_id) REFERENCES design_parameter_preset(preset_id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_design_parameter_preset_name ON design_parameter_preset(preset_name)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_design_parameter_preset_enabled ON design_parameter_preset(is_enabled)"
        )
        connection.commit()
    finally:
        connection.close()
    migrate_s1_v200_arm_defaults(db_path)


def _default_design_parameter_sections() -> dict[str, dict[str, object]]:
    return _current_design_parameter_default_sections()


def get_default_design_parameter_sections() -> dict[str, dict[str, object]]:
    return _default_design_parameter_sections()


def _json_dumps_sorted(payload: dict[str, object]) -> str:
    import json
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _utc_now_iso_z() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_design_parameter_sections(
    *,
    sweep: dict[str, object] | None = None,
    search: dict[str, object] | None = None,
    primer3: dict[str, object] | None = None,
    scoring: dict[str, object] | None = None,
) -> dict[str, dict[str, object]]:
    defaults = _default_design_parameter_sections()
    if sweep:
        defaults["sweep"].update(dict(sweep))
    if search:
        defaults["search"].update(dict(search))
    if primer3:
        defaults["primer3"].update(dict(primer3))
    if scoring:
        defaults["scoring"].update(dict(scoring))
    defaults["search"].pop("max_hsps", None)
    return defaults


def list_design_parameter_presets(db_path: str | Path, is_enabled: bool | None = True) -> list[dict[str, object]]:
    ensure_design_parameter_preset_schema(db_path)
    connection = connect_asset_db(db_path)
    try:
        sql = """
            SELECT
                p.preset_id,
                p.preset_name,
                p.notes,
                p.is_enabled,
                p.created_at,
                p.updated_at
            FROM design_parameter_preset AS p
        """
        params: list[object] = []
        if is_enabled is not None:
            sql += " WHERE p.is_enabled = ?"
            params.append(1 if is_enabled else 0)
        sql += " ORDER BY LOWER(p.preset_name), LOWER(p.preset_id)"
        rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def get_design_parameter_preset(db_path: str | Path, preset_id: str) -> dict[str, object]:
    import json

    ensure_design_parameter_preset_schema(db_path)
    preset_id = str(preset_id).strip()
    if not preset_id:
        raise ValueError("preset_id is required")

    connection = connect_asset_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT
                p.preset_id,
                p.preset_name,
                p.notes,
                p.is_enabled,
                p.created_at,
                p.updated_at,
                v.sweep_json,
                v.search_json,
                v.primer3_json,
                v.scoring_json
            FROM design_parameter_preset AS p
            JOIN design_parameter_preset_values AS v
              ON v.preset_id = p.preset_id
            WHERE p.preset_id = ?
            """,
            (preset_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"Design parameter preset not found: {preset_id}")
        payload = dict(row)
        payload["sweep"] = json.loads(str(payload.pop("sweep_json") or "{}"))
        payload["search"] = json.loads(str(payload.pop("search_json") or "{}"))
        payload["primer3"] = json.loads(str(payload.pop("primer3_json") or "{}"))
        payload["scoring"] = json.loads(str(payload.pop("scoring_json") or "{}"))
        return payload
    finally:
        connection.close()


def create_design_parameter_preset(
    db_path: str | Path,
    *,
    preset_name: str,
    preset_id: str | None = None,
    notes: str = "",
    is_enabled: int = 1,
    sweep: dict[str, object] | None = None,
    search: dict[str, object] | None = None,
    primer3: dict[str, object] | None = None,
    scoring: dict[str, object] | None = None,
) -> str:
    ensure_design_parameter_preset_schema(db_path)
    preset_name = str(preset_name).strip()
    if not preset_name:
        raise ValueError("preset_name is required")

    connection = connect_asset_db(db_path)
    try:
        if preset_id is None or not str(preset_id).strip():
            base = re.sub(r"[^A-Za-z0-9]+", "_", preset_name).strip("_").lower() or "design_parameters"
            candidate = base
            suffix = 1
            while connection.execute(
                "SELECT 1 FROM design_parameter_preset WHERE preset_id = ?",
                (candidate,),
            ).fetchone():
                suffix += 1
                candidate = f"{base}_{suffix}"
            preset_id = candidate
        else:
            preset_id = str(preset_id).strip()

        now = _utc_now_iso_z()
        sections = _normalize_design_parameter_sections(
            sweep=sweep,
            search=search,
            primer3=primer3,
            scoring=scoring,
        )
        from split_probe_designer.scientific_contracts import validate_new_run_policy
        validate_new_run_policy(sections['search'], sections['scoring'])

        connection.execute(
            """
            INSERT INTO design_parameter_preset (
                preset_id,
                preset_name,
                notes,
                is_enabled,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (preset_id, preset_name, str(notes), int(is_enabled), now, now),
        )
        connection.execute(
            """
            INSERT INTO design_parameter_preset_values (
                preset_id,
                sweep_json,
                search_json,
                primer3_json,
                scoring_json,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                preset_id,
                _json_dumps_sorted(sections["sweep"]),
                _json_dumps_sorted(sections["search"]),
                _json_dumps_sorted(sections["primer3"]),
                _json_dumps_sorted(sections["scoring"]),
                now,
                now,
            ),
        )
        connection.commit()
        return str(preset_id)
    finally:
        connection.close()


def update_design_parameter_preset(
    db_path: str | Path,
    preset_id: str,
    *,
    preset_name: str | None = None,
    notes: str | None = None,
    is_enabled: int | None = None,
    sweep: dict[str, object] | None = None,
    search: dict[str, object] | None = None,
    primer3: dict[str, object] | None = None,
    scoring: dict[str, object] | None = None,
) -> None:
    import json

    ensure_design_parameter_preset_schema(db_path)
    preset_id = str(preset_id).strip()
    if not preset_id:
        raise ValueError("preset_id is required")

    connection = connect_asset_db(db_path)
    try:
        existing = connection.execute(
            """
            SELECT
                p.preset_id,
                p.preset_name,
                p.notes,
                p.is_enabled,
                v.sweep_json,
                v.search_json,
                v.primer3_json,
                v.scoring_json
            FROM design_parameter_preset AS p
            JOIN design_parameter_preset_values AS v
              ON v.preset_id = p.preset_id
            WHERE p.preset_id = ?
            """,
            (preset_id,),
        ).fetchone()
        if existing is None:
            raise KeyError(f"Design parameter preset not found: {preset_id}")

        existing = dict(existing)
        sections = _normalize_design_parameter_sections(
            sweep=json.loads(str(existing["sweep_json"] or "{}")),
            search=json.loads(str(existing["search_json"] or "{}")),
            primer3=json.loads(str(existing["primer3_json"] or "{}")),
            scoring=json.loads(str(existing["scoring_json"] or "{}")),
        )
        if sweep is not None:
            sections["sweep"] = dict(sweep)
        if search is not None:
            sections["search"] = dict(search)
        if primer3 is not None:
            sections["primer3"] = dict(primer3)
        if scoring is not None:
            sections["scoring"] = dict(scoring)
        sections["search"].pop("max_hsps", None)

        from split_probe_designer.scientific_contracts import validate_new_run_policy
        validate_new_run_policy(sections['search'], sections['scoring'])
        now = _utc_now_iso_z()
        connection.execute(
            """
            UPDATE design_parameter_preset
               SET preset_name = ?,
                   notes = ?,
                   is_enabled = ?,
                   updated_at = ?
             WHERE preset_id = ?
            """,
            (
                str(preset_name).strip() if preset_name is not None else str(existing["preset_name"]),
                str(notes) if notes is not None else str(existing["notes"] or ""),
                int(is_enabled) if is_enabled is not None else int(existing["is_enabled"]),
                now,
                preset_id,
            ),
        )
        connection.execute(
            """
            UPDATE design_parameter_preset_values
               SET sweep_json = ?,
                   search_json = ?,
                   primer3_json = ?,
                   scoring_json = ?,
                   updated_at = ?
             WHERE preset_id = ?
            """,
            (
                _json_dumps_sorted(sections["sweep"]),
                _json_dumps_sorted(sections["search"]),
                _json_dumps_sorted(sections["primer3"]),
                _json_dumps_sorted(sections["scoring"]),
                now,
                preset_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def delete_design_parameter_preset(db_path: str | Path, preset_id: str) -> None:
    ensure_design_parameter_preset_schema(db_path)
    preset_id = str(preset_id).strip()
    if not preset_id:
        raise ValueError("preset_id is required")

    connection = connect_asset_db(db_path)
    try:
        connection.execute("DELETE FROM design_parameter_preset_values WHERE preset_id = ?", (preset_id,))
        connection.execute("DELETE FROM design_parameter_preset WHERE preset_id = ?", (preset_id,))
        connection.commit()
    finally:
        connection.close()
# [P0059b-r2a] end
