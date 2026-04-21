from __future__ import annotations

from pathlib import Path

from .adapter_api import (
    FullProbePairwiseResult,
    FullProbeQcConfig,
    FullProbeSingleResult,
)


# [P0060b-r5b-1] begin
def _normalize_engine_name(engine: str) -> str:
    normalized = str(engine or "").strip().lower()
    if not normalized:
        raise ValueError("full-probe QC engine is required")
    return normalized


def evaluate_full_probe_single_structure(
    *,
    engine: str,
    probe_id: str,
    probe_seq_full: str,
    work_dir: Path,
    config: FullProbeQcConfig | None = None,
) -> FullProbeSingleResult:
    engine_name = _normalize_engine_name(engine)
    if engine_name == "none":
        raise ValueError("engine='none' must not call evaluate_full_probe_single_structure()")
    if not str(probe_id or "").strip():
        raise ValueError("probe_id is required")
    if not str(probe_seq_full or "").strip():
        raise ValueError("probe_seq_full is required")

    if engine_name == "rnastructure":
        from .rnastructure_adapter import evaluate_single_impl

        return evaluate_single_impl(
            probe_id=str(probe_id).strip(),
            probe_seq_full=str(probe_seq_full).strip(),
            work_dir=Path(work_dir),
            config=dict(config or {}),
        )
    if engine_name == "viennarna":
        from .viennarna_adapter import evaluate_single_impl

        return evaluate_single_impl(
            probe_id=str(probe_id).strip(),
            probe_seq_full=str(probe_seq_full).strip(),
            work_dir=Path(work_dir),
            config=dict(config or {}),
        )

    raise ValueError(f"unsupported full-probe QC engine: {engine_name}")


def evaluate_full_probe_pairwise_interaction(
    *,
    engine: str,
    probe_id_a: str,
    probe_seq_full_a: str,
    probe_id_b: str,
    probe_seq_full_b: str,
    work_dir: Path,
    config: FullProbeQcConfig | None = None,
) -> FullProbePairwiseResult:
    engine_name = _normalize_engine_name(engine)
    if engine_name == "none":
        raise ValueError("engine='none' must not call evaluate_full_probe_pairwise_interaction()")
    if not str(probe_id_a or "").strip():
        raise ValueError("probe_id_a is required")
    if not str(probe_id_b or "").strip():
        raise ValueError("probe_id_b is required")
    if not str(probe_seq_full_a or "").strip():
        raise ValueError("probe_seq_full_a is required")
    if not str(probe_seq_full_b or "").strip():
        raise ValueError("probe_seq_full_b is required")

    if engine_name == "rnastructure":
        from .rnastructure_adapter import evaluate_pairwise_impl

        return evaluate_pairwise_impl(
            probe_id_a=str(probe_id_a).strip(),
            probe_seq_full_a=str(probe_seq_full_a).strip(),
            probe_id_b=str(probe_id_b).strip(),
            probe_seq_full_b=str(probe_seq_full_b).strip(),
            work_dir=Path(work_dir),
            config=dict(config or {}),
        )
    if engine_name == "viennarna":
        from .viennarna_adapter import evaluate_pairwise_impl

        return evaluate_pairwise_impl(
            probe_id_a=str(probe_id_a).strip(),
            probe_seq_full_a=str(probe_seq_full_a).strip(),
            probe_id_b=str(probe_id_b).strip(),
            probe_seq_full_b=str(probe_seq_full_b).strip(),
            work_dir=Path(work_dir),
            config=dict(config or {}),
        )

    raise ValueError(f"unsupported full-probe QC engine: {engine_name}")


def resolve_full_probe_qc_engines(full_probe_qc_engine: str) -> list[str]:
    engine_name = _normalize_engine_name(full_probe_qc_engine)
    if engine_name == "none":
        return []
    if engine_name in {"rnastructure", "viennarna"}:
        return [engine_name]
    raise ValueError(f"unsupported full-probe QC engine: {engine_name}")
# [P0060b-r5b-1] end
