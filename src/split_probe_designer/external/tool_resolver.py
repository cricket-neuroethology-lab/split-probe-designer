from __future__ import annotations

# [P0011] begin
import json
import os
import shlex
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Sequence

from split_probe_designer.db.asset_db import get_external_tool_definitions
from split_probe_designer.external.process_utils import run_command


# No slots=True: see the comment in process_utils.py -- this module is
# on scripts/audit_runtime_environment.py's bootstrap-python import path.
@dataclass
class ToolTestResult:
    tool_name: str
    available: bool
    resolved_path: str
    version: str
    status: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


TOOL_NAMES = (
    "primer3_python",
    "bowtie2",
    "bowtie2-build",
    "blastn",
    "makeblastdb",
    "RNAfold",
    "RNAduplex",
)

RNA_LOGICAL_TOOL_NAMES = (
    "rnastructure",
)

VERSION_ARGS = {
    "bowtie2": "--version",
    "bowtie2-build": "--version",
    "blastn": "-version",
    "makeblastdb": "-version",
    "RNAfold": "--version",
    "RNAduplex": "--version",
}


def _trim_message(text: str, limit: int = 240) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."


def _extract_first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _format_command(args: Sequence[str]) -> str:
    return " ".join(shlex.quote(str(arg)) for arg in args)


def _tool_result(
    tool_name: str,
    *,
    available: bool,
    resolved_path: str = "",
    version: str = "",
    status: str = "",
    message: str = "",
) -> ToolTestResult:
    return ToolTestResult(
        tool_name=tool_name,
        available=available,
        resolved_path=resolved_path,
        version=version,
        status=status,
        message=message,
    )


# [P0011c] begin
def find_conda_candidates() -> List[Path]:
    candidates: List[Path] = []

    # CONDA_EXE is set by conda itself (activate scripts, or inherited from
    # a parent shell) and is authoritative when present -- checked before
    # PATH since it can point at the right conda even when PATH doesn't
    # (e.g. a launcher invoked outside an interactive/activated shell that
    # still inherited this one env var). [P324O-4]
    conda_exe_env = os.environ.get("CONDA_EXE", "").strip()
    if conda_exe_env:
        candidates.append(Path(conda_exe_env).expanduser().resolve())

    which_path = shutil.which("conda")
    if which_path:
        candidates.append(Path(which_path).expanduser().resolve())

    home = Path.home()
    typical_paths = [
        home / "anaconda3" / "bin" / "conda",
        home / "anaconda3" / "condabin" / "conda",
        home / "miniconda3" / "bin" / "conda",
        home / "mambaforge" / "bin" / "conda",
        home / "miniforge3" / "bin" / "conda",
        Path("/opt/conda/bin/conda"),
        # System-wide (multi-user) install roots, distinct from the
        # per-user ~/anaconda3 and the miniforge-style /opt/conda above.
        # Not covered by PATH under a Finder-launched process (no shell
        # rc file sourced), only under an interactive shell -- found
        # missing during P323R-15 real Finder-launch testing.
        Path("/opt/anaconda3/bin/conda"),
        Path("/opt/anaconda3/condabin/conda"),
        Path("/opt/miniconda3/bin/conda"),
        Path("/opt/miniconda3/condabin/conda"),
    ]
    candidates.extend(path.expanduser().resolve() for path in typical_paths)

    unique_candidates: List[Path] = []
    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique_candidates.append(candidate)
    return unique_candidates


def validate_conda_executable(path: str | Path) -> tuple[bool, str]:
    candidate = Path(path).expanduser().resolve()
    if not candidate.exists():
        return False, f"Conda executable not found: {candidate}"
    if not candidate.is_file():
        return False, f"Conda path is not a file: {candidate}"

    try:
        # A cold Finder/LaunchServices start can spend more than the generic
        # 20-second subprocess default initializing Conda on macOS. Keep this
        # bounded, but allow enough time to distinguish a slow valid executable
        # from an unusable candidate before continuing discovery.
        result = run_command(
            [str(candidate), "--version"],
            timeout_sec=30,
            env={"PYTHONNOUSERSITE": "1", "CONDA_NO_PLUGINS": "true"},
        )
    except Exception as exc:  # noqa: BLE001
        return False, _trim_message(str(exc))

    if result.returncode != 0:
        return False, _trim_message(result.combined_output or "conda --version failed.")

    return True, _extract_first_line(result.combined_output)


