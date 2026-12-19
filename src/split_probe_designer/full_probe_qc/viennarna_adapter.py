from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path

from split_probe_designer.db.asset_db import resolve_external_tool_executable
from split_probe_designer.provenance import run_recorded

from .adapter_api import (
    FullProbePairwiseResult,
    FullProbeQcConfig,
    FullProbeSingleResult,
    build_pairwise_error_result,
    build_single_error_result,
)


# [P0060b-r5b-3] begin
_DOT_BRACKET_RE = re.compile(r"^[().]+$")
_ENERGY_IN_PARENS_RE = re.compile(r"\(\s*([-+]?(?:\d+(?:\.\d+)?|\.\d+))\)")


def _normalize_sequence(sequence: str) -> str:
    normalized = "".join(str(sequence or "").split()).upper()
    if not normalized:
        raise ValueError("probe sequence is empty")
    return normalized


def _temperature_celsius(config: FullProbeQcConfig) -> float:
    return float(config.get("temperature_c", 37.0))


def _keep_debug_artifacts(config: FullProbeQcConfig) -> bool:
    return bool(config.get("keep_debug_artifacts", False))


# [P0060b-r5b-4b] begin
def _resolve_executable(
    executable_name: str,
    config: FullProbeQcConfig,
    *path_fallback_names: str,
) -> str:
    asset_db_path = str(config.get("asset_db_path") or "").strip()
    if asset_db_path:
        try:
            resolved = str(resolve_external_tool_executable(asset_db_path, executable_name) or "").strip()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"ViennaRNA resolver failed for {executable_name}: {exc}"
            ) from exc
        if resolved:
            return str(Path(resolved).expanduser().resolve())

    explicit_paths = config.get("external_tool_paths") or {}
    explicit = ""
    if isinstance(explicit_paths, dict):
        explicit = str(explicit_paths.get(executable_name) or "").strip()
    if explicit:
        return str(Path(explicit).expanduser().resolve())

    for name in path_fallback_names or (executable_name,):
        resolved = shutil.which(name)
        if resolved:
            return str(Path(resolved).expanduser().resolve())

    joined = ", ".join(path_fallback_names or (executable_name,))
    raise RuntimeError(
        f"ViennaRNA executable was not found. executable={executable_name}; PATH fallbacks={joined}"
    )
# [P0060b-r5b-4b] end


def _prepare_work_dir(work_dir: Path, kind: str, tag: str) -> Path:
    safe_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag or "probe")).strip("._") or "probe"
    root = Path(work_dir) / "viennarna" / kind / f"{safe_tag}_{uuid.uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _run_command(
    args: list[str],
    *,
    cwd: Path,
    input_text: str,
    timeout_seconds: float | None = None,
) -> subprocess.CompletedProcess[str]:
    operational = {} if timeout_seconds is None else {"timeout": timeout_seconds}
    completed = run_recorded(
        args,
        cwd=str(cwd),
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
        **operational,
    )
    if completed.returncode != 0:
        stderr = str(completed.stderr or "").strip()
        stdout = str(completed.stdout or "").strip()
        message = stderr or stdout or f"exit_code={completed.returncode}"
        raise RuntimeError(f"command failed: {' '.join(args)} :: {message}")
    return completed


def _parse_energy_from_stdout(stdout_text: str) -> float:
    return _parse_single_record(stdout_text)[1]


def _parse_single_record(stdout_text: str, *, expected_id=None, expected_sequence=None):
    import math
    lines = [line.strip() for line in str(stdout_text or '').splitlines() if line.strip()]
    if len(lines) != 3 or not lines[0].startswith('>') or len(lines[0]) == 1:
        raise RuntimeError('RNAfold must return exactly one identified sequence/structure record')
    identifier, sequence = lines[0][1:], lines[1]
    if not re.fullmatch(r'[ACGTURYSWKMBDHVN]+', sequence):
        raise RuntimeError('Invalid RNAfold sequence alphabet')
    if expected_id is not None and identifier != str(expected_id):
        raise RuntimeError('RNAfold identifier differs from requested probe')
    # RNAfold normally converts DNA T to U; those echoes represent the same input.
    if expected_sequence is not None and sequence.replace('T', 'U') != str(expected_sequence).upper().replace('T', 'U'):
        raise RuntimeError('RNAfold echoed sequence differs from requested probe')
    record = re.fullmatch(r'([().]+)\s+\(\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*\)', lines[2])
    if record is None:
        raise RuntimeError('Malformed RNAfold structure/energy record')
    structure, energy = record[1], float(record[2])
    if len(structure) != len(sequence) or not math.isfinite(energy):
        raise RuntimeError('Invalid RNAfold structure length or nonfinite energy')
    _structure_metrics_from_dot_bracket(structure)
    return structure, energy


