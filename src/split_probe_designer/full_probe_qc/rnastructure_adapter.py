from __future__ import annotations

import hashlib
import json
import math
import os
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


# [P0060b-r5b-2] begin
_EFN2_FINITE_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_EFN2_SIMPLE_RECORD_RE = re.compile(
    rf"^Structure:\s*(?P<structure>\d+)\s+Energy\s*=\s*(?P<energy>{_EFN2_FINITE_NUMBER})$"
)


def _normalize_sequence(sequence: str) -> str:
    normalized = "".join(str(sequence or "").split()).upper()
    if not normalized:
        raise ValueError("probe sequence is empty")
    return normalized


def _temperature_kelvin(config: FullProbeQcConfig) -> float:
    temperature_c = float(config.get("temperature_c", 37.0))
    return round(temperature_c + 273.15, 2)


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
                f"RNAstructure resolver failed for {executable_name}: {exc}"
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
        f"RNAstructure executable was not found. executable={executable_name}; PATH fallbacks={joined}"
    )


def _datapath_identity(config: FullProbeQcConfig, fold_executable: str) -> dict:
    configured = str(config.get("datapath") or "").strip()
    environment = str(os.environ.get("DATAPATH") or "").strip()
    explicit = configured or environment
    if explicit:
        candidate = Path(explicit).expanduser()
        if not candidate.is_dir():
            raise RuntimeError(
                f"configured RNAstructure DATAPATH is missing or is not a directory: {candidate}"
            )
        datapath = candidate.resolve()
    else:
        candidate = Path(fold_executable).resolve().parent.parent / "data_tables"
        if not candidate.is_dir():
            raise RuntimeError("RNAstructure DATAPATH is missing or is not a directory")
        datapath = candidate.resolve()
    files = sorted(path for path in datapath.iterdir() if path.is_file())
    required = ("dna.specification.dat", "dna.stack.dg", "dna.loop.dg", "dna.miscloop.dg")
    by_name = {path.name: path for path in files}
    missing = [name for name in required if name not in by_name]
    if missing:
        raise RuntimeError(f"RNAstructure DATAPATH is missing DNA parameters: {missing}")
    records = []
    for path in files:
        data = path.read_bytes()
        records.append([path.name, hashlib.sha256(data).hexdigest(), len(data)])
    digest = hashlib.sha256(
        json.dumps(records, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()
    return {"path": str(datapath), "sha256": digest, "file_count": len(records), "files": records}


def resolve_execution_environment(config: FullProbeQcConfig) -> dict:
    fold = _resolve_executable("Fold", config, "Fold-smp", "Fold")
    efn2 = _resolve_executable("efn2", config, "efn2-smp", "efn2")
    if Path(fold).resolve() == Path("/usr/bin/Fold"):
        raise RuntimeError("/usr/bin/Fold is the macOS text-folding utility, not RNAstructure")
    for label, executable in (("Fold", fold), ("efn2", efn2)):
        path = Path(executable)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise RuntimeError(f"RNAstructure {label} is not an executable file: {path}")
    return {"Fold": fold, "efn2": efn2, "DATAPATH": _datapath_identity(config, fold)}
# [P0060b-r5b-4b] end


def _prepare_work_dir(work_dir: Path, kind: str, tag: str) -> Path:
    safe_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag or "probe")).strip("._") or "probe"
    root = Path(work_dir) / "rnastructure" / kind / f"{safe_tag}_{uuid.uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _write_fasta(path: Path, title: str, sequence: str) -> None:
    path.write_text(f">{title}\n{sequence}\n", encoding="utf-8")


def _run_command(
    args: list[str], *, cwd: Path, config: FullProbeQcConfig,
    datapath: str, generated_files: tuple[Path, ...] = (),
) -> subprocess.CompletedProcess[str]:
    timeout = float(config.get("timeout_seconds", 60))
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout_seconds must be finite and positive")
    environment = dict(os.environ)
    environment["DATAPATH"] = datapath
    completed = run_recorded(
        args,
        cwd=str(cwd),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        _capture_output_files=generated_files,
        _record_environment={"DATAPATH": datapath},
    )
    if completed.returncode != 0:
        stderr = str(completed.stderr or "").strip()
        stdout = str(completed.stdout or "").strip()
        message = stderr or stdout or f"exit_code={completed.returncode}"
        raise RuntimeError(f"command failed: {' '.join(args)} :: {message}")
    return completed


