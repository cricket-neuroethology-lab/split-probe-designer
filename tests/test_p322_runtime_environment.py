from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.external import runtime_environment as rt
from split_probe_designer.external import tool_resolver
from split_probe_designer.external.runtime_environment import (
    CheckResult,
    RuntimeAuditResult,
    STATUS_CONDA_NOT_FOUND,
    STATUS_INCOMPATIBLE,
    STATUS_MISSING,
    STATUS_READY,
    STATUS_REPAIR_REQUIRED,
    audit_runtime_environment,
    conda_environment_exists,
    discover_conda_executable,
    environment_yml_path,
    parse_environment_yml,
    repair_packages,
)


def _passing_checks() -> list[CheckResult]:
    return [
        CheckResult("PYQT5", "PASS", "PyQt5 5.15.11"),
        CheckResult("APP_IMPORT", "PASS", "ok"),
        CheckResult("BOWTIE2", "PASS", "ok"),
        CheckResult("BLAST", "PASS", "ok"),
        CheckResult("PRIMER3", "PASS", "ok"),
        CheckResult("RNAFOLD", "PASS", "ok"),
        CheckResult("RNASTRUCTURE", "OPTIONAL_MISSING", "not distributed via conda"),
    ]


class AuditOrchestrationTests(unittest.TestCase):
    """Exercises audit_runtime_environment() with the individual probe
    functions monkeypatched, so no real conda/subprocess calls happen."""

    def _run_with_mocks(self, *, env_exists=True, python_version="3.11.15", checks=None):
        checks = _passing_checks() if checks is None else checks
        with patch.object(
            rt, "discover_conda_executable", return_value=("/fake/conda", "conda 24.0.0")
        ), patch.object(
            rt, "conda_environment_exists", return_value=env_exists
        ), patch.object(
            rt, "probe_python_version", return_value=python_version
        ), patch.object(
            rt, "probe_pyqt5", return_value=next(c for c in checks if c.name == "PYQT5")
        ), patch.object(
            rt, "probe_app_import", return_value=next(c for c in checks if c.name == "APP_IMPORT")
        ), patch.object(
            rt,
            "probe_analysis_tools",
            return_value=[c for c in checks if c.name in ("BOWTIE2", "BLAST", "PRIMER3", "RNAFOLD")],
        ), patch.object(
            rt, "probe_rnastructure", return_value=next(c for c in checks if c.name == "RNASTRUCTURE")
        ):
            return audit_runtime_environment(env_name="split-probe-designer")

    def test_env_missing_yields_missing_status(self) -> None:
        result = self._run_with_mocks(env_exists=False)
        self.assertEqual(result.env_status, STATUS_MISSING)
        self.assertEqual(result.exit_code, 2)
        self.assertFalse(result.env_exists)

    def test_env_complete_yields_ready(self) -> None:
        result = self._run_with_mocks()
        self.assertEqual(result.env_status, STATUS_READY)
        self.assertEqual(result.exit_code, 0)

    def test_pyqt5_missing_yields_repair_required(self) -> None:
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "PYQT5":
                checks[i] = CheckResult("PYQT5", "MISSING", "PyQt5 import failed.")
        result = self._run_with_mocks(checks=checks)
        self.assertEqual(result.env_status, STATUS_REPAIR_REQUIRED)
        self.assertEqual(result.exit_code, 1)

    def test_app_import_failure_yields_repair_required(self) -> None:
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "APP_IMPORT":
                checks[i] = CheckResult("APP_IMPORT", "FAIL", "ModuleNotFoundError")
        result = self._run_with_mocks(checks=checks)
        # APP_IMPORT is a required check but not a Python-version problem,
        # so it must not be escalated to INCOMPATIBLE (see P322H: only
        # Python major/minor mismatches -- or an unreadable version --
        # are treated as unsafe to auto-repair).
        self.assertEqual(result.env_status, STATUS_REPAIR_REQUIRED)

    def test_optional_rnastructure_missing_keeps_ready(self) -> None:
        # RNASTRUCTURE is always OPTIONAL_MISSING in the current design
        # (never conda-distributed); confirm it never blocks READY.
        result = self._run_with_mocks()
        rnastructure = result.check("RNASTRUCTURE")
        self.assertEqual(rnastructure.status, "OPTIONAL_MISSING")
        self.assertEqual(result.env_status, STATUS_READY)

    def test_python_version_mismatch_yields_incompatible(self) -> None:
        result = self._run_with_mocks(python_version="3.10.9")
        self.assertEqual(result.env_status, STATUS_INCOMPATIBLE)
        self.assertEqual(result.exit_code, 3)

    def test_unreadable_python_version_yields_incompatible_not_repair(self) -> None:
        result = self._run_with_mocks(python_version="")
        self.assertEqual(result.env_status, STATUS_INCOMPATIBLE)

    def test_conda_not_found_yields_explicit_failure(self) -> None:
        with patch.object(rt, "discover_conda_executable", return_value=("", "")):
            result = audit_runtime_environment(env_name="split-probe-designer")
        self.assertEqual(result.env_status, STATUS_CONDA_NOT_FOUND)
        self.assertEqual(result.exit_code, 4)
        joined = " ".join(result.messages).lower()
        self.assertIn("will not download or install", joined)