def find_conda_executable() -> tuple[str, str]:
    for candidate in find_conda_candidates():
        ok, message = validate_conda_executable(candidate)
        if ok:
            return str(candidate), message
    return "", "Conda executable could not be auto-detected."
# [P0011c] end


def _resolve_conda_executable(config: dict) -> str:
    explicit = str(config.get("conda_executable_path", "") or "").strip()
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        return str(candidate)
    found, _message = find_conda_executable()
    return found


def _resolve_env_python(config: dict) -> str:
    explicit = str(config.get("env_python_path", "") or "").strip()
    if explicit:
        return str(Path(explicit).expanduser().resolve())
    return ""


def _resolve_executable_via_conda(executable_name: str, config: dict) -> str:
    conda_exe = _resolve_conda_executable(config)
    env_name = str(config.get("conda_env_name", "") or "").strip()
    env_python = _resolve_env_python(config)

    command = ["python", "-c", f"import shutil; print(shutil.which({executable_name!r}) or '')"]
    if env_python:
        outcome = run_command([env_python, "-c", f"import shutil; print(shutil.which({executable_name!r}) or '')"], timeout_sec=20)
    else:
        if not conda_exe or not env_name:
            return ""
        outcome = run_command([conda_exe, "run", "-n", env_name, *command], timeout_sec=20)
    if outcome.returncode != 0:
        return ""
    return outcome.stdout.strip().splitlines()[-1].strip() if outcome.stdout.strip() else ""


def resolve_viennarna_conda_paths(config: dict) -> dict[str, str]:
    return {
        "RNAfold": _resolve_executable_via_conda("RNAfold", config),
        "RNAduplex": _resolve_executable_via_conda("RNAduplex", config),
    }


def resolve_rnastructure_dir_paths(executable_dir: str) -> dict[str, str]:
    base = Path(str(executable_dir or "").strip()).expanduser()
    if not str(executable_dir or "").strip():
        return {"Fold": "", "efn2": "", "bifold": ""}
    candidates = {}
    for name in ("Fold", "efn2", "bifold"):
        candidate = (base / name).resolve()
        candidates[name] = str(candidate) if candidate.exists() else ""
    return candidates


# [P0028b] begin
def _run_conda(args: list[str], config: dict):
    conda_exe = _resolve_conda_executable(config)
    env_name = str(config.get("conda_env_name", "") or "").strip()
    if not conda_exe:
        raise FileNotFoundError("Conda executable not found.")
    if not env_name:
        raise ValueError("Conda environment name is empty.")

    return run_command(
        [conda_exe, "run", "-n", env_name] + args,
        env={"PYTHONNOUSERSITE": "1"},
    )


# [P0028d] begin
def _resolve_conda_tool_path(tool_name: str, config: dict) -> str:
    conda_exe = _resolve_conda_executable(config)
    env_name = str(config.get("conda_env_name", "") or "").strip()
    env_python = _resolve_env_python(config)
    if not conda_exe:
        raise FileNotFoundError("Conda executable not found.")
    if not env_name:
        raise ValueError("Conda environment name is empty.")

    code = (
        "import shutil, sys; "
        f"p = shutil.which({tool_name!r}); "
        "print(p or ''); "
        "sys.exit(0 if p else 2)"
    )
    probe_command = (
        [env_python, "-s", "-c", code]
        if env_python
        else [conda_exe, "run", "-n", env_name, "python", "-s", "-c", code]
    )
    probe_env = {"PYTHONNOUSERSITE": "1"}
    if env_python:
        env_bin = str(Path(env_python).parent)
        probe_env["PATH"] = env_bin + os.pathsep + os.environ.get("PATH", "")
    result = run_command(
        probe_command,
        env=probe_env,
    )
    if result.returncode != 0:
        raise FileNotFoundError(
            _trim_message(
                f"Could not resolve {tool_name} inside conda env. "
                f"probe={_format_command(probe_command)} ; rc={result.returncode} ; "
                f"{_extract_first_line(result.combined_output or 'tool path resolution failed')}"
            )
        )

    resolved_path = _extract_first_line(result.combined_output)
    if not resolved_path:
        raise FileNotFoundError(f"Could not resolve {tool_name} inside conda env.")
    return resolved_path