def _parse_efn2_energy_text(text: str) -> float:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("RNAstructure energy output is empty")
    if len(lines) != 1:
        raise RuntimeError("RNAstructure energy output must contain exactly one structure record")
    match = _EFN2_SIMPLE_RECORD_RE.fullmatch(lines[0])
    if match is None:
        raise RuntimeError("RNAstructure energy output is not a valid efn2 simple-list record")
    if int(match.group("structure")) != 1:
        raise RuntimeError("RNAstructure energy output has an unsupported structure index")
    energy = float(match.group("energy"))
    if not math.isfinite(energy):
        raise RuntimeError("RNAstructure efn2 energy is nonfinite")
    return energy


def _parse_energy_file(path: Path) -> float:
    if not path.exists():
        raise RuntimeError(f"RNAstructure energy file was not created: {path}")
    try:
        return _parse_efn2_energy_text(path.read_text(encoding="utf-8"))
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}: {path}") from exc



def _parse_ct(ct_path: Path, expected_sequence: str) -> tuple[str, float | None]:
    if not ct_path.exists():
        raise RuntimeError(f"RNAstructure CT file was not created: {ct_path}")
    lines = [line.strip() for line in ct_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"RNAstructure CT file is empty: {ct_path}")

    header_parts = lines[0].split()
    try:
        length = int(header_parts[0])
    except Exception as exc:
        raise RuntimeError(f"could not parse RNAstructure CT header length: {lines[0]!r}") from exc

    if len(lines) < length + 1:
        raise RuntimeError(f"RNAstructure CT file has fewer rows than expected: {ct_path}")

    if length != len(expected_sequence):
        raise RuntimeError("RNAstructure CT length differs from input sequence")
    energy_match = re.search(r"ENERGY\s*=\s*([-+]?\d+(?:\.\d+)?)", lines[0], re.IGNORECASE)
    header_energy = float(energy_match.group(1)) if energy_match is not None else None
    if header_energy is not None and not math.isfinite(header_energy):
        raise RuntimeError("RNAstructure CT MFE is nonfinite")
    dot = ["."] * length
    pairs: dict[int, int] = {}
    observed = []
    for expected_idx, row in enumerate(lines[1 : length + 1], 1):
        parts = row.split()
        if len(parts) < 6:
            raise RuntimeError(f"RNAstructure CT row is malformed: {row!r}")
        try:
            idx = int(parts[0])
            pair = int(parts[4])
        except Exception as exc:
            raise RuntimeError(f"RNAstructure CT row is malformed: {row!r}") from exc
        if idx != expected_idx or not 0 <= pair <= length:
            raise RuntimeError("RNAstructure CT indices are invalid")
        observed.append(parts[1].upper())
        pairs[idx] = pair
        if pair > 0:
            dot[idx - 1] = "(" if idx < pair else ")"
    if "".join(observed).replace("U", "T") != expected_sequence.replace("U", "T"):
        raise RuntimeError("RNAstructure CT sequence differs from input sequence")
    if any(pair and pairs.get(pair) != idx for idx, pair in pairs.items()):
        raise RuntimeError("RNAstructure CT pairing is asymmetric")
    return "".join(dot), header_energy


