from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from split_probe_designer.isolation import (
    ISOLATION_ACTIVE_ENV,
    ISOLATION_ROOT_ENV,
    REAL_HOME_ENV,
    active_isolation_root,
    require_path_within_isolation,
    validate_isolation_root,
)
from split_probe_designer.paths import get_app_base_dir


REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "scripts" / "resolve_launch_isolation.py"
LAUNCHER = REPO_ROOT / "scripts" / "launch_split_probe_designer.sh"


class IsolationPathTests(unittest.TestCase):
    def test_valid_root_controls_all_app_data_paths(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            real_home = tmp_path / "real-home"
            root = tmp_path / "acceptance-root"
            real_home.mkdir()
            root.mkdir()
            env = {
                ISOLATION_ACTIVE_ENV: "1",
                ISOLATION_ROOT_ENV: str(root),
                REAL_HOME_ENV: str(real_home),
            }
            with patch.dict(os.environ, env, clear=False):
                self.assertEqual(validate_isolation_root(root), root)
                self.assertEqual(active_isolation_root(), root)
                self.assertEqual(get_app_base_dir(), root / "app-data")
                self.assertEqual(require_path_within_isolation(root / "history"), root / "history")

    def test_incomplete_or_conflicting_declarations_fail_closed(self) -> None:
        cases = (("1", ""), ("0", "somewhere"), ("", "somewhere"))
        with TemporaryDirectory() as tmp_dir:
            for active, root in cases:
                with self.subTest(active=active, root=root):
                    env = {
                        ISOLATION_ACTIVE_ENV: active,
                        ISOLATION_ROOT_ENV: str(Path(tmp_dir) / root) if root else "",
                    }
                    with patch.dict(os.environ, env, clear=False):
                        with self.assertRaisesRegex(RuntimeError, "Incomplete or conflicting"):
                            active_isolation_root()

    def test_rejects_escape_symlink_and_real_user_locations(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            real_home = tmp_path / "real-home"
            outside = tmp_path / "outside"
            real_home.mkdir()
            outside.mkdir()
            alias = tmp_path / "alias"
            alias.symlink_to(outside, target_is_directory=True)

            with self.assertRaisesRegex(ValueError, "existing user-data"):
                validate_isolation_root(real_home, real_home=real_home)
            with self.assertRaisesRegex(ValueError, "symlink"):
                validate_isolation_root(alias, real_home=real_home)
            with self.assertRaisesRegex(ValueError, "parent traversal"):
                validate_isolation_root(f"{outside}/../outside", real_home=real_home)

    def test_missing_and_unwritable_roots_are_rejected(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            real_home = tmp_path / "real-home"
            real_home.mkdir()
            with self.assertRaisesRegex(ValueError, "existing directory"):
                validate_isolation_root(tmp_path / "missing", real_home=real_home)
            unwritable = tmp_path / "unwritable"
            unwritable.mkdir(mode=0o500)
            try:
                with self.assertRaisesRegex(ValueError, "not writable"):
                    validate_isolation_root(unwritable, real_home=real_home)
            finally:
                unwritable.chmod(0o700)

    def test_spaces_unicode_and_macos_system_aliases_are_supported(self) -> None:
        # Deliberately exercise the macOS /tmp -> /private/tmp filesystem
        # alias. These are OS contract roots, not development workspaces.
        with TemporaryDirectory(dir="/private/tmp") as tmp_dir:
            tmp_path = Path(tmp_dir)
            real_home = tmp_path / "real-home"
            root = tmp_path / "space ü root"
            real_home.mkdir()
            root.mkdir()
            self.assertEqual(validate_isolation_root(root, real_home=real_home), root)
            tmp_alias = Path("/tmp") / root.relative_to("/private/tmp")
            self.assertEqual(validate_isolation_root(tmp_alias, real_home=real_home), root)

    def test_path_escape_is_rejected(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            real_home = tmp_path / "real-home"
            root = tmp_path / "root"
            real_home.mkdir()
            root.mkdir()
            env = {
                ISOLATION_ACTIVE_ENV: "1",
                ISOLATION_ROOT_ENV: str(root),
                REAL_HOME_ENV: str(real_home),
            }
            with patch.dict(os.environ, env, clear=False):
                with self.assertRaisesRegex(RuntimeError, "escapes isolation root"):
                    require_path_within_isolation(tmp_path / "outside.sqlite3")

    def test_normal_mode_remains_backward_compatible(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            env = dict(os.environ)
            env["HOME"] = tmp_dir
            env.pop(ISOLATION_ACTIVE_ENV, None)
            env.pop(ISOLATION_ROOT_ENV, None)
            env.pop(REAL_HOME_ENV, None)
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(active_isolation_root())
                self.assertEqual(get_app_base_dir(), Path(tmp_dir) / ".split-probe-designer")


class IsolationLauncherTests(unittest.TestCase):
    def test_bundled_helper_resolves_repo_from_resource_config(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            resources = tmp_path / "Test.app" / "Contents" / "Resources"
            resources.mkdir(parents=True)
            helper_copy = resources / HELPER.name
            shutil.copy2(HELPER, helper_copy)
            (resources / "repo_root.txt").write_text(str(REPO_ROOT), encoding="utf-8")
            real_home = tmp_path / "real-home"
            root = tmp_path / "root"
            real_home.mkdir()
            root.mkdir()
            config = resources / "isolation_root.txt"
            config.write_text(f"{root}\n", encoding="utf-8")

            result = subprocess.run(
                [sys.executable, str(helper_copy), "--config", str(config), "--real-home", str(real_home)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), str(root))

    def test_bad_config_is_rejected_before_any_user_log_write(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            resources = tmp_path / "Test.app" / "Contents" / "Resources"
            resources.mkdir(parents=True)
            launcher_copy = resources / LAUNCHER.name
            helper_copy = resources / HELPER.name
            shutil.copy2(LAUNCHER, launcher_copy)
            shutil.copy2(HELPER, helper_copy)
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            helper_copy.chmod(helper_copy.stat().st_mode | stat.S_IEXEC)
            (resources / "repo_root.txt").write_text(str(REPO_ROOT), encoding="utf-8")
            (resources / "isolation_root.txt").write_text("../escape\n", encoding="utf-8")
            fake_home = tmp_path / "real-home"
            fake_home.mkdir()
            env = dict(os.environ)
            env["HOME"] = str(fake_home)
            env.pop(ISOLATION_ACTIVE_ENV, None)
            env.pop(ISOLATION_ROOT_ENV, None)
            env.pop(REAL_HOME_ENV, None)

            result = subprocess.run(
                ["bash", str(launcher_copy)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
                timeout=30,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Invalid launch isolation configuration", result.stderr)
            log = fake_home / "Library" / "Logs" / "SplitProbeDesigner" / "launcher.log"
            self.assertFalse(log.exists())

    def test_conflicting_inherited_root_is_rejected_before_log_write(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir).resolve()
            resources = tmp_path / "Test.app" / "Contents" / "Resources"
            resources.mkdir(parents=True)
            launcher_copy = resources / LAUNCHER.name
            helper_copy = resources / HELPER.name
            shutil.copy2(LAUNCHER, launcher_copy)
            shutil.copy2(HELPER, helper_copy)
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            helper_copy.chmod(helper_copy.stat().st_mode | stat.S_IEXEC)
            (resources / "repo_root.txt").write_text(str(REPO_ROOT), encoding="utf-8")
            real_home = tmp_path / "real-home"
            root = tmp_path / "root"
            conflict = tmp_path / "conflict"
            real_home.mkdir()
            root.mkdir()
            conflict.mkdir()
            (resources / "isolation_root.txt").write_text(f"{root}\n", encoding="utf-8")
            env = dict(os.environ)
            env["HOME"] = str(real_home)
            env[ISOLATION_ACTIVE_ENV] = "1"
            env[ISOLATION_ROOT_ENV] = str(conflict)

            result = subprocess.run(
                ["bash", str(launcher_copy)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
                timeout=30,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("conflicts with inherited environment", result.stderr)
            log = real_home / "Library" / "Logs" / "SplitProbeDesigner" / "launcher.log"
            self.assertFalse(log.exists())


if __name__ == "__main__":
    unittest.main()
