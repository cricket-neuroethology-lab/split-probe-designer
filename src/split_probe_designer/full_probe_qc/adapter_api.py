from __future__ import annotations

from typing import Any, Literal, TypedDict


# [P0060b-r5b-1] begin
SingleAlertLevel = Literal["none", "info", "warn", "reject", "error"]
PairwiseAlertLevel = Literal["none", "info", "warn", "strong", "error"]


class FullProbeQcConfig(TypedDict, total=False):
    temperature_c: float
    sodium_molar: float
    magnesium_molar: float
    keep_debug_artifacts: bool


class FullProbeSingleResult(TypedDict):
    probe_id: str
    engine: str
    score_raw: float
    penalty: float
    alert_level: SingleAlertLevel
    summary: str
    mfe_kcal_mol: float | None
    structure_dot_bracket: str
    paired_count: int
    unpaired_count: int
    paired_fraction: float | None
    max_stem_bp: int
    max_loop_nt: int
    detail_json: dict[str, Any]


class FullProbePairwiseResult(TypedDict):
    probe_id_a: str
    probe_id_b: str
    engine: str
    interaction_score_raw: float
    alert_level: PairwiseAlertLevel
    summary: str
    detail_json: dict[str, Any]


def build_single_error_result(
    *,
    probe_id: str,
    engine: str,
    summary: str,
    detail_json: dict[str, Any] | None = None,
) -> FullProbeSingleResult:
    return {
        "probe_id": str(probe_id),
        "engine": str(engine),
        "score_raw": 0.0,
        "penalty": 0.0,
        "alert_level": "error",
        "summary": str(summary),
        "mfe_kcal_mol": None,
        "structure_dot_bracket": "",
        "paired_count": 0,
        "unpaired_count": 0,
        "paired_fraction": None,
        "max_stem_bp": 0,
        "max_loop_nt": 0,
        "detail_json": dict(detail_json or {}),
    }


def build_pairwise_error_result(
    *,
    probe_id_a: str,
    probe_id_b: str,
    engine: str,
    summary: str,
    detail_json: dict[str, Any] | None = None,
) -> FullProbePairwiseResult:
    return {
        "probe_id_a": str(probe_id_a),
        "probe_id_b": str(probe_id_b),
        "engine": str(engine),
        "interaction_score_raw": 0.0,
        "alert_level": "error",
        "summary": str(summary),
        "detail_json": dict(detail_json or {}),
    }
# [P0060b-r5b-1] end