def _parse_duplex_energy_from_stdout(stdout_text: str) -> float:
    import math
    lines = [line.strip() for line in str(stdout_text or '').splitlines() if line.strip()]
    matches = _ENERGY_IN_PARENS_RE.findall(lines[0]) if len(lines) == 1 else []
    if len(matches) != 1 or not math.isfinite(float(matches[0])):
        raise RuntimeError('Malformed RNAduplex energy response')
    return float(matches[0])


def _parse_dot_bracket_from_stdout(stdout_text: str) -> str:
    return _parse_single_record(stdout_text)[0]


def _structure_metrics_from_dot_bracket(dot_bracket: str) -> dict[str, float | int]:
    from .structure_metrics import structure_metrics
    return structure_metrics(dot_bracket)


def _single_alert_level(score_raw: float, config: FullProbeQcConfig) -> str:
    reject_threshold = float(config.get("single_reject_threshold", 8.0))
    warn_threshold = float(config.get("single_warn_threshold", 3.0))
    if score_raw >= reject_threshold:
        return "reject"
    if score_raw >= warn_threshold:
        return "warn"
    if score_raw > 0.0:
        return "info"
    return "none"


def _pairwise_alert_level(score_raw: float, config: FullProbeQcConfig) -> str:
    strong_threshold = float(config.get("pairwise_strong_threshold", 12.0))
    warn_threshold = float(config.get("pairwise_warn_threshold", 6.0))
    if score_raw >= strong_threshold:
        return "strong"
    if score_raw >= warn_threshold:
        return "warn"
    if score_raw > 0.0:
        return "info"
    return "none"


def _single_summary(score_raw: float, energy_kcal_mol: float, alert_level: str) -> str:
    return (
        f"ViennaRNA single-strand MFE={energy_kcal_mol:.2f} kcal/mol "
        f"(score={score_raw:.2f}, alert={alert_level})."
    )


def _pairwise_summary(score_raw: float, energy_kcal_mol: float, alert_level: str) -> str:
    return (
        f"ViennaRNA pairwise MFE={energy_kcal_mol:.2f} kcal/mol "
        f"(score={score_raw:.2f}, alert={alert_level})."
    )


def evaluate_single_impl(
    *,
    probe_id: str,
    probe_seq_full: str,
    work_dir: Path,
    config: FullProbeQcConfig,
) -> FullProbeSingleResult:
    engine = "viennarna"
    local_work_dir = _prepare_work_dir(Path(work_dir), "single", probe_id)

    try:
        sequence = _normalize_sequence(probe_seq_full)
        temperature_c = _temperature_celsius(config)
        rnafold_exe = _resolve_executable("RNAfold", config, "RNAfold")

        cmd = [
            rnafold_exe,
            "--noPS",
            "-P",
            "DNA",
            "-T",
            f"{temperature_c:.2f}",
        ]
        input_text = f">{probe_id}\n{sequence}\n"
        if "timeout_seconds" in config:
            completed = _run_command(cmd, cwd=local_work_dir, input_text=input_text, timeout_seconds=config["timeout_seconds"])
        else:
            completed = _run_command(cmd, cwd=local_work_dir, input_text=input_text)
        structure_dot_bracket, energy_kcal_mol = _parse_single_record(
            completed.stdout, expected_id=probe_id, expected_sequence=sequence)
        structure_metrics = _structure_metrics_from_dot_bracket(structure_dot_bracket)
        score_raw = round(abs(min(0.0, energy_kcal_mol)), 4)
        penalty = score_raw
        alert_level = _single_alert_level(score_raw, config)

        return {
            "probe_id": str(probe_id),
            "engine": engine,
            "score_raw": score_raw,
            "penalty": penalty,
            "alert_level": alert_level,
            "summary": _single_summary(score_raw, energy_kcal_mol, alert_level),
            "mfe_kcal_mol": energy_kcal_mol,
            "structure_dot_bracket": structure_dot_bracket,
            "paired_count": int(structure_metrics["paired_count"]),
            "unpaired_count": int(structure_metrics["unpaired_count"]),
            "paired_fraction": float(structure_metrics["paired_fraction"]),
            "max_stem_bp": int(structure_metrics["max_stem_bp"]),
            "max_loop_nt": int(structure_metrics["max_loop_nt"]),
            "detail_json": {
                "status": "ok",
                "engine": engine,
                "probe_id": str(probe_id),
                "probe_seq_full": sequence,
                "energy_kcal_mol": energy_kcal_mol,
                "structure_dot_bracket": structure_dot_bracket,
                "temperature_c": temperature_c,
                "rnafold_executable": rnafold_exe,
                "stdout": str(completed.stdout or ""),
                "stderr": str(completed.stderr or ""),
                "work_dir": str(local_work_dir),
            },
        }
    except Exception as exc:
        return build_single_error_result(
            probe_id=str(probe_id),
            engine=engine,
            summary=f"ViennaRNA single evaluation failed: {exc}",
            detail_json={
                "status": "error",
                "probe_id": str(probe_id),
                "probe_seq_full": str(probe_seq_full or ""),
                "work_dir": str(local_work_dir),
                "error": repr(exc),
            },
        )
    finally:
        if not _keep_debug_artifacts(config):
            shutil.rmtree(local_work_dir, ignore_errors=True)