# [P0028d] end


def _detect_explicit_path(tool_name: str, executable: str | None) -> ToolTestResult:
    raw_path = str(executable or "").strip()
    if not raw_path:
        return _tool_result(
            tool_name,
            available=False,
            status="missing",
            message="Executable path is empty.",
        )
    candidate = Path(raw_path).expanduser().resolve()
    if not candidate.exists():
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=str(candidate),
            status="missing",
            message=f"Executable not found: {candidate}",
        )
    if not candidate.is_file():
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=str(candidate),
            status="failed",
            message=f"Path is not a file: {candidate}",
        )
    if not os.access(candidate, os.X_OK):
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=str(candidate),
            status="failed",
            message=f"Permission denied or file is not executable: {candidate}",
        )
    return _tool_result(
        tool_name,
        available=True,
        resolved_path=str(candidate),
        status="detected",
        message=f"Executable detected; run Test All to validate it: {candidate}",
    )


def prepare_conda_detection_config(config: dict) -> tuple[dict, str]:
    """Return a temporary effective config without rewriting the user's form.

    A non-empty explicit Conda path is authoritative, including when invalid.
    An empty path may use supported discovery, but the discovered path remains
    an effective value until the user explicitly enters and saves one.
    """
    effective = dict(config)
    explicit = str(effective.get("conda_executable_path", "") or "").strip()
    if explicit:
        ok, message = validate_conda_executable(explicit)
        if ok:
            effective["conda_executable_path"] = str(Path(explicit).expanduser().resolve())
            return effective, f"Using the current Conda executable field: {message}"
        return effective, message

    detected, message = find_conda_executable()
    if detected:
        effective["conda_executable_path"] = detected
        return effective, (
            f"Using auto-detected Conda for this detection only: {detected} ({message}). "
            "The Conda Executable field remains empty until explicitly saved."
        )
    return effective, message


def detect_tools_conda_env(config: dict) -> tuple[Dict[str, ToolTestResult], str]:
    """Resolve candidate paths from current Conda form values without version tests."""
    effective, conda_message = prepare_conda_detection_config(config)
    results: Dict[str, ToolTestResult] = {}
    env_python = _resolve_env_python(effective)
    env_name = str(effective.get("conda_env_name", "") or "").strip()

    if env_python:
        results["primer3_python"] = _detect_explicit_path("primer3_python", env_python)
    else:
        try:
            resolved_python = _resolve_conda_tool_path("python", effective)
            results["primer3_python"] = _tool_result(
                "primer3_python",
                available=True,
                resolved_path=resolved_python,
                status="detected",
                message="Environment Python detected; run Test All to validate primer3-py.",
            )
        except Exception as exc:  # noqa: BLE001
            detail = str(exc) or ("Conda environment name is empty." if not env_name else conda_message)
            results["primer3_python"] = _tool_result(
                "primer3_python",
                available=False,
                status="failed",
                message=_trim_message(detail),
            )

    for tool_name in TOOL_NAMES[1:]:
        try:
            resolved_path = _resolve_conda_tool_path(tool_name, effective)
            results[tool_name] = _tool_result(
                tool_name,
                available=True,
                resolved_path=resolved_path,
                status="detected",
                message="Executable detected in the selected environment; run Test All to validate it.",
            )
        except Exception as exc:  # noqa: BLE001
            results[tool_name] = _tool_result(
                tool_name,
                available=False,
                status="failed",
                message=_trim_message(str(exc) or conda_message),
            )
    return results, conda_message


