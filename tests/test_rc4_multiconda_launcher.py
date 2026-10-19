from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from split_probe_designer.external import runtime_environment as rt
from split_probe_designer.external import tool_resolver


def _result(path: str, status: str, *, exists: bool) -> rt.RuntimeAuditResult:
    return rt.RuntimeAuditResult(
        env_status=status,
        conda_executable=path,
        conda_found=True,
        env_name="split-probe-designer",
        env_exists=exists,
        python_version="3.11.15" if exists else "",
    )


class MultiCondaSelectionMatrix(unittest.TestCase):
    def _automatic(self, candidates, outcomes, validation=None, env_name="split-probe-designer"):
        validation = validation or {str(item): (True, "conda 25") for item in candidates}

        def validate(path):
            return validation[str(path)]

        def audit_one(*, conda_executable, conda_message, env_name, src_dir, environment_prefix=None):
            value = outcomes[conda_executable]
            if isinstance(value, BaseException):
                raise value
            return value

        clean_env = dict(os.environ)
        clean_env.pop("CONDA_EXE", None)
        with patch.dict(os.environ, clean_env, clear=True), patch.object(
            tool_resolver, "find_conda_candidates", return_value=[Path(item) for item in candidates]
        ), patch.object(
            rt,
            "_standard_environment_prefix",
            return_value=Path("/env"),
        ), patch.object(
            rt,
            "_conda_path_is_executable",
            side_effect=lambda path: validation[str(path)][0],
        ), patch.object(
            rt,
            "_environment_python_is_executable",
            return_value=True,
        ), patch.object(tool_resolver, "validate_conda_executable", side_effect=validate), patch.object(
            rt, "_audit_one_conda", side_effect=audit_one
        ):
            return rt.audit_runtime_environment(env_name=env_name)

    def test_l01_one_conda_environment_exists(self):
        result = self._automatic(["/c1"], {"/c1": _result("/c1", rt.STATUS_READY, exists=True)})
        self.assertEqual((result.env_status, result.conda_executable), (rt.STATUS_READY, "/c1"))

    def test_l02_one_conda_environment_missing(self):
        result = self._automatic(["/c1"], {"/c1": _result("/c1", rt.STATUS_MISSING, exists=False)})
        self.assertEqual(result.env_status, rt.STATUS_MISSING)

    def test_l03_first_missing_second_ready(self):
        result = self._automatic(
            ["/c1", "/c2"],
            {"/c1": _result("/c1", rt.STATUS_MISSING, exists=False), "/c2": _result("/c2", rt.STATUS_READY, exists=True)},
        )
        self.assertEqual(result.conda_executable, "/c2")

    def test_l04_first_ready_stops_before_second(self):
        second = _result("/c2", rt.STATUS_MISSING, exists=False)
        with patch.object(rt, "_audit_one_conda", wraps=rt._audit_one_conda):
            result = self._automatic(
                ["/c1", "/c2"],
                {"/c1": _result("/c1", rt.STATUS_READY, exists=True), "/c2": second},
            )
        self.assertEqual(result.conda_executable, "/c1")

    def test_l05_both_ready_preserves_priority(self):
        result = self._automatic(
            ["/c1", "/c2"],
            {"/c1": _result("/c1", rt.STATUS_READY, exists=True), "/c2": _result("/c2", rt.STATUS_READY, exists=True)},
        )
        self.assertEqual(result.conda_executable, "/c1")

    def _explicit(self, validation, outcome, path="/explicit/conda"):
        with patch.dict(os.environ, {"CONDA_EXE": path}, clear=True), patch.object(
            tool_resolver, "validate_conda_executable", return_value=validation
        ), patch.object(
            rt, "_conda_path_is_executable", return_value=validation[0]
        ), patch.object(rt, "_audit_one_conda", return_value=outcome) as audit, patch.object(
            tool_resolver, "find_conda_candidates"
        ) as discover:
            result = rt.audit_runtime_environment()
        return result, audit, discover

    def test_l06_explicit_valid_environment_present(self):
        result, audit, discover = self._explicit((True, "conda 25"), _result("/explicit/conda", rt.STATUS_READY, exists=True))
        self.assertEqual(result.env_status, rt.STATUS_READY)
        audit.assert_called_once()
        discover.assert_not_called()

    def test_l07_explicit_valid_environment_missing(self):
        result, _audit, discover = self._explicit((True, "conda 25"), _result("/explicit/conda", rt.STATUS_MISSING, exists=False))
        self.assertEqual(result.env_status, rt.STATUS_MISSING)
        self.assertIn("no fallback", " ".join(result.messages).lower())
        discover.assert_not_called()

    def test_l08_explicit_invalid(self):
        result, audit, discover = self._explicit((False, "not found"), _result("/explicit/conda", rt.STATUS_READY, exists=True))
        self.assertEqual(result.env_status, rt.STATUS_CONDA_NOT_FOUND)
        audit.assert_not_called()
        discover.assert_not_called()

    def test_l09_existing_but_not_runnable_candidate(self):
        result = self._automatic(
            ["/c1"], {}, validation={"/c1": (False, "Permission denied")}
        )
        self.assertEqual(result.env_status, rt.STATUS_CONDA_NOT_FOUND)
        self.assertIn("not executable", " ".join(result.messages))

    def test_l10_environment_python_missing(self):
        result = self._automatic(["/c1"], {"/c1": _result("/c1", rt.STATUS_INCOMPATIBLE, exists=True)})
        self.assertEqual(result.env_status, rt.STATUS_INCOMPATIBLE)

    def test_l11_spd_import_failure(self):
        broken = _result("/c1", rt.STATUS_REPAIR_REQUIRED, exists=True)
        broken.checks = [rt.CheckResult("APP_IMPORT", rt.CHECK_STATUS_FAIL, "ModuleNotFoundError")]
        result = self._automatic(["/c1"], {"/c1": broken})
        self.assertEqual(result.check("APP_IMPORT").status, rt.CHECK_STATUS_FAIL)

    def test_l12_duplicate_candidates_are_canonical_deduplicated(self):
        with TemporaryDirectory() as tmp:
            actual = Path(tmp) / "conda"
            actual.write_text("x", encoding="utf-8")
            alias = Path(tmp) / "alias"
            alias.symlink_to(actual)
            with patch.dict(os.environ, {"CONDA_EXE": str(alias)}, clear=True), patch.object(
                tool_resolver.shutil, "which", return_value=str(actual)
            ), patch.object(Path, "home", return_value=Path(tmp) / "home"):
                candidates = tool_resolver.find_conda_candidates()
            self.assertEqual(candidates.count(actual.resolve()), 1)

    def test_l13_path_with_spaces(self):
        result = self._automatic(["/Conda Root/bin/conda"], {"/Conda Root/bin/conda": _result("/Conda Root/bin/conda", rt.STATUS_READY, exists=True)})
        self.assertEqual(result.conda_executable, "/Conda Root/bin/conda")

    def test_l14_supported_special_environment_name(self):
        expected = _result("/c1", rt.STATUS_READY, exists=True)
        expected.env_name = "spd-qa_4.1"
        result = self._automatic(["/c1"], {"/c1": expected}, env_name="spd-qa_4.1")
        self.assertEqual(result.env_name, "spd-qa_4.1")

    def test_l15_no_conda_installation_found(self):
        result = self._automatic([], {})
        self.assertEqual(result.env_status, rt.STATUS_CONDA_NOT_FOUND)

    def test_l16_all_candidates_fail(self):
        result = self._automatic(
            ["/c1", "/c2"], {}, validation={"/c1": (False, "bad one"), "/c2": (False, "bad two")}
        )
        self.assertEqual(result.env_status, rt.STATUS_CONDA_NOT_FOUND)
        self.assertIn("/c2", " ".join(result.messages))

    def test_l17_candidate_discovery_timeout_is_diagnostic(self):
        result = self._automatic(
            ["/slow", "/ready"],
            {"/ready": _result("/ready", rt.STATUS_READY, exists=True)},
            validation={"/slow": (False, "timed out"), "/ready": (True, "conda 25")},
        )
        self.assertEqual(result.conda_executable, "/ready")

    def test_l18_failed_candidate_does_not_block_later_candidate(self):
        result = self._automatic(
            ["/bad", "/ready"],
            {"/ready": _result("/ready", rt.STATUS_READY, exists=True)},
            validation={"/bad": (False, "broken"), "/ready": (True, "conda 25")},
        )
        self.assertEqual(result.conda_executable, "/ready")

    def test_l19_selection_never_invokes_repair_or_install(self):
        result = self._automatic(["/c1"], {"/c1": _result("/c1", rt.STATUS_READY, exists=True)})
        self.assertEqual(rt.repair_packages(result), [])

    def test_l20_explicit_override_never_falls_back(self):
        result, _audit, discover = self._explicit((False, "broken"), _result("/explicit/conda", rt.STATUS_READY, exists=True))
        self.assertEqual(result.conda_executable, "/explicit/conda")
        discover.assert_not_called()


