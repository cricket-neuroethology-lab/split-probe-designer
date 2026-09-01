"""[P322] Canonical conda runtime environment audit/repair-planning logic.

This module is the single source of truth for deciding whether the
`split-probe-designer` conda environment is usable by an OS-native
launcher, and for planning (not blindly executing) repairs. It is
intentionally pure Python / subprocess-based so it can be unit tested
without a real conda installation, and so shell wrapper scripts
(`scripts/audit_runtime_environment.py`, `scripts/ensure_runtime_environment.sh`)
stay thin.

Design constraints (see docs/installer_runtime_baseline_audit_P321.md):
- Conda *discovery* reuses split_probe_designer.external.tool_resolver
  (find_conda_candidates / validate_conda_executable / find_conda_executable)
  rather than re-implementing a second resolver.
- This module never deletes an existing conda environment.
- This module never downloads or installs conda/Miniconda/Anaconda itself.
- This module never silently changes a Python major/minor version.
- environment.yml is parsed with a small dependency-free parser (not
  PyYAML) -- pyyaml was removed from environment.yml in P322C precisely
  because nothing in this codebase actually needed it; adding it back
  just to read our own environment.yml would reintroduce that same
  unused-dependency problem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from split_probe_designer.external import tool_resolver
from split_probe_designer.external.process_utils import run_command

# [P322E] begin: environment status contract
STATUS_READY = "READY"
STATUS_REPAIR_REQUIRED = "REPAIR_REQUIRED"
STATUS_MISSING = "MISSING"
STATUS_INCOMPATIBLE = "INCOMPATIBLE"
STATUS_CONDA_NOT_FOUND = "CONDA_NOT_FOUND"

# Exit-code contract (documented for scripts/audit_runtime_environment.py
# and consumed by scripts/ensure_runtime_environment.sh):
#   0 READY             -- nothing to do
#   1 REPAIR_REQUIRED   -- env exists, compatible Python, some required
#                          package/tool missing; safe to target-repair
#   2 MISSING           -- named conda environment does not exist yet;
#                          safe to create from environment.yml
#   3 INCOMPATIBLE      -- env exists but is not safely auto-repairable
#                          (wrong Python major/minor, or broken beyond
#                          what a version probe could even read)
#   4 CONDA_NOT_FOUND   -- no conda executable could be discovered; stop,
#                          do not download/install conda
EXIT_CODES: dict[str, int] = {
    STATUS_READY: 0,
    STATUS_REPAIR_REQUIRED: 1,
    STATUS_MISSING: 2,
    STATUS_INCOMPATIBLE: 3,
    STATUS_CONDA_NOT_FOUND: 4,
}
# [P322E] end

CANONICAL_ENV_NAME = "split-probe-designer"
SUPPORTED_PYTHON_MINOR = (3, 11)

CHECK_STATUS_PASS = "PASS"
CHECK_STATUS_MISSING = "MISSING"
CHECK_STATUS_FAIL = "FAIL"
CHECK_STATUS_OPTIONAL_MISSING = "OPTIONAL_MISSING"

# [P322B] Required (GUI_REQUIRED / ANALYSIS_REQUIRED) check names --
# these, and only these, determine READY vs REPAIR_REQUIRED. RNASTRUCTURE
# is deliberately excluded (ANALYSIS_OPTIONAL); so, as of P326D, is
# OPENPYXL (see probe_openpyxl's own docstring for why P326C's original
# "required" classification was superseded: XLSX export is one of three
# output formats, not core application functionality, and CSV/TSV export
# -- idt_delimited.py -- needs no external package at all).
REQUIRED_CHECK_NAMES = ("PYQT5", "APP_IMPORT", "BOWTIE2", "BLAST", "PRIMER3", "RNAFOLD")

# [P322G] Conda package specs used for targeted repair. Kept in sync with
# environment.yml by test_p322_runtime_environment.py's contract-
# consistency test. APP_IMPORT is deliberately absent: it reflects
# whether the app's own source tree imports cleanly, not a conda
# package, so no repair package can fix it (see repair_packages()).
# [P326D] OPENPYXL is kept here even though it is no longer in
# REQUIRED_CHECK_NAMES (so repair_packages() never auto-includes it any
# more): the mapping itself is harmless, requires no new installer logic
# to retain, and stays available for a possible future feature-specific
# "install this to enable XLSX export" prompt (e.g. from a GUI format
# picker) without re-deriving the package name at that point. Its
# canonical declaration is requirements.txt (pip, referenced by
# environment.yml's own `pip: -r requirements.txt`), not environment.yml's
# conda dependencies list -- see
# EnvironmentYmlContractTests.test_repair_package_specs_are_consistent_with_declared_dependencies's
# own P326C comment for why that one entry's repair source and canonical
# declaration source deliberately differ.
CHECK_TO_CONDA_PACKAGES: dict[str, tuple[str, ...]] = {
    "PYQT5": ("pyqt=5.15",),
    "OPENPYXL": ("openpyxl",),
    "BOWTIE2": ("bowtie2=2.5.5",),
    "BLAST": ("blast",),
    "PRIMER3": ("primer3=2.6.1", "primer3-py=2.3.0"),
    "RNAFOLD": ("viennarna",),
}


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


# Neither dataclass below uses slots=True: this module is imported by
# scripts/audit_runtime_environment.py, which must run under whatever
# bootstrap python3 is found (e.g. macOS's system /usr/bin/python3, which
# can be older than 3.10 and lacks the dataclass slots= kwarg) before the
# conda env is confirmed to exist.
@dataclass
class CheckResult:
    name: str
    status: str
    detail: str = ""


@dataclass
class RuntimeAuditResult:
    env_status: str
    conda_executable: str
    conda_found: bool
    env_name: str
    env_exists: bool
    python_version: str
    checks: list[CheckResult] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES.get(self.env_status, 10)

    def check(self, name: str) -> CheckResult | None:
        for item in self.checks:
            if item.name == name:
                return item
        return None

    def to_lines(self) -> list[str]:
        # [P322F] Machine-readable KEY=VALUE contract.
        lines = [
            f"ENV_STATUS={self.env_status}",
            f"CONDA_EXECUTABLE={self.conda_executable or '(not found)'}",
            f"ENVIRONMENT={self.env_name}",
            f"PYTHON_VERSION={self.python_version or '(unknown)'}",
        ]
        for item in self.checks:
            lines.append(f"{item.name}={item.status}")
        return lines

    def to_text(self) -> str:
        lines = list(self.to_lines())
        detail_lines = [f"  # {item.name}: {item.detail}" for item in self.checks if item.detail]
        if detail_lines:
            lines.append("")
            lines.extend(detail_lines)
        if self.messages:
            lines.append("")
            lines.extend(self.messages)
        return "\n".join(lines)


# [P322D] begin: conda discovery -- thin wrapper over tool_resolver, no
# independent resolver logic lives here.
def discover_conda_executable(config: dict | None = None) -> tuple[str, str]:
    """Resolve the conda executable using tool_resolver's existing
    discovery chain: explicit configured path (if provided and valid) ->
    CONDA_EXE / PATH via shutil.which -> known Anaconda/Miniconda
    locations under $HOME (and /opt/conda), covering macOS and Ubuntu.
    Never downloads or installs conda."""
    config = dict(config or {})
    explicit = str(config.get("conda_executable_path", "") or "").strip()
    if explicit:
        ok, message = tool_resolver.validate_conda_executable(explicit)
        if ok:
            return str(Path(explicit).expanduser().resolve()), message
    return tool_resolver.find_conda_executable()
# [P322D] end


def list_conda_environment_names(conda_executable: str) -> list[str]:
    if not conda_executable:
        return []
    result = run_command([conda_executable, "env", "list", "--json"], timeout_sec=30)
    if result.returncode != 0:
        return []
    import json

    try:
        payload = json.loads(result.stdout or "{}")
    except (TypeError, ValueError):
        return []
    names: list[str] = []
    for raw_path in payload.get("envs", []) or []:
        names.append(Path(str(raw_path)).name)
    return names


def conda_environment_exists(conda_executable: str, env_name: str) -> bool:
    return env_name in list_conda_environment_names(conda_executable)


def _run_in_env(
    conda_executable: str,
    env_name: str,
    code: str,
    *,
    extra_env: dict[str, str] | None = None,
    timeout_sec: int = 20,
):
    env = {"PYTHONNOUSERSITE": "1"}
    if extra_env:
        env.update(extra_env)
    return run_command(
        [conda_executable, "run", "-n", env_name, "python", "-s", "-c", code],
        timeout_sec=timeout_sec,
        env=env,
    )


def probe_python_version(conda_executable: str, env_name: str) -> str:
    code = "import sys; print('%d.%d.%d' % sys.version_info[:3])"
    result = _run_in_env(conda_executable, env_name, code)
    if result.returncode != 0:
        return ""
    return _first_line(result.stdout)


def python_minor_tuple(version_string: str) -> tuple[int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)", str(version_string or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def python_is_supported(version_string: str) -> bool:
    parsed = python_minor_tuple(version_string)
    return parsed is not None and parsed == SUPPORTED_PYTHON_MINOR


def probe_pyqt5(conda_executable: str, env_name: str) -> CheckResult:
    code = "import PyQt5.QtCore as _c; print(_c.PYQT_VERSION_STR)"
    result = _run_in_env(conda_executable, env_name, code)
    if result.returncode != 0:
        return CheckResult(
            "PYQT5",
            CHECK_STATUS_MISSING,
            _first_line(result.combined_output) or "PyQt5 import failed.",
        )
    version = _first_line(result.stdout) or "unknown"
    return CheckResult("PYQT5", CHECK_STATUS_PASS, f"PyQt5 {version}")


def probe_app_import(conda_executable: str, env_name: str, src_dir: Path) -> CheckResult:
    # [P322J] PYTHONPATH=<repo>/src; python -c "import split_probe_designer"
    # -- import-only smoke check. No QApplication is created here; a real
    # GUI-startup smoke test belongs to P323/P324's launcher work.
    code = "import split_probe_designer; print('ok')"
    result = _run_in_env(
        conda_executable,
        env_name,
        code,
        extra_env={"PYTHONPATH": str(src_dir)},
    )
    if result.returncode != 0:
        return CheckResult(
            "APP_IMPORT",
            CHECK_STATUS_FAIL,
            _first_line(result.combined_output) or "import split_probe_designer failed.",
        )
    return CheckResult("APP_IMPORT", CHECK_STATUS_PASS, "import split_probe_designer OK")


def probe_openpyxl(conda_executable: str, env_name: str) -> CheckResult:
    """[P326D] OPENPYXL is an OPTIONAL feature dependency: it backs only
    XLSX read/write (split_probe_designer.export.idt_plate.idt_workbook).
    P326C originally classified it as a required, READY-blocking check --
    reconsidered here because the same converter's CSV/TSV output
    (idt_delimited.py) is fully functional with no external package at
    all, and `import split_probe_designer.export.idt_plate` itself no
    longer even imports openpyxl eagerly (P326D's own lazy-loading
    change to that package's __init__.py). Blocking the *entire*
    application's READY status on a dependency only one specific export
    format needs would overstate what is actually broken. Still actively
    probed (not skipped) so its presence/absence is visible in the audit
    -- see REQUIRED_CHECK_NAMES's own comment for why it is nonetheless
    excluded from the READY/REPAIR_REQUIRED decision. `--format xlsx`
    itself still fails with an explicit, actionable error when openpyxl
    is absent (idt_workbook.py's own ImportError guard) -- this check
    does not need to enforce that.
    """
    code = "import openpyxl; print(openpyxl.__version__)"
    result = _run_in_env(conda_executable, env_name, code)
    if result.returncode != 0:
        return CheckResult(
            "OPENPYXL",
            CHECK_STATUS_OPTIONAL_MISSING,
            "openpyxl not installed -- XLSX export (--format xlsx) is unavailable; "
            "CSV/TSV export is unaffected. Install via 'pip install -r requirements.txt' "
            "or 'conda install -c conda-forge openpyxl' to enable XLSX.",
        )
    version = _first_line(result.stdout) or "unknown"
    return CheckResult("OPENPYXL", CHECK_STATUS_PASS, f"openpyxl {version}")


def probe_analysis_tools(conda_executable: str, env_name: str) -> list[CheckResult]:
    # [P322I] Reuses tool_resolver.test_tools_conda_env verbatim -- the
    # exact same per-tool probing logic the app's own Assets/Settings tab
    # already uses, so this audit and the app's own tool-testing UI can
    # never disagree about whether a tool is available.
    config = {"conda_executable_path": conda_executable, "conda_env_name": env_name}
    raw = tool_resolver.test_tools_conda_env(config)

    def aggregate(tool_names: tuple[str, ...], label: str) -> CheckResult:
        sub_results = [raw.get(name) for name in tool_names]
        if all(result is not None and result.available for result in sub_results):
            detail = "; ".join(
                f"{name}={result.version or 'ok'}"
                for name, result in zip(tool_names, sub_results)
                if result is not None
            )
            return CheckResult(label, CHECK_STATUS_PASS, detail)
        missing = [
            name
            for name, result in zip(tool_names, sub_results)
            if result is None or not result.available
        ]
        return CheckResult(label, CHECK_STATUS_MISSING, f"missing: {', '.join(missing)}")

    return [
        aggregate(("bowtie2", "bowtie2-build"), "BOWTIE2"),
        aggregate(("blastn", "makeblastdb"), "BLAST"),
        aggregate(("primer3_python",), "PRIMER3"),
        aggregate(("RNAfold", "RNAduplex"), "RNAFOLD"),
    ]


def probe_rnastructure() -> CheckResult:
    # [P322I] RNAstructure is never conda-distributed for this project
    # (environment.yml intentionally omits it; README: "must be installed
    # separately"). A generic environment audit has no per-user executable
    # directory to probe, so it is always reported informationally as
    # optional/not-installed-by-default -- this must never affect
    # READY/REPAIR_REQUIRED status (see REQUIRED_CHECK_NAMES).
    return CheckResult(
        "RNASTRUCTURE",
        CHECK_STATUS_OPTIONAL_MISSING,
        "not distributed via conda; optional, configure separately if needed",
    )


def audit_runtime_environment(
    *,
    env_name: str = CANONICAL_ENV_NAME,
    src_dir: Path | None = None,
    conda_config: dict | None = None,
) -> RuntimeAuditResult:
    """[P322E] Single entry point producing the READY / REPAIR_REQUIRED /
    MISSING / INCOMPATIBLE / CONDA_NOT_FOUND verdict. Read-only: performs
    no installs, upgrades, downgrades, or deletions."""
    if src_dir is None:
        src_dir = Path(__file__).resolve().parents[3] / "src"

    conda_executable, conda_message = discover_conda_executable(conda_config)
    if not conda_executable:
        return RuntimeAuditResult(
            env_status=STATUS_CONDA_NOT_FOUND,
            conda_executable="",
            conda_found=False,
            env_name=env_name,
            env_exists=False,
            python_version="",
            messages=[
                "Conda executable could not be found (CONDA_EXE, PATH, or known "
                "Anaconda/Miniconda install locations).",
                "This tool will not download or install Miniconda/Anaconda automatically.",
                "Install conda yourself, then re-run this audit.",
            ],
        )

    env_exists = conda_environment_exists(conda_executable, env_name)
    if not env_exists:
        return RuntimeAuditResult(
            env_status=STATUS_MISSING,
            conda_executable=conda_executable,
            conda_found=True,
            env_name=env_name,
            env_exists=False,
            python_version="",
            messages=[f"Conda environment '{env_name}' does not exist yet."],
        )

    python_version = probe_python_version(conda_executable, env_name)
    if not python_version:
        return RuntimeAuditResult(
            env_status=STATUS_INCOMPATIBLE,
            conda_executable=conda_executable,
            conda_found=True,
            env_name=env_name,
            env_exists=True,
            python_version="",
            messages=[
                f"Could not determine the Python version inside '{env_name}' "
                "(the environment may be broken). Not attempting automatic repair.",
            ],
        )

    if not python_is_supported(python_version):
        supported = f"{SUPPORTED_PYTHON_MINOR[0]}.{SUPPORTED_PYTHON_MINOR[1]}.x"
        return RuntimeAuditResult(
            env_status=STATUS_INCOMPATIBLE,
            conda_executable=conda_executable,
            conda_found=True,
            env_name=env_name,
            env_exists=True,
            python_version=python_version,
            messages=[
                f"Python {python_version} in '{env_name}' is not the release-validated "
                f"{supported} series. Not changing the Python version automatically.",
            ],
        )

    checks = [
        probe_pyqt5(conda_executable, env_name),
        probe_app_import(conda_executable, env_name, src_dir),
        probe_openpyxl(conda_executable, env_name),
        *probe_analysis_tools(conda_executable, env_name),
        probe_rnastructure(),
    ]

    required_ok = all(
        (item.status == CHECK_STATUS_PASS)
        for item in checks
        if item.name in REQUIRED_CHECK_NAMES
    )
    env_status = STATUS_READY if required_ok else STATUS_REPAIR_REQUIRED

    return RuntimeAuditResult(
        env_status=env_status,
        conda_executable=conda_executable,
        conda_found=True,
        env_name=env_name,
        env_exists=True,
        python_version=python_version,
        checks=checks,
        messages=[msg for msg in (conda_message,) if msg and env_status != STATUS_READY],
    )


def repair_packages(result: RuntimeAuditResult) -> list[str]:
    """[P322G] Conda package specs needed to fix currently-failing
    *required* checks only -- never touches checks that already PASS, and
    never includes RNASTRUCTURE (optional). Returns [] for anything other
    than REPAIR_REQUIRED. APP_IMPORT failures are intentionally excluded:
    they reflect the app's own source tree, not an installable conda
    package, and are surfaced via messages/detail instead."""
    if result.env_status != STATUS_REPAIR_REQUIRED:
        return []
    packages: list[str] = []
    for item in result.checks:
        if item.name == "APP_IMPORT":
            continue
        if item.name in REQUIRED_CHECK_NAMES and item.status != CHECK_STATUS_PASS:
            packages.extend(CHECK_TO_CONDA_PACKAGES.get(item.name, ()))
    seen: set[str] = set()
    unique: list[str] = []
    for pkg in packages:
        if pkg not in seen:
            seen.add(pkg)
            unique.append(pkg)
    return unique


# [P322A/C] begin: dependency-free environment.yml parser -- see module
# docstring for why this does not use PyYAML.
def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def environment_yml_path() -> Path:
    return repo_root() / "environment.yml"


def parse_environment_yml(path: Path) -> dict[str, object]:
    """Minimal, dependency-free parser for *this project's* environment.yml
    shape only (name / channels list / dependencies list with one nested
    `pip:` sub-list). Not a general-purpose YAML parser."""
    name = ""
    channels: list[str] = []
    dependencies: list[str] = []
    pip_requirements: list[str] = []

    section: str | None = None
    in_pip_subblock = False

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        no_comment = raw_line.split("#", 1)[0]
        if not no_comment.strip():
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        content = no_comment.strip()

        if indent == 0:
            in_pip_subblock = False
            if content.startswith("name:"):
                name = content.split(":", 1)[1].strip()
                section = None
            elif content == "channels:":
                section = "channels"
            elif content == "dependencies:":
                section = "dependencies"
            else:
                section = None
            continue

        if section == "channels" and content.startswith("- "):
            channels.append(content[2:].strip())
        elif section == "dependencies":
            if indent <= 2 and content.startswith("- "):
                item = content[2:].strip()
                if item == "pip:":
                    in_pip_subblock = True
                    continue
                in_pip_subblock = False
                dependencies.append(item)
            elif in_pip_subblock and content.startswith("- "):
                pip_requirements.append(content[2:].strip())

    return {
        "name": name,
        "channels": channels,
        "dependencies": dependencies,
        "pip": pip_requirements,
    }
# [P322A/C] end
