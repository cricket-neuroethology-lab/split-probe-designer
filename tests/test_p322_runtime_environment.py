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
        CheckResult("PYQT6", "PASS", "PyQt6 6.11.0"),
        CheckResult("APP_IMPORT", "PASS", "ok"),
        CheckResult("OPENPYXL", "PASS", "openpyxl 3.1.5"),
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
            rt, "probe_pyqt6", return_value=next(c for c in checks if c.name == "PYQT6")
        ), patch.object(
            rt, "probe_app_import", return_value=next(c for c in checks if c.name == "APP_IMPORT")
        ), patch.object(
            rt, "probe_openpyxl", return_value=next(c for c in checks if c.name == "OPENPYXL")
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

    def test_pyqt6_missing_yields_repair_required(self) -> None:
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "PYQT6":
                checks[i] = CheckResult("PYQT6", "MISSING", "PyQt6 import failed.")
        result = self._run_with_mocks(checks=checks)
        self.assertEqual(result.env_status, STATUS_REPAIR_REQUIRED)
        self.assertEqual(result.exit_code, 1)

    def test_openpyxl_present_contributes_to_ready(self) -> None:
        # [P326C/P326D] _passing_checks() already includes a PASS-ing
        # OPENPYXL entry; this pins that an env with openpyxl importable
        # is (still) READY.
        result = self._run_with_mocks()
        self.assertEqual(result.check("OPENPYXL").status, "PASS")
        self.assertEqual(result.env_status, STATUS_READY)

    def test_openpyxl_missing_still_yields_ready(self) -> None:
        # [P326D] Reclassified from P326C's original "required" judgment:
        # OPENPYXL only backs XLSX export (idt_workbook.py); CSV/TSV
        # export (idt_delimited.py) needs no external package, so an
        # otherwise-healthy env missing openpyxl must remain READY, not
        # REPAIR_REQUIRED. `--format xlsx` itself still fails explicitly
        # when openpyxl is absent (see idt_workbook.py's own ImportError
        # guard) -- that is enforced at CLI/import time, not by this
        # whole-application readiness check.
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "OPENPYXL":
                checks[i] = CheckResult("OPENPYXL", "OPTIONAL_MISSING", "No module named 'openpyxl'")
        result = self._run_with_mocks(checks=checks)
        self.assertEqual(result.env_status, STATUS_READY)
        self.assertEqual(result.check("OPENPYXL").status, "OPTIONAL_MISSING")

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
        # PyQt6 already PASS -- must not be included.
        self.assertNotIn("pyqt=6.11", packages)

    def test_repair_does_not_auto_include_openpyxl(self) -> None:
        # [P326D] Reclassified from P326C's original "existing env repair
        # includes openpyxl" expectation: since OPENPYXL is no longer in
        # REQUIRED_CHECK_NAMES, an env missing only openpyxl is READY
        # (see AuditOrchestrationTests.test_openpyxl_missing_still_yields_ready),
        # never REPAIR_REQUIRED -- so repair_packages() has nothing to do
        # regardless of OPENPYXL's own status. This does NOT remove
        # OPENPYXL from CHECK_TO_CONDA_PACKAGES (see that mapping's own
        # P326D comment for why the entry is kept anyway); it only
        # confirms the auto-repair *decision* no longer acts on it.
        checks = _passing_checks()
        for i, c in enumerate(checks):
            if c.name == "OPENPYXL":
                checks[i] = CheckResult("OPENPYXL", "OPTIONAL_MISSING", "No module named 'openpyxl'")
        result = RuntimeAuditResult(
            env_status=STATUS_READY,
            conda_executable="/fake/conda",
            conda_found=True,
            env_name="split-probe-designer",
            env_exists=True,
            python_version="3.11.15",
            checks=checks,
        )
        self.assertEqual(repair_packages(result), [])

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
            "sqlite",
            "bowtie2=2.5.5",
            "primer3=2.6.1",
            "primer3-py=2.3.0",
            "blast=2.16.0",
            "viennarna=2.7.2",
        ):
            self.assertIn(expected, deps, f"{expected!r} missing from environment.yml dependencies")
        requirements_text = (environment_yml_path().parent / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("PyQt6==6.11.0", requirements_text)

    def test_scientific_tool_versions_are_release_pinned(self) -> None:
        # The public environment must reproduce the versions used by the
        # v2.0.0 scientific qualification rather than accepting solver drift.
        deps = self.spec["dependencies"]
        self.assertIn("blast=2.16.0", deps)
        self.assertIn("viennarna=2.7.2", deps)

    def test_pyyaml_not_declared(self) -> None:
        # [P322C] pyyaml was removed because nothing in src/ imports it.
        deps = self.spec["dependencies"]
        self.assertFalse(any(dep.startswith("pyyaml") for dep in deps))

    def test_repair_package_specs_are_consistent_with_declared_dependencies(self) -> None:
        # [P326C] OPENPYXL is excluded here on purpose: its canonical
        # declaration is requirements.txt (pip), not environment.yml's own
        # conda dependencies list -- see
        # test_openpyxl_declared_via_pip_requirements_not_conda_dependencies
        # for that check's own consistency test, and CHECK_TO_CONDA_PACKAGES's
        # own comment for why repair still goes through `conda install`
        # from conda-forge regardless (reusing the existing repair
        # mechanism rather than adding a new pip-install code path).
        deps = set(self.spec["dependencies"])
        for check_name, packages in rt.CHECK_TO_CONDA_PACKAGES.items():
            if check_name == "OPENPYXL":
                continue
            for package in packages:
                base_name = package.split("=")[0]
                matches = [dep for dep in deps if dep == package or dep.split("=")[0] == base_name]
                self.assertTrue(
                    matches,
                    f"repair package {package!r} for {check_name} has no matching "
                    f"environment.yml dependency",
                )

    def test_openpyxl_declared_via_pip_requirements_not_conda_dependencies(self) -> None:
        # [P326C] openpyxl must not be double-declared in environment.yml's
        # own conda dependencies list -- it is already covered by this
        # same environment.yml's `pip: -r requirements.txt`, and
        # requirements.txt is where it is actually declared.
        deps = self.spec["dependencies"]
        self.assertFalse(
            any(dep == "openpyxl" or dep.split("=")[0] == "openpyxl" for dep in deps),
            "openpyxl must not be double-declared in environment.yml's conda "
            "dependencies -- it is already covered via pip: -r requirements.txt",
        )
        requirements_text = (environment_yml_path().parent / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("openpyxl", requirements_text)

    def test_pip_requirements_file_referenced(self) -> None:
        self.assertIn("-r requirements.txt", self.spec["pip"])


class UbuntuEnvironmentYmlContractTests(unittest.TestCase):
    def setUp(self) -> None:
        path = environment_yml_path().with_name("environment-ubuntu-x86_64.yml")
        self.spec = parse_environment_yml(path)

    def test_isolated_public_environment_name(self) -> None:
        self.assertEqual(self.spec["name"], "split-probe-designer-v2.1.0")

    def test_ubuntu_scientific_versions_are_pinned(self) -> None:
        deps = self.spec["dependencies"]
        for expected in (
            "python=3.11",
            "openpyxl=3.1.5",
            "bowtie2=2.5.5",
            "blast=2.17.0",
            "primer3=2.6.1",
            "primer3-py=2.2.0",
            "viennarna=2.7.2",
        ):
            self.assertIn(expected, deps)
        self.assertIn("PyQt6==6.11.0", self.spec["pip"])

    def test_uses_controlled_channels_and_no_pip_override(self) -> None:
        self.assertEqual(self.spec["channels"], ["conda-forge", "bioconda", "nodefaults"])
        self.assertEqual(self.spec["pip"], ["PyQt6==6.11.0"])


if __name__ == "__main__":
    unittest.main()
