from __future__ import annotations

from typing import Any


KNOWN_ANNOTATION_TYPES = ("ORF", "UTR5", "UTR3", "exon", "custom")
OTHER_ANNOTATION_TYPE_LABEL = "other..."


def normalize_editor_annotation_rows(
    rows: list[dict[str, Any]],
    *,
    target_id: str,
    target_length: int,
) -> list[dict[str, Any]]:
    normalized_target_id = str(target_id or "").strip()
    if not normalized_target_id:
        raise ValueError("target_id is required")

    normalized_target_length = int(target_length or 0)
    if normalized_target_length < 1:
        raise ValueError("target_length must be positive")

    normalized_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        annotation_type = str(row.get("annotation_type") or "").strip()
        if not annotation_type or annotation_type == OTHER_ANNOTATION_TYPE_LABEL:
            raise ValueError(f"row {index}: annotation_type is required")

        try:
            start_1based = int(str(row.get("start_1based") or "").strip())
            end_1based = int(str(row.get("end_1based") or "").strip())
        except ValueError as exc:
            raise ValueError(f"row {index}: start_1based/end_1based must be integers") from exc

        if start_1based < 1 or end_1based < 1:
            raise ValueError(f"row {index}: interval must be 1-based and positive")
        if start_1based > end_1based:
            raise ValueError(f"row {index}: start_1based must be <= end_1based")
        if end_1based > normalized_target_length:
            raise ValueError(
                f"row {index}: end_1based={end_1based} exceeds "
                f"target length {normalized_target_length}"
            )

        normalized_rows.append(
            {
                "target_id": normalized_target_id,
                "annotation_type": annotation_type,
                "start_1based": start_1based,
                "end_1based": end_1based,
                "label": str(row.get("label") or "").strip(),
                "sort_order": len(normalized_rows) + 1,
                # [P312] "Exclude from probe design" — reject overlapping candidates
                "exclude_design": bool(row.get("exclude_design")),
            }
        )

    return normalized_rows