def detect_tools_explicit_paths(tool_configs: dict) -> Dict[str, ToolTestResult]:
    """Inspect only user-selected paths; never search for replacements."""
    return {
        tool_name: _detect_explicit_path(
            tool_name,
            str(tool_configs.get(tool_name, {}).get("executable_path", "") or ""),
        )
        for tool_name in TOOL_NAMES
    }


def detect_rna_tools(tool_configs: dict) -> dict[str, dict[str, ToolTestResult]]:
    """Resolve RNAstructure path presence independently from Conda detection."""
    definitions = get_external_tool_definitions()
    results: dict[str, dict[str, ToolTestResult]] = {}
    for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
        logical_tool = dict(tool_configs.get(logical_tool_id) or {})
        configured_paths = dict(logical_tool.get("executable_paths") or {})
        executable_results: dict[str, ToolTestResult] = {}
        for executable_id, executable_spec in dict(
            definitions.get(logical_tool_id, {}).get("executables") or {}
        ).items():
            executable_name = str(executable_spec.get("executable_name") or executable_id)
            executable_results[executable_id] = _detect_explicit_path(
                executable_name,
                str(configured_paths.get(executable_id) or ""),
            )
        results[logical_tool_id] = executable_results
    return results


def _failure_message_from_probe(
    *,
    probe_command: Sequence[str],
    combined_output: str,
    returncode: int,
    fallback: str,
) -> str:
    first_line = _extract_first_line(combined_output or fallback)
    return _trim_message(
        f"probe={_format_command(probe_command)} ; rc={returncode} ; {first_line}"
    )


def _success_message_from_probe(
    *,
    probe_command: Sequence[str],
    message: str,
) -> str:
    return _trim_message(f"{message} probe={_format_command(probe_command)}")
# [P0028b] end


def _test_python_with_primer3(executable: str | None, *, config: dict, via_conda: bool) -> ToolTestResult:
    code = (
        "import importlib.metadata as m; "
        "import sys; "
        "import primer3; "
        "print(m.version('primer3-py')); "
        "print(sys.executable); "
        "print(primer3.__file__)"
    )
    try:
        if via_conda:
            env_python = _resolve_env_python(config)
            if env_python:
                probe_command = [env_python, "-s", "-c", code]
                result = run_command(
                    probe_command,
                    env={"PYTHONNOUSERSITE": "1"},
                )
                resolved_path = env_python
            else:
                probe_command = [
                    _resolve_conda_executable(config),
                    "run",
                    "-n",
                    str(config.get("conda_env_name", "") or "").strip(),
                    "python",
                    "-s",
                    "-c",
                    code,
                ]
                result = _run_conda(["python", "-s", "-c", code], config)
                resolved_path = "conda run python"
        else:
            if not executable:
                return _tool_result(
                    "primer3_python",
                    available=False,
                    status="missing",
                    message="Python executable path is empty.",
                )
            probe_command = [executable, "-s", "-c", code]
            result = run_command(
                probe_command,
                env={"PYTHONNOUSERSITE": "1"},
            )
            resolved_path = executable
    except Exception as exc:  # noqa: BLE001
        return _tool_result(
            "primer3_python",
            available=False,
            resolved_path=executable or "",
            status="failed",
            message=_trim_message(str(exc)),
        )

    combined = result.combined_output
    if result.returncode != 0:
        return _tool_result(
            "primer3_python",
            available=False,
            resolved_path=resolved_path,
            status="probe_failed",
            message=_failure_message_from_probe(
                probe_command=probe_command,
                combined_output=combined,
                returncode=result.returncode,
                fallback="primer3 import test failed.",
            ),
        )

    lines = [line.strip() for line in combined.splitlines() if line.strip()]
    version = lines[0] if lines else ""
    python_path = lines[1] if len(lines) > 1 else ""
    module_path = lines[2] if len(lines) > 2 else ""
    message = " ; ".join(
        part
        for part in (
            f"python={python_path}" if python_path else "",
            f"module={module_path}" if module_path else "",
        )
        if part
    )
    if not message:
        message = "primer3 import OK"

    return _tool_result(
        "primer3_python",
        available=True,
        resolved_path=resolved_path,
        version=version,
        status="success",
        message=_success_message_from_probe(
            probe_command=probe_command,
            message=message,
        ),
    )