class CondaEnvironmentOwnershipTests(unittest.TestCase):
    def test_standard_layout_absence_is_detected_without_starting_conda(self):
        with TemporaryDirectory() as tmp:
            conda = Path(tmp) / "base" / "bin" / "conda"
            conda.parent.mkdir(parents=True)
            conda.write_text("", encoding="utf-8")
            self.assertIsNone(rt._standard_environment_prefix(str(conda), "split-probe-designer"))

    def test_standard_layout_requires_environment_python(self):
        with TemporaryDirectory() as tmp:
            conda = Path(tmp) / "base" / "bin" / "conda"
            conda.parent.mkdir(parents=True)
            conda.write_text("", encoding="utf-8")
            env_python = Path(tmp) / "base" / "envs" / "split-probe-designer" / "bin" / "python"
            env_python.parent.mkdir(parents=True)
            env_python.write_text("", encoding="utf-8")
            self.assertEqual(
                rt._standard_environment_prefix(str(conda), "split-probe-designer"),
                env_python.parent.parent.resolve(),
            )

    def test_foreign_registered_environment_is_not_owned_by_candidate(self):
        payloads = [
            {"envs": ["/opt/anaconda3/envs/split-probe-designer"]},
            {"root_prefix": "/opt/miniconda3", "envs_dirs": ["/Users/test/.conda/envs", "/opt/miniconda3/envs"]},
        ]
        with patch.object(rt, "_conda_json", side_effect=payloads):
            self.assertFalse(rt.conda_environment_exists("/opt/miniconda3/bin/conda", "split-probe-designer"))

    def test_environment_under_candidate_envs_dir_is_owned(self):
        payloads = [
            {"envs": ["/opt/anaconda3/envs/split-probe-designer"]},
            {"root_prefix": "/opt/anaconda3", "envs_dirs": ["/Users/test/.conda/envs", "/opt/anaconda3/envs"]},
        ]
        with patch.object(rt, "_conda_json", side_effect=payloads):
            self.assertTrue(rt.conda_environment_exists("/opt/anaconda3/bin/conda", "split-probe-designer"))


if __name__ == "__main__":
    unittest.main()
