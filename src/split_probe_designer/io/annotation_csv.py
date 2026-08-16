from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path
from typing import Any, Iterable


ANNOTATION_TYPES = {"ORF", "UTR5", "UTR3", "exon", "custom"}
REQUIRED_COLUMNS = {
    "target_id",
    "annotation_type",
    "start_1based",
    "end_1based",
    "label",
}


def _normalize_target_lengths(target_lengths: dict[str, int] | Iterable[dict[str, Any]]) -> dict[str, int]:
    if isinstance(target_lengths, dict):
        return {
            str(target_id or "").strip(): int(length)
            for target_id, length in target_lengths.items()
            if str(target_id or "").strip()
        }

    normalized: dict[str, int] = {}
    for row in target_lengths:
        target_id = str(row.get("target_id") or "").strip()
        if not target_id:
            continue
        normalized[target_id] = int(row.get("length") or 0)
    return normalized


def _parse_int(value: object, *, field_name: str, row_number: int) -> int:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"row {row_number}: {field_name} is required")
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"row {row_number}: {field_name} must be an integer: {text}") from exc


# [P312] begin
_TRUE_TOKENS = {"1", "true", "yes", "y"}


def _parse_bool(value: object) -> bool:
    return str(value or "").strip().lower() in _TRUE_TOKENS
# [P312] end


def parse_annotation_csv_text(
    csv_text: str,
    *,
    target_lengths: dict[str, int] | Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    targets = _normalize_target_lengths(target_lengths)
    if not targets:
        raise ValueError("target_lengths must include at least one target_id")

    reader = csv.DictReader(StringIO(str(csv_text or "")))
    if reader.fieldnames is None:
        raise ValueError("annotation CSV must include a header row")

    fieldnames = {str(name or "").strip() for name in reader.fieldnames}
    missing = sorted(REQUIRED_COLUMNS - fieldnames)
    if missing:
        raise ValueError("annotation CSV missing required column(s): " + ", ".join(missing))

    annotations: list[dict[str, Any]] = []
    warnings: list[str] = []
    intervals_by_target: dict[str, list[tuple[int, int]]] = {}

    for row_number, row in enumerate(reader, start=2):
        target_id = str(row.get("target_id") or "").strip()
        if not target_id:
            raise ValueError(f"row {row_number}: target_id is required")
        if target_id not in targets:
            raise ValueError(f"row {row_number}: unknown target_id: {target_id}")

        annotation_type = str(row.get("annotation_type") or "").strip()
        if annotation_type not in ANNOTATION_TYPES:
            raise ValueError(
                f"row {row_number}: annotation_type must be one of "
                + ", ".join(sorted(ANNOTATION_TYPES))
            )

        start_1based = _parse_int(row.get("start_1based"), field_name="start_1based", row_number=row_number)
        end_1based = _parse_int(row.get("end_1based"), field_name="end_1based", row_number=row_number)

        if start_1based < 1 or end_1based < 1:
            raise ValueError(f"row {row_number}: annotation interval must be 1-based and positive")
        if start_1based > end_1based:
            raise ValueError(f"row {row_number}: start_1based must be <= end_1based")

        target_length = int(targets[target_id])
        if end_1based > target_length:
            raise ValueError(
                f"row {row_number}: end_1based={end_1based} exceeds "
                f"target length {target_length} for {target_id}"
            )

        for existing_start, existing_end in intervals_by_target.get(target_id, []):
            if not (end_1based < existing_start or start_1based > existing_end):
                warnings.append(f"row {row_number}: annotation overlaps an earlier interval on {target_id}")
                break

        intervals_by_target.setdefault(target_id, []).append((start_1based, end_1based))
        annotations.append(
            {
                "target_id": target_id,
                "annotation_type": annotation_type,
                "start_1based": start_1based,
                "end_1based": end_1based,
                "label": str(row.get("label") or "").strip(),
                "sort_order": len(annotations) + 1,
                # [P312] optional column; absent/empty in older CSVs means "not excluded"
                "exclude_design": _parse_bool(row.get("exclude_design")),
            }
        )

    return annotations, warnings


def parse_annotation_csv_file(
    csv_path: str | Path,
    *,
    target_lengths: dict[str, int] | Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    path = Path(csv_path).expanduser().resolve()
    return parse_annotation_csv_text(
        path.read_text(encoding="utf-8"),
        target_lengths=target_lengths,
    )


def annotation_rows_to_csv_text(rows: Iterable[dict[str, Any]]) -> str:
    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "target_id",
            "annotation_type",
            "start_1based",
            "end_1based",
            "label",
            "exclude_design",
        ],
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "target_id": str(row.get("target_id") or "").strip(),
                "annotation_type": str(row.get("annotation_type") or "").strip(),
                "start_1based": int(row.get("start_1based") or 0),
                "end_1based": int(row.get("end_1based") or 0),
                "label": str(row.get("label") or "").strip(),
                "exclude_design": "1" if bool(row.get("exclude_design")) else "0",
            }
        )
    return buffer.getvalue()