def _test_versioned_executable(tool_name: str, executable: str | None, *, config: dict, via_conda: bool) -> ToolTestResult:
    version_arg = VERSION_ARGS.get(tool_name, "--version")
    try:
        if via_conda:
            resolved_path = _resolve_conda_tool_path(tool_name, config)
            probe_command = [resolved_path, version_arg]
            result = run_command(probe_command, env={"PYTHONNOUSERSITE": "1"})
        else:
            if not executable:
                return _tool_result(
                    tool_name,
                    available=False,
                    status="missing",
                    message="Executable path is empty.",
                )
            probe_command = [executable, version_arg]
            result = run_command(probe_command)
            resolved_path = executable
    except Exception as exc:  # noqa: BLE001
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=executable or "",
            status="failed",
            message=_trim_message(str(exc)),
        )

    combined = result.combined_output
    if result.returncode != 0:
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=resolved_path,
            status="probe_failed",
            message=_failure_message_from_probe(
                probe_command=probe_command,
                combined_output=combined,
                returncode=result.returncode,
                fallback="Version command failed.",
            ),
        )

    version = _extract_first_line(combined)
    return _tool_result(
        tool_name,
        available=True,
        resolved_path=resolved_path,
        version=version,
        status="success",
        message=_success_message_from_probe(
            probe_command=probe_command,
            message="Version command succeeded.",
        ),
    )


def _test_path_only_executable(tool_name: str, executable: str | None) -> ToolTestResult:
    if not executable:
        return _tool_result(
            tool_name,
            available=False,
            status="missing",
            message="Executable path is empty.",
        )
    candidate = Path(executable).expanduser().resolve()
    if not candidate.exists():
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=str(candidate),
            status="missing",
            message=f"Executable not found: {candidate}",
        )
    if not candidate.is_file():
        return _tool_result(
            tool_name,
            available=False,
            resolved_path=str(candidate),
            status="failed",
            message=f"Path is not a file: {candidate}",
        )
    return _tool_result(
        tool_name,
        available=True,
        resolved_path=str(candidate),
        version="",
        status="success",
        message=f"Path exists: {candidate}",
    )


def test_tools_conda_env(config: dict) -> Dict[str, ToolTestResult]:
    results: Dict[str, ToolTestResult] = {}

    conda_exe = _resolve_conda_executable(config)
    env_name = str(config.get("conda_env_name", "") or "").strip()
    env_python = _resolve_env_python(config)

    if not conda_exe and not env_python:
        failed = _tool_result(
            "primer3_python",
            available=False,
            status="missing",
            message="Conda executable not found and env Python path is empty.",
        )
        results["primer3_python"] = failed
        for tool_name in TOOL_NAMES[1:]:
            results[tool_name] = _tool_result(
                tool_name,
                available=False,
                status="missing",
                message="Conda executable not found.",
            )
        return results

    if not env_name and not env_python:
        results["primer3_python"] = _tool_result(
            "primer3_python",
            available=False,
            status="failed",
            message="Conda environment name is empty.",
        )
        for tool_name in TOOL_NAMES[1:]:
            results[tool_name] = _tool_result(
                tool_name,
                available=False,
                status="failed",
                message="Conda environment name is empty.",
            )
        return results

    results["primer3_python"] = _test_python_with_primer3(env_python or conda_exe, config=config, via_conda=True)
    for tool_name in TOOL_NAMES[1:]:
        results[tool_name] = _test_versioned_executable(tool_name, conda_exe, config=config, via_conda=True)

    return results