def evaluate_pairwise_impl(
    *,
    probe_id_a: str,
    probe_seq_full_a: str,
    probe_id_b: str,
    probe_seq_full_b: str,
    work_dir: Path,
    config: FullProbeQcConfig,
) -> FullProbePairwiseResult:
    engine = "viennarna"
    local_work_dir = _prepare_work_dir(Path(work_dir), "pairwise", f"{probe_id_a}__{probe_id_b}")

    try:
        seq_a = _normalize_sequence(probe_seq_full_a)
        seq_b = _normalize_sequence(probe_seq_full_b)
        temperature_c = _temperature_celsius(config)
        rnaduplex_exe = _resolve_executable("RNAduplex", config, "RNAduplex")

        cmd = [
            rnaduplex_exe,
            "-P",
            "DNA",
            "-T",
            f"{temperature_c:.2f}",
        ]
        input_text = f"{seq_a}\n{seq_b}\n@\n"
        completed = _run_command(cmd, cwd=local_work_dir, input_text=input_text)
        energy_kcal_mol = _parse_duplex_energy_from_stdout(completed.stdout)
        interaction_score_raw = round(abs(min(0.0, energy_kcal_mol)), 4)
        alert_level = _pairwise_alert_level(interaction_score_raw, config)

        return {
            "probe_id_a": str(probe_id_a),
            "probe_id_b": str(probe_id_b),
            "engine": engine,
            "interaction_score_raw": interaction_score_raw,
            "alert_level": alert_level,
            "summary": _pairwise_summary(interaction_score_raw, energy_kcal_mol, alert_level),
            "detail_json": {
                "status": "ok",
                "engine": engine,
                "probe_id_a": str(probe_id_a),
                "probe_id_b": str(probe_id_b),
                "probe_seq_full_a": seq_a,
                "probe_seq_full_b": seq_b,
                "energy_kcal_mol": energy_kcal_mol,
                "temperature_c": temperature_c,
                "rnaduplex_executable": rnaduplex_exe,
                "stdout": str(completed.stdout or ""),
                "stderr": str(completed.stderr or ""),
                "work_dir": str(local_work_dir),
            },
        }
    except Exception as exc:
        return build_pairwise_error_result(
            probe_id_a=str(probe_id_a),
            probe_id_b=str(probe_id_b),
            engine=engine,
            summary=f"ViennaRNA pairwise evaluation failed: {exc}",
            detail_json={
                "status": "error",
                "probe_id_a": str(probe_id_a),
                "probe_id_b": str(probe_id_b),
                "probe_seq_full_a": str(probe_seq_full_a or ""),
                "probe_seq_full_b": str(probe_seq_full_b or ""),
                "work_dir": str(local_work_dir),
                "error": repr(exc),
            },
        )
    finally:
        if not _keep_debug_artifacts(config):
            shutil.rmtree(local_work_dir, ignore_errors=True)
# [P0060b-r5b-3] end