class RepairPlanTests(unittest.TestCase):
    def test_ready_env_issues_no_repair_packages(self) -> None:
        result = RuntimeAuditResult(
            env_status=STATUS_READY,
            conda_executable="/fake/conda",
            conda_found=True,
            env_name="split-probe-designer",
            env_exists=True,
            python_version="3.11.15",
            checks=_passing_checks(),
        )
        self.assertEqual(repair_packages(result), [])

    def test_repair_targets_only_missing_packages(self) -> None:
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "BOWTIE2":
                checks[i] = CheckResult("BOWTIE2", "MISSING", "missing: bowtie2")
        result = RuntimeAuditResult(
            env_status=STATUS_REPAIR_REQUIRED,
            conda_executable="/fake/conda",
            conda_found=True,
            env_name="split-probe-designer",
            env_exists=True,
            python_version="3.11.15",
            checks=checks,
        )
        packages = repair_packages(result)
        self.assertEqual(packages, ["bowtie2=2.5.5"])
        # PyQt5 already PASS -- must not be included.
        self.assertNotIn("pyqt=5.15", packages)

    def test_app_import_failure_yields_no_repair_package(self) -> None:
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "APP_IMPORT":
                checks[i] = CheckResult("APP_IMPORT", "FAIL", "ModuleNotFoundError")
        result = RuntimeAuditResult(
            env_status=STATUS_REPAIR_REQUIRED,
            conda_executable="/fake/conda",
            conda_found=True,
            env_name="split-probe-designer",
            env_exists=True,
            python_version="3.11.15",
            checks=checks,
        )
        # No conda package can fix a broken source tree / PYTHONPATH.
        self.assertEqual(repair_packages(result), [])


class NoDestructiveOperationsTests(unittest.TestCase):
    """Static regression guard: the environment/repair source must never
    contain a conda environment-deletion command."""

    def test_runtime_environment_module_never_removes_envs(self) -> None:
        source = Path(rt.__file__).read_text(encoding="utf-8")
        self.assertNotIn("env remove", source)
        self.assertNotIn("env_remove", source)
        self.assertNotIn('"remove"', source)

    def test_ensure_script_never_removes_envs(self) -> None:
        script_path = (
            Path(rt.__file__).resolve().parents[3] / "scripts" / "ensure_runtime_environment.sh"
        )
        # Only inspect lines that actually invoke the conda executable --
        # the script's own comments/usage text *describe* (for human
        # readers) the things it must never do, which would otherwise be a
        # false positive in a naive whole-file substring scan.
        conda_invocation_lines = [
            line
            for line in script_path.read_text(encoding="utf-8").splitlines()
            if "${CONDA_EXECUTABLE}" in line
        ]
        self.assertTrue(conda_invocation_lines, "expected at least one ${CONDA_EXECUTABLE} invocation")
        for line in conda_invocation_lines:
            self.assertNotIn("remove", line)
            self.assertNotIn("update", line)
            self.assertNotIn("delete", line)