def test_tools_explicit_paths(config: dict, tool_configs: dict) -> Dict[str, ToolTestResult]:
    results: Dict[str, ToolTestResult] = {}

    primer3_python = str(tool_configs.get("primer3_python", {}).get("executable_path", "") or "").strip()
    results["primer3_python"] = _test_python_with_primer3(primer3_python, config=config, via_conda=False)

    for tool_name in TOOL_NAMES[1:]:
        executable = str(tool_configs.get(tool_name, {}).get("executable_path", "") or "").strip()
        results[tool_name] = _test_versioned_executable(tool_name, executable, config=config, via_conda=False)

    return results


# [P0060b-r5b-4a-rev] begin
def _coerce_rna_mode(raw_mode: str, allowed_modes: Sequence[str], default_mode: str) -> str:
    mode = str(raw_mode or "").strip()
    if mode == "explicit_paths":
        mode = "external_path"
    if mode in allowed_modes:
        return mode
    return default_mode



def test_rna_tools(environment: dict, tool_configs: dict) -> dict[str, dict[str, ToolTestResult]]:
    definitions = get_external_tool_definitions()
    results: dict[str, dict[str, ToolTestResult]] = {}

    for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
        logical_tool = dict(tool_configs.get(logical_tool_id) or {})
        spec = dict(definitions.get(logical_tool_id) or {})
        allowed_modes = list(spec.get("allowed_modes") or [])
        default_mode = str(spec.get("default_mode") or (allowed_modes[0] if allowed_modes else ""))
        install_mode = _coerce_rna_mode(
            str(logical_tool.get("install_mode") or default_mode),
            allowed_modes,
            default_mode,
        )
        logical_results: dict[str, ToolTestResult] = {}
        logical_executables = dict(logical_tool.get("executables") or {})
        if not logical_executables:
            executable_paths = dict(logical_tool.get("executable_paths") or {})
            spec_executables = dict(spec.get("executables") or {})
            logical_executables = {
                executable_id: {
                    "executable_name": str(
                        (spec_executables.get(executable_id) or {}).get("executable_name")
                        or executable_id
                    ),
                    "executable_path": str(executable_paths.get(executable_id) or ""),
                }
                for executable_id in spec_executables.keys()
                if executable_id in executable_paths and executable_id != "__executable_dir__"
            }
        environment_for_tool = dict(environment)
        conda_env_name = str(logical_tool.get("conda_env_name") or "").strip()
        if conda_env_name:
            environment_for_tool["conda_env_name"] = conda_env_name

        resolved_conda_paths: dict[str, str] = {}
        if logical_tool_id == "viennarna" and install_mode == "conda_env":
            resolved_conda_paths = resolve_viennarna_conda_paths(environment_for_tool)

        for executable_id, executable_info in logical_executables.items():
            executable_name = str(executable_info.get("executable_name") or executable_id)
            explicit_path = str(executable_info.get("executable_path") or "").strip()
            if install_mode == "conda_env":
                logical_results[executable_id] = _test_versioned_executable(
                    executable_name,
                    resolved_conda_paths.get(executable_name) or None,
                    config=environment_for_tool,
                    via_conda=False,
                )
            elif logical_tool_id == "rnastructure":
                logical_results[executable_id] = _test_path_only_executable(executable_name, explicit_path)
            else:
                logical_results[executable_id] = _test_versioned_executable(
                    executable_name,
                    explicit_path,
                    config=environment_for_tool,
                    via_conda=False,
                )
        results[logical_tool_id] = logical_results

    return results
# [P0060b-r5b-4a-rev] end


def summarize_test_results(results: Dict[str, ToolTestResult]) -> tuple[str, str]:
    total = len(results)
    passed = sum(1 for result in results.values() if result.available)
    failed = total - passed

    if failed == 0:
        return "success", f"All {total} external tool checks passed."
    if passed == 0:
        return "failed", f"All {total} external tool checks failed."
    return "warning", f"{passed}/{total} external tool checks passed; {failed} failed."


def results_to_json(results: Dict[str, ToolTestResult]) -> str:
    payload = {name: result.to_dict() for name, result in results.items()}
    return json.dumps(payload, ensure_ascii=False, indent=2)
# [P0011] end