def _ct_to_dot_bracket(ct_path: Path) -> str:
    lines = [line.strip() for line in ct_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sequence = "".join(row.split()[1] for row in lines[1 : int(lines[0].split()[0]) + 1])
    return _parse_ct(ct_path, sequence)[0]


def _structure_metrics_from_dot_bracket(dot_bracket: str) -> dict[str, float | int]:
    structure = str(dot_bracket or "").strip()
    if not structure:
        return {
            "paired_count": 0,
            "unpaired_count": 0,
            "paired_fraction": 0.0,
            "max_stem_bp": 0,
            "max_loop_nt": 0,
        }

    length = len(structure)
    paired_count = sum(1 for ch in structure if ch in "()")
    unpaired_count = sum(1 for ch in structure if ch == ".")
    paired_fraction = (paired_count / float(length)) if length > 0 else 0.0

    max_stem_bp = 0
    current_stem = 0
    for ch in structure:
        if ch in "()":
            current_stem += 1
            if current_stem > max_stem_bp:
                max_stem_bp = current_stem
        else:
            current_stem = 0

    max_loop_nt = 0
    current_loop = 0
    for ch in structure:
        if ch == ".":
            current_loop += 1
            if current_loop > max_loop_nt:
                max_loop_nt = current_loop
        else:
            current_loop = 0

    return {
        "paired_count": paired_count,
        "unpaired_count": unpaired_count,
        "paired_fraction": round(paired_fraction, 6),
        "max_stem_bp": max_stem_bp,
        "max_loop_nt": max_loop_nt,
    }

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
        f"RNAstructure single-strand MFE={energy_kcal_mol:.2f} kcal/mol "
        f"(score={score_raw:.2f}, alert={alert_level})."
    )


def _pairwise_summary(score_raw: float, energy_kcal_mol: float, alert_level: str) -> str:
    return (
        f"RNAstructure pairwise MFE={energy_kcal_mol:.2f} kcal/mol "
        f"(score={score_raw:.2f}, alert={alert_level})."
    )


