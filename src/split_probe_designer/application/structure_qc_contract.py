"""Shared new-run contract for R5 full-oligo structure QC settings."""
from __future__ import annotations

import math


R5_SELECTION_MODE = "structure_aware_uncapped_v1"
DEFAULT_ENGINE = "viennarna"
DEFAULT_ALERT_THRESHOLD = 3.0
DEFAULT_SCORE_REFERENCE = 8.0
VISIBLE_ENGINES = frozenset({"none", "rnastructure", "viennarna"})


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"INVALID_STRUCTURE_QC_SETTING: {label} must be a finite number")
    return float(value)


def normalize_r5_structure_qc_snapshot(snapshot: dict) -> dict:
    """Return a normalized snapshot and reject unsupported R5 execution modes."""
    if type(snapshot) is not dict:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: design_defaults must be an object")
    normalized = dict(snapshot)
    if normalized.get("scientific_selection_mode") != R5_SELECTION_MODE:
        return normalized

    raw_engine = normalized.get("full_probe_qc_engine", DEFAULT_ENGINE)
    if not isinstance(raw_engine, str):
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: full_probe_qc_engine must be a string")
    engine = raw_engine.strip().lower()
    if engine not in VISIBLE_ENGINES:
        raise ValueError(f"UNSUPPORTED_STRUCTURE_QC_ENGINE: {raw_engine!r}")
    if engine == "rnastructure":
        raise ValueError(
            f"UNSUPPORTED_R5_STRUCTURE_QC_ENGINE: {engine}; "
            "RNAstructure is not qualified for structure_aware_uncapped_v1"
        )

    scoring = normalized.get("scoring")
    if type(scoring) is not dict:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: scoring must be an object")
    scoring = dict(scoring)
    alert = _finite_number(
        scoring.get("structure_alert_threshold", DEFAULT_ALERT_THRESHOLD),
        "scoring.structure_alert_threshold",
    )
    reference = _finite_number(
        scoring.get("structure_score_reference", DEFAULT_SCORE_REFERENCE),
        "scoring.structure_score_reference",
    )
    if alert < 0:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: structure_alert_threshold must be nonnegative")
    if reference <= 0:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: structure_score_reference must be positive")
    if alert > reference:
        raise ValueError(
            "INVALID_STRUCTURE_QC_SETTING: structure_alert_threshold must be <= structure_score_reference"
        )

    scoring["structure_alert_threshold"] = alert
    scoring["structure_score_reference"] = reference
    normalized["scoring"] = scoring
    normalized["full_probe_qc_engine"] = engine
    return normalized


def effective_r5_structure_qc_settings(context: dict) -> dict[str, float | str]:
    if type(context) is not dict:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: context must be an object")
    snapshot = normalize_r5_structure_qc_snapshot(context.get("design_defaults_snapshot"))
    snapshot_engine = snapshot["full_probe_qc_engine"]
    context_engine = context.get("full_probe_qc_engine", snapshot_engine)
    if not isinstance(context_engine, str) or context_engine.strip().lower() != snapshot_engine:
        raise ValueError("INVALID_STRUCTURE_QC_SETTING: context/snapshot engine mismatch")
    scoring = snapshot["scoring"]
    return {
        "engine": snapshot_engine,
        "alert_threshold": scoring["structure_alert_threshold"],
        "score_reference": scoring["structure_score_reference"],
    }
