from __future__ import annotations

import json
from typing import Any

ASSET_KIND_LABELS: dict[str, str] = {
    "adaptor_5p": "5' adaptor",
    "adaptor_3p": "3' adaptor",
    "initiator": "Initiator",
    "hairpin": "Hairpin",
    "other": "Other",
}


def format_kind_label(asset_kind: str, kind_label_map: dict[str, str] | None = None) -> str:
    mapping = kind_label_map or ASSET_KIND_LABELS
    kind = str(asset_kind or "").strip()
    return mapping.get(kind, kind or "-")


def audit_row_total_hits(audit_row: dict[str, Any] | None) -> int:
    if not isinstance(audit_row, dict):
        return 0
    try:
        return int(audit_row.get("total_hit_count") or 0)
    except (TypeError, ValueError):
        return 0


def format_audit_status(audit_row: dict[str, Any] | None) -> str:
    """PASS/FAIL badge, matching the existing off-target-detected contract (hits > 0 => FAIL)."""
    if not isinstance(audit_row, dict):
        return "NOT AUDITED"
    return "FAIL" if audit_row_total_hits(audit_row) > 0 else "PASS"


def format_hit_count(audit_row: dict[str, Any] | None) -> str:
    if not isinstance(audit_row, dict):
        return "-"
    return str(audit_row_total_hits(audit_row))


def hits_from_audit_row(audit_row: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract the structured hit list from an audit row's summary_json.

    summary_json may already be a dict (freshly recorded) or a JSON string
    (round-tripped through sqlite). Malformed JSON degrades to no hits
    rather than raising, but is never silently swallowed by a bare except.
    """
    if not isinstance(audit_row, dict):
        return []
    summary = audit_row.get("summary_json")
    if isinstance(summary, str):
        text = summary.strip()
        if not text:
            summary = {}
        else:
            try:
                summary = json.loads(text)
            except (json.JSONDecodeError, TypeError, ValueError):
                summary = {}
    if not isinstance(summary, dict):
        return []
    hits = summary.get("hits")
    if not isinstance(hits, list):
        return []
    return [dict(hit) for hit in hits if isinstance(hit, dict)]


def sequence_asset_summary_rows(
    *,
    genome_label: str,
    asset_display_name: str,
    asset_kind: str,
    audit_row: dict[str, Any] | None,
    kind_label_map: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    """Compact key/value rows for the Sequence Assets Audit Results panel."""
    return [
        ("Genome", str(genome_label or "-")),
        ("Status", format_audit_status(audit_row)),
        ("Asset", str(asset_display_name or "-")),
        ("Role", format_kind_label(asset_kind, kind_label_map)),
        ("Hits", format_hit_count(audit_row)),
    ]


def pair_summary_sides(
    *,
    left_label: str,
    left_audit: dict[str, Any] | None,
    right_label: str,
    right_audit: dict[str, Any] | None,
) -> dict[str, dict[str, str]]:
    """5'/3' side-by-side values for the Adaptor Pairs Audit Results grid."""
    return {
        "5'": {
            "asset": str(left_label or "-"),
            "status": format_audit_status(left_audit),
            "hits": format_hit_count(left_audit),
        },
        "3'": {
            "asset": str(right_label or "-"),
            "status": format_audit_status(right_audit),
            "hits": format_hit_count(right_audit),
        },
    }


def _format_percent(value: Any) -> str:
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return "-"


def _format_int(value: Any) -> str:
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return "-"


def normalize_hit_row(hit: dict[str, Any], *, side: str = "") -> dict[str, str]:
    """Convert one raw BLAST hit record into safe, display-ready table cell text.

    Only fields the backend actually emits (sseqid/pident/qcovhsp/sstart/send/mismatch)
    are used; nothing is inferred or regex-parsed from free text.
    """
    if not isinstance(hit, dict):
        hit = {}

    sstart = hit.get("sstart")
    send = hit.get("send")
    if sstart in (None, "") or send in (None, ""):
        position = "-"
    else:
        position = f"{sstart}-{send}"

    row: dict[str, str] = {
        "sequence": str(hit.get("sseqid") or "-"),
        "identity": _format_percent(hit.get("pident")),
        "coverage": _format_percent(hit.get("qcovhsp")),
        "position": position,
        "mismatch": _format_int(hit.get("mismatch")),
    }
    if side:
        row = {"side": side, **row}
    return row


def normalize_hit_rows(hits: list[dict[str, Any]], *, side: str = "") -> list[dict[str, str]]:
    return [normalize_hit_row(hit, side=side) for hit in hits]