def evaluate_single_impl(
    *,
    probe_id: str,
    probe_seq_full: str,
    work_dir: Path,
    config: FullProbeQcConfig,
) -> FullProbeSingleResult:
    engine = "rnastructure"
    local_work_dir = _prepare_work_dir(Path(work_dir), "single", probe_id)
    seq_path = local_work_dir / "single.fasta"
    ct_path = local_work_dir / "single.ct"
    energy_path = local_work_dir / "single.energy.txt"

    try:
        sequence = _normalize_sequence(probe_seq_full)
        temperature_kelvin = _temperature_kelvin(config)
        environment = resolve_execution_environment(config)
        fold_exe = environment["Fold"]
        efn2_exe = environment["efn2"]
        datapath = environment["DATAPATH"]

        _write_fasta(seq_path, probe_id, sequence)
        fold_cmd = [
            fold_exe,
            str(seq_path),
            str(ct_path),
            "--DNA",
            "--MFE",
            "--temperature",
            f"{temperature_kelvin:.2f}",
        ]
        efn2_cmd = [
            efn2_exe,
            str(ct_path),
            str(energy_path),
            "--DNA",
            "--simple",
            "--temperature",
            f"{temperature_kelvin:.2f}",
            "--ne",
        ]

        fold_completed = _run_command(
            fold_cmd, cwd=local_work_dir, config=config, datapath=datapath["path"],
            generated_files=(ct_path,),
        )
        efn2_completed = _run_command(
            efn2_cmd, cwd=local_work_dir, config=config, datapath=datapath["path"],
            generated_files=(energy_path,),
        )
        structure_dot_bracket, header_energy = _parse_ct(ct_path, sequence)
        structure_metrics = _structure_metrics_from_dot_bracket(structure_dot_bracket)
        energy_kcal_mol = _parse_energy_file(energy_path)
        if not math.isfinite(energy_kcal_mol):
            raise RuntimeError("RNAstructure efn2 energy is nonfinite")
        # efn2 --simple is the authoritative free-energy calculation for the
        # concrete CT structure emitted by Fold. Fold's CT header is retained
        # as a separate prediction-time diagnostic: RNAstructure 6.6 can
        # legitimately report it 0.1-0.2 kcal/mol away from efn2 even with
        # identical DNA, temperature, DATAPATH, and multibranch-loop mode.
        energy_delta = (
            round(energy_kcal_mol - header_energy, 4)
            if header_energy is not None else None
        )
        ct_bytes = ct_path.read_bytes()
        energy_bytes = energy_path.read_bytes()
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
                "authoritative_energy_source": "efn2_simple_ct_recalculation",
                "fold_header_energy_kcal_mol": header_energy,
                "efn2_energy_kcal_mol": energy_kcal_mol,
                "fold_efn2_delta_kcal_mol": energy_delta,
                "structure_dot_bracket": structure_dot_bracket,
                "temperature_kelvin": temperature_kelvin,
                "fold_executable": fold_exe,
                "efn2_executable": efn2_exe,
                "datapath": datapath,
                "ct_sha256": hashlib.sha256(ct_bytes).hexdigest(),
                "energy_sha256": hashlib.sha256(energy_bytes).hexdigest(),
                "ct_text": ct_bytes.decode("utf-8"),
                "energy_text": energy_bytes.decode("utf-8"),
                "fold_stdout": str(fold_completed.stdout or ""),
                "fold_stderr": str(fold_completed.stderr or ""),
                "efn2_stdout": str(efn2_completed.stdout or ""),
                "efn2_stderr": str(efn2_completed.stderr or ""),
                "work_dir": str(local_work_dir),
                "seq_path": str(seq_path),
                "ct_path": str(ct_path),
                "energy_path": str(energy_path),
            },
        }
    except Exception as exc:
        return build_single_error_result(
            probe_id=str(probe_id),
            engine=engine,
            summary=f"RNAstructure single evaluation failed: {exc}",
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
    engine = "rnastructure"
    local_work_dir = _prepare_work_dir(
        Path(work_dir),
        "pairwise",
        f"{probe_id_a}__{probe_id_b}",
    )
    seq_a_path = local_work_dir / "pair_a.fasta"
    seq_b_path = local_work_dir / "pair_b.fasta"
    ct_path = local_work_dir / "pair.ct"
    energy_path = local_work_dir / "pair.energy.txt"

    try:
        seq_a = _normalize_sequence(probe_seq_full_a)
        seq_b = _normalize_sequence(probe_seq_full_b)
        temperature_kelvin = _temperature_kelvin(config)
        bifold_exe = _resolve_executable("bifold", config, "bifold-smp", "bifold")
        efn2_exe = _resolve_executable("efn2", config, "efn2-smp", "efn2")
        datapath = _datapath_identity(config, bifold_exe)

        _write_fasta(seq_a_path, probe_id_a, seq_a)
        _write_fasta(seq_b_path, probe_id_b, seq_b)
        bifold_cmd = [
            bifold_exe,
            str(seq_a_path),
            str(seq_b_path),
            str(ct_path),
            "--DNA",
            "--temperature",
            f"{temperature_kelvin:.2f}",
        ]
        efn2_cmd = [
            efn2_exe,
            str(ct_path),
            str(energy_path),
            "--DNA",
            "--simple",
            "--temperature",
            f"{temperature_kelvin:.2f}",
            "--ne",
        ]

        bifold_completed = _run_command(
            bifold_cmd, cwd=local_work_dir, config=config, datapath=datapath["path"],
            generated_files=(ct_path,),
        )
        efn2_completed = _run_command(
            efn2_cmd, cwd=local_work_dir, config=config, datapath=datapath["path"],
            generated_files=(energy_path,),
        )
        energy_kcal_mol = _parse_energy_file(energy_path)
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
                "temperature_kelvin": temperature_kelvin,
                "bifold_executable": bifold_exe,
                "efn2_executable": efn2_exe,
                "datapath": datapath,
                "bifold_stdout": str(bifold_completed.stdout or ""),
                "bifold_stderr": str(bifold_completed.stderr or ""),
                "efn2_stdout": str(efn2_completed.stdout or ""),
                "efn2_stderr": str(efn2_completed.stderr or ""),
                "work_dir": str(local_work_dir),
                "seq_a_path": str(seq_a_path),
                "seq_b_path": str(seq_b_path),
                "ct_path": str(ct_path),
                "energy_path": str(energy_path),
            },
        }
    except Exception as exc:
        return build_pairwise_error_result(
            probe_id_a=str(probe_id_a),
            probe_id_b=str(probe_id_b),
            engine=engine,
            summary=f"RNAstructure pairwise evaluation failed: {exc}",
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
# [P0060b-r5b-2] end