class CondaDiscoveryTests(unittest.TestCase):
    def test_known_location_discovery_without_path(self) -> None:
        # Simulate a Finder/XDG-launched process with no usable PATH: the
        # first candidate (from shutil.which) is unavailable, but a fixed
        # known-location candidate still resolves.
        fake_known_path = "/opt/conda/bin/conda"

        def fake_validate(path):
            if str(path) == fake_known_path:
                return True, "conda 24.0.0"
            return False, "not found"

        with patch.object(tool_resolver.shutil, "which", return_value=None), patch.object(
            tool_resolver, "validate_conda_executable", side_effect=fake_validate
        ):
            candidates = tool_resolver.find_conda_candidates()
            self.assertIn(Path(fake_known_path), candidates)

            resolved_path, message = discover_conda_executable({})
            self.assertEqual(resolved_path, fake_known_path)
            self.assertEqual(message, "conda 24.0.0")

    def test_explicit_configured_path_takes_priority(self) -> None:
        with patch.object(
            tool_resolver, "validate_conda_executable", return_value=(True, "conda ok")
        ):
            resolved_path, message = discover_conda_executable(
                {"conda_executable_path": "/custom/conda"}
            )
        self.assertEqual(resolved_path, "/custom/conda")
        self.assertEqual(message, "conda ok")


class EnvironmentYmlContractTests(unittest.TestCase):
    """[P322A/C/K-12] Confirms environment.yml (the canonical spec) parses
    as expected and stays consistent with the repair-package mapping."""

    def setUp(self) -> None:
        self.spec = parse_environment_yml(environment_yml_path())

    def test_name_matches_canonical_env_name(self) -> None:
        self.assertEqual(self.spec["name"], rt.CANONICAL_ENV_NAME)

    def test_required_dependencies_present(self) -> None:
        deps = self.spec["dependencies"]
        for expected in (
            "python=3.11",
            "pyqt=5.15",
            "sqlite",
            "bowtie2=2.5.5",
            "primer3=2.6.1",
            "primer3-py=2.3.0",
            "viennarna",
        ):
            self.assertIn(expected, deps, f"{expected!r} missing from environment.yml dependencies")

    def test_blast_present_without_a_forced_exact_pin(self) -> None:
        # [P322C] blast is intentionally unpinned (see comment in
        # environment.yml); this guards against silently re-pinning it to
        # an unvalidated version without updating the rationale.
        deps = self.spec["dependencies"]
        self.assertIn("blast", deps)
        self.assertNotIn("blast=2.17.0", deps)

    def test_pyyaml_not_declared(self) -> None:
        # [P322C] pyyaml was removed because nothing in src/ imports it.
        deps = self.spec["dependencies"]
        self.assertFalse(any(dep.startswith("pyyaml") for dep in deps))

    def test_repair_package_specs_are_consistent_with_declared_dependencies(self) -> None:
        deps = set(self.spec["dependencies"])
        for check_name, packages in rt.CHECK_TO_CONDA_PACKAGES.items():
            for package in packages:
                base_name = package.split("=")[0]
                matches = [dep for dep in deps if dep == package or dep.split("=")[0] == base_name]
                self.assertTrue(
                    matches,
                    f"repair package {package!r} for {check_name} has no matching "
                    f"environment.yml dependency",
                )

    def test_pip_requirements_file_referenced(self) -> None:
        self.assertIn("-r requirements.txt", self.spec["pip"])


if __name__ == "__main__":
    unittest.main()
