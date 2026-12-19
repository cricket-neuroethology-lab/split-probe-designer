from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SCRIPT = SCRIPTS_DIR / "install_ubuntu_launcher.sh"
UNINSTALL_SCRIPT = SCRIPTS_DIR / "uninstall_ubuntu_launcher.sh"
LAUNCHER_SCRIPT = SCRIPTS_DIR / "launch_split_probe_designer_linux.sh"
ENSURE_SCRIPT = SCRIPTS_DIR / "ensure_runtime_environment.sh"
ICON_ASSET = REPO_ROOT / "assets" / "app_icon" / "split_probe_designer_icon.png"

MACOS_INSTALL_SCRIPT = SCRIPTS_DIR / "install_macos_launcher.sh"
MACOS_LAUNCHER_SCRIPT = SCRIPTS_DIR / "launch_split_probe_designer.sh"
MACOS_UNINSTALL_SCRIPT = SCRIPTS_DIR / "uninstall_macos_launcher.sh"

REAL_ENV_NAME = "split-probe-designer"
NONEXISTENT_ENV_NAME = "split-probe-designer-p324-does-not-exist"

APP_ID = "split-probe-designer"
LINUX_LAUNCHER_NAME = "launch_split_probe_designer_linux.sh"

LINUX_SHELL_SCRIPTS = [INSTALL_SCRIPT, UNINSTALL_SCRIPT, LAUNCHER_SCRIPT, ENSURE_SCRIPT]

# [P324Q] This dev/CI machine may not be Linux. The installer/launcher's
# *shell logic* is portable POSIX bash and is meaningfully testable
# anywhere bash + the real conda environment are available -- what is
# NOT testable off real Linux hardware is genuine GNOME/Ubuntu desktop
# integration (Applications menu, search, Dock/Favorites, a live
# notification daemon). That gap is P324R (real-device validation), which
# is explicitly out of scope for this file and reported separately.
#
# To exercise the installer's own `uname -s == Linux` gate (and therefore
# the rest of its logic) even on a non-Linux dev machine, tests below
# that need to get past that gate prepend a fake `uname` shim reporting
# "Linux" to PATH. This does not fake conda, PyQt6, or any real tool --
# only the single `uname -s` string the installer branches on.
IS_REAL_LINUX = os.uname().sysname == "Linux"


def _strip_comments_and_heredoc_bodies(source: str) -> str:
    """See tests/test_p323_macos_launcher.py -- same rationale: strip '#'
    comment lines and heredoc bodies so substring safety checks don't
    false-positive on prose (e.g. a usage string mentioning "sudo")."""
    kept: list[str] = []
    in_heredoc = False
    heredoc_terminator = ""
    for line in source.splitlines():
        if in_heredoc:
            if line.strip() == heredoc_terminator:
                in_heredoc = False
            continue
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        heredoc_match = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
        if heredoc_match:
            in_heredoc = True
            heredoc_terminator = heredoc_match.group(1)
            continue
        kept.append(line)
    return "\n".join(kept)


def _fake_linux_env(home_dir: Path, fake_bin_dir: Path, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    """An isolated subprocess environment with HOME redirected to a
    throwaway directory and a fake `uname` shim (reporting Linux for
    `uname -s`, passing everything else through to the real `uname`)
    prepended to PATH -- see IS_REAL_LINUX docstring above. Also strips
    any XDG_* variables inherited from the real invoking shell so each
    test's XDG behavior is fully deliberate, not accidental."""
    fake_bin_dir.mkdir(parents=True, exist_ok=True)
    fake_uname = fake_bin_dir / "uname"
    # Delegates to the real uname by absolute path for anything other
    # than `-s` (calling plain "uname" here would recurse into this very
    # shim, since fake_bin_dir is prepended to PATH below).
    fake_uname.write_text(
        "#!/bin/bash\n"
        'if [ "$1" = "-s" ]; then\n'
        '  echo "Linux"\n'
        "else\n"
        '  /usr/bin/uname "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    fake_uname.chmod(fake_uname.stat().st_mode | stat.S_IEXEC)

    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    env["PATH"] = f"{fake_bin_dir}{os.pathsep}{env.get('PATH', '')}"
    for var in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        env.pop(var, None)
    if extra:
        env.update(extra)
    return env


@unittest.skipUnless(IS_REAL_LINUX or True, "shell syntax is host-independent")
class ShellSyntaxTests(unittest.TestCase):
    """[P324T/P324Q-21] bash -n on every new/reused Linux shell script.
    Pure syntax checking, so this runs on any host with bash."""

    def test_all_scripts_pass_bash_syntax_check(self) -> None:
        for script in LINUX_SHELL_SCRIPTS:
            with self.subTest(script=script.name):
                result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


class StaticSafetyTests(unittest.TestCase):
    """Regression guards that don't require running conda or a real
    Linux host at all."""

    def test_no_script_requires_sudo(self) -> None:
        # [P324Q-24]
        for script in [INSTALL_SCRIPT, UNINSTALL_SCRIPT, LAUNCHER_SCRIPT]:
            with self.subTest(script=script.name):
                code = _strip_comments_and_heredoc_bodies(script.read_text(encoding="utf-8"))
                self.assertNotIn("sudo", code)

    def test_installer_never_references_user_data_directory(self) -> None:
        destructive_commands = ("rm ", "rm\t", "mv ", "find ", "rmdir ")
        for script in [INSTALL_SCRIPT, UNINSTALL_SCRIPT]:
            with self.subTest(script=script.name):
                code = _strip_comments_and_heredoc_bodies(script.read_text(encoding="utf-8"))
                for line in code.splitlines():
                    if ".split-probe-designer" in line and any(cmd in line for cmd in destructive_commands):
                        self.fail(f"{script.name}: destructive-looking reference to user data dir: {line!r}")

    def test_launcher_has_no_interactive_shell_dependency(self) -> None:
        # [P324B, P324Q-9] Must never *execute* a dependency on
        # .bashrc/.profile/.zshrc or `conda activate` -- these only run
        # under an interactive shell, which a desktop-entry launch never
        # provides. Checked against code only (comments explaining this
        # very design decision legitimately mention these names as
        # prose, e.g. "does not depend on .bashrc/.profile/.zshrc").
        code = _strip_comments_and_heredoc_bodies(LAUNCHER_SCRIPT.read_text(encoding="utf-8"))
        for forbidden in (".bashrc", ".profile", ".zshrc", "conda activate", "source ~/"):
            self.assertNotIn(forbidden, code, f"launcher must not depend on {forbidden!r}")

    def test_installer_never_reimplements_conda_create_or_install(self) -> None:
        # [P324Q-25] The installer must delegate all create/repair
        # decisions to ensure_runtime_environment.sh (P322) -- never issue
        # its own `conda env create`/`conda install`/`conda env update`.
        code = _strip_comments_and_heredoc_bodies(INSTALL_SCRIPT.read_text(encoding="utf-8"))
        for forbidden in ("conda env create", "conda install ", "conda env update"):
            self.assertNotIn(forbidden, code)
        self.assertIn("ensure_runtime_environment.sh", INSTALL_SCRIPT.read_text(encoding="utf-8"))

    def test_installer_reuses_ensure_audit_output_without_second_audit(self) -> None:
        # [L1-B] The READY installer path must not spend time re-running
        # audit_runtime_environment.py after ensure_runtime_environment.sh
        # has already produced the authoritative machine-readable audit.
        code = _strip_comments_and_heredoc_bodies(INSTALL_SCRIPT.read_text(encoding="utf-8"))
        self.assertIn("ENSURE_OUTPUT=", code)
        self.assertIn("CONDA_EXECUTABLE=", code)
        self.assertNotIn("audit_runtime_environment.py\" --env-name", code)

    def test_installer_uses_version_pinned_isolated_environment(self) -> None:
        text = INSTALL_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('ENV_NAME="split-probe-designer-v2.1.0"', text)
        self.assertIn("environment-ubuntu-x86_64.yml", text)
        self.assertIn("--no-repair-existing", text)

    def test_desktop_exec_has_no_conda_activate_or_bashrc(self) -> None:
        # [P324I, P324Q-9] Static check on the installer's own Exec=
        # generation template -- it must only ever resolve to the
        # installed launcher script path, never a `bash -lc`/`conda
        # activate`/`source ~/.bashrc` wrapper.
        code = INSTALL_SCRIPT.read_text(encoding="utf-8")
        for forbidden in ("bash -lc", "conda activate", ".bashrc", "source ~/"):
            self.assertNotIn(forbidden, code)

    def test_linux_markers_do_not_leak_into_macos_launcher_files(self) -> None:
        # [P324Q-23/RC3-P3-FIX1] Linux desktop integration must remain out
        # of the macOS files. XDG roots are now intentionally set by the
        # macOS launcher's explicit isolation branch, so verify that narrow
        # contract instead of treating every XDG reference as Linux-only.
        macos_install = MACOS_INSTALL_SCRIPT.read_text(encoding="utf-8")
        macos_launcher = MACOS_LAUNCHER_SCRIPT.read_text(encoding="utf-8")
        macos_uninstall = MACOS_UNINSTALL_SCRIPT.read_text(encoding="utf-8")
        # macOS-specific markers must still be present...
        self.assertIn("CFBundleExecutable", macos_install)
        self.assertIn("Contents/MacOS", macos_launcher.replace('"', ""))
        self.assertIn("org.cricketneuroethology.split-probe-designer", macos_uninstall)
        # ...and no Linux desktop concepts should have leaked in.
        for linux_marker in (".desktop", "zenity", "notify-send"):
            self.assertNotIn(linux_marker, macos_install)
            self.assertNotIn(linux_marker, macos_launcher)
            self.assertNotIn(linux_marker, macos_uninstall)

        isolation_branch = macos_launcher.index('if [ -f "${ISOLATION_CONFIG}" ]')
        normal_mode_branch = macos_launcher.index(
            'elif [ -n "${SPLIT_PROBE_DESIGNER_ISOLATION:-}" ]',
            isolation_branch,
        )
        isolated_body = macos_launcher[isolation_branch:normal_mode_branch]
        for xdg_marker in ("XDG_DATA_HOME", "XDG_STATE_HOME"):
            self.assertNotIn(xdg_marker, macos_install)
            self.assertIn(xdg_marker, isolated_body)
            self.assertNotIn(xdg_marker, macos_uninstall)


class CondaExeDiscoveryTests(unittest.TestCase):
    """[P324O-4] find_conda_candidates() must consult CONDA_EXE."""

    def test_conda_exe_env_var_is_included_as_a_candidate(self) -> None:
        import sys

        sys.path.insert(0, str(REPO_ROOT / "src"))
        from split_probe_designer.external import tool_resolver

        old_conda_exe = os.environ.get("CONDA_EXE")
        try:
            os.environ["CONDA_EXE"] = "/nonexistent/from/CONDA_EXE/conda"
            candidates = tool_resolver.find_conda_candidates()
            self.assertIn(Path("/nonexistent/from/CONDA_EXE/conda"), candidates)
        finally:
            if old_conda_exe is None:
                os.environ.pop("CONDA_EXE", None)
            else:
                os.environ["CONDA_EXE"] = old_conda_exe


class InstallFailureTests(unittest.TestCase):
    """[P324Q-15] Environment not READY -> no .desktop entry is created."""

    def test_missing_environment_prevents_desktop_entry_creation(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)

            # Deliberately --non-interactive WITHOUT --yes: nothing may be
            # confirmed, so this must report MISSING and stop without
            # ever actually creating a real conda environment.
            result = subprocess.run(
                [
                    "bash",
                    str(INSTALL_SCRIPT),
                    "--non-interactive",
                    "--env-name",
                    NONEXISTENT_ENV_NAME,
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            self.assertNotEqual(result.returncode, 0)
            desktop_file = home_dir / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
            self.assertFalse(desktop_file.exists())


class LauncherRepoMovedTests(unittest.TestCase):
    """A launcher copy whose repo_root.txt points at a nonexistent path
    must fail with an explicit, actionable error -- never a confusing
    downstream failure -- and must never attempt to launch anything."""

    def test_missing_repository_yields_explicit_error(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)

            launcher_dir = tmp_path / "installed_launcher"
            launcher_dir.mkdir()
            launcher_copy = launcher_dir / LINUX_LAUNCHER_NAME
            launcher_copy.write_text(LAUNCHER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            (launcher_dir / "repo_root.txt").write_text(
                str(tmp_path / "this-repo-does-not-exist"), encoding="utf-8"
            )

            result = subprocess.run(
                ["bash", str(launcher_copy)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Repository moved or no longer exists", result.stderr)

            log_file = home_dir / ".local" / "state" / "split-probe-designer" / "launcher.log"
            self.assertTrue(log_file.exists(), "launcher log was not created")
            self.assertIn("Repository moved or no longer exists", log_file.read_text(encoding="utf-8"))


class NotificationFailureTests(unittest.TestCase):
    """[P324D, P324Q-20] With neither zenity nor notify-send available,
    failure must still be explicit (non-zero exit, log written) -- the
    launcher must never crash trying to notify."""

    def test_missing_repository_fails_explicitly_without_notification_tools(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            # A minimal PATH containing only bash's own dependencies plus
            # the fake uname shim -- specifically excluding zenity and
            # notify-send (neither is on this dev machine's PATH anyway,
            # but this asserts the absence explicitly/deliberately rather
            # than relying on incidental dev-machine state).
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)
            for tool in ("zenity", "notify-send"):
                probe = subprocess.run(["bash", "-c", f"command -v {tool}"], capture_output=True, env=env)
                self.assertNotEqual(probe.returncode, 0, f"{tool} unexpectedly found on PATH for this test")

            launcher_dir = tmp_path / "installed_launcher"
            launcher_dir.mkdir()
            launcher_copy = launcher_dir / LINUX_LAUNCHER_NAME
            launcher_copy.write_text(LAUNCHER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            (launcher_dir / "repo_root.txt").write_text(
                str(tmp_path / "this-repo-does-not-exist"), encoding="utf-8"
            )

            result = subprocess.run(
                ["bash", str(launcher_copy)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Repository moved or no longer exists", result.stderr)


@unittest.skipUnless(IS_REAL_LINUX, "real Ubuntu/Linux installer acceptance requires a Linux host")
class RealInstallTests(unittest.TestCase):
    """Uses the real, already-validated 'split-probe-designer' conda
    environment (READY -- confirmed by P322's own real-env audit), so
    ensure_runtime_environment.sh resolves immediately without creating
    or modifying anything. Installs under an isolated HOME (default XDG
    locations resolve under it), never the real
    ~/.local/share/split-probe-designer. Shared across assertions via
    setUpClass because each real install involves several `conda run`
    probes (audit + icon resize) and is not free.

    Runs the real installer logic end-to-end (including a real `conda
    run` icon resize through the actual conda environment) -- the only
    thing faked is the single `uname -s` string the installer's OS gate
    branches on (see IS_REAL_LINUX docstring above). This is a logic-level
    test, not a substitute for P324R's real-Ubuntu-hardware validation."""

    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise unittest.SkipTest(
                f"'{REAL_ENV_NAME}' conda environment is not READY on this machine "
                f"(exit {result.returncode}); skipping real-install tests."
            )

        cls._tmp_dir = TemporaryDirectory()
        tmp_path = Path(cls._tmp_dir.name)
        cls.home_dir = tmp_path / "home"
        cls.home_dir.mkdir(parents=True)
        cls.fake_bin_dir = tmp_path / "fakebin"
        cls.env = _fake_linux_env(cls.home_dir, cls.fake_bin_dir)

        cls.data_home = cls.home_dir / ".local" / "share"
        cls.state_home = cls.home_dir / ".local" / "state"
        cls.launcher_dir = cls.data_home / APP_ID
        cls.desktop_file = cls.data_home / "applications" / f"{APP_ID}.desktop"
        cls.icon_base_dir = cls.data_home / "icons" / "hicolor"

        cls.first_install = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            env=cls.env,
            timeout=180,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def test_install_succeeds(self) -> None:
        self.assertEqual(self.first_install.returncode, 0, self.first_install.stdout + self.first_install.stderr)
        self.assertTrue(self.launcher_dir.exists())
        self.assertTrue(self.desktop_file.exists())

    def test_default_xdg_data_home_used_when_unset(self) -> None:
        # [P324Q-1]
        self.assertTrue(str(self.launcher_dir).endswith(f"/.local/share/{APP_ID}"))
        self.assertTrue(self.desktop_file.exists())

    def test_repo_root_config_generated_correctly(self) -> None:
        # [P324Q-4]
        repo_root_file = self.launcher_dir / "repo_root.txt"
        self.assertTrue(repo_root_file.exists())
        self.assertEqual(repo_root_file.read_text(encoding="utf-8").strip(), str(REPO_ROOT))

    def test_environment_name_config_generated_correctly(self) -> None:
        env_name_file = self.launcher_dir / "env_name.txt"
        self.assertTrue(env_name_file.exists())
        self.assertEqual(env_name_file.read_text(encoding="utf-8").strip(), REAL_ENV_NAME)

    def test_launcher_executable(self) -> None:
        # [P324Q-6]
        launcher_path = self.launcher_dir / LINUX_LAUNCHER_NAME
        self.assertTrue(launcher_path.exists())
        self.assertTrue(os.access(launcher_path, os.X_OK))

    def test_desktop_entry_required_keys_present(self) -> None:
        # [P324Q-7,10,11]
        text = self.desktop_file.read_text(encoding="utf-8")
        for line in (
            "[Desktop Entry]",
            "Version=1.0",
            "Type=Application",
            "Name=Split Probe Designer",
            f"Icon={APP_ID}",
            "Terminal=false",
            "Categories=Science;",
            "StartupNotify=true",
        ):
            self.assertIn(line, text)

    def test_exec_is_absolute_installed_launcher_path(self) -> None:
        # [P324Q-8]
        text = self.desktop_file.read_text(encoding="utf-8")
        exec_line = next(line for line in text.splitlines() if line.startswith("Exec="))
        exec_value = exec_line[len("Exec=") :].strip().strip('"')
        self.assertEqual(exec_value, str(self.launcher_dir / LINUX_LAUNCHER_NAME))
        self.assertTrue(Path(exec_value).is_absolute())

    def test_desktop_readable_and_icon_readable(self) -> None:
        # [P324N]
        self.assertTrue(os.access(self.desktop_file, os.R_OK))
        icon_path = self.icon_base_dir / "512x512" / "apps" / f"{APP_ID}.png"
        self.assertTrue(os.access(icon_path, os.R_OK))

    def test_canonical_icon_source_exists(self) -> None:
        # [P324Q-12]
        self.assertTrue(ICON_ASSET.exists())

    def test_installed_png_generated_at_all_required_sizes(self) -> None:
        # [P324Q-13]
        for size in (512, 256, 128, 64):
            png_path = self.icon_base_dir / f"{size}x{size}" / "apps" / f"{APP_ID}.png"
            self.assertTrue(png_path.exists(), f"missing icon at {size}x{size}")
            self.assertGreater(png_path.stat().st_size, 0)
            info = subprocess.run(
                ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(png_path)],
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
            self.assertIn(f"pixelWidth: {size}", info)
            self.assertIn(f"pixelHeight: {size}", info)

    def test_installer_never_references_downloads_path(self) -> None:
        stripped = _strip_comments_and_heredoc_bodies(INSTALL_SCRIPT.read_text(encoding="utf-8"))
        self.assertNotIn("Downloads", stripped)

    def test_reinstall_is_safe_and_replaces_stale_content(self) -> None:
        # [P324Q-16]
        stale_marker = self.launcher_dir / "stale_leftover.txt"
        stale_marker.write_text("stale", encoding="utf-8")

        second_install = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=180,
        )
        self.assertEqual(second_install.returncode, 0, second_install.stdout + second_install.stderr)
        self.assertFalse(stale_marker.exists(), "reinstall must fully replace the launcher directory")
        self.assertTrue((self.launcher_dir / LINUX_LAUNCHER_NAME).exists())

    def test_launcher_reaches_conda_run_stage_when_repo_root_valid(self) -> None:
        # End-to-end smoke test of the *installed* launcher copy (not the
        # repo source) -- runs the audit and reaches the `conda run`
        # launch-command line in the log, then is killed before the GUI
        # actually opens (this test never waits for/opens the real GUI).
        log_file = self.state_home / "split-probe-designer" / "launcher.log"
        if log_file.exists():
            log_file.unlink()
        proc = subprocess.Popen(
            ["bash", str(self.launcher_dir / LINUX_LAUNCHER_NAME)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self.env,
            start_new_session=True,
        )
        try:
            deadline = time.time() + 20
            found = False
            while time.time() < deadline:
                if log_file.exists() and "launch command:" in log_file.read_text(encoding="utf-8"):
                    found = True
                    break
                time.sleep(0.5)
            self.assertTrue(found, "launcher never reached the conda run launch-command stage")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=10)
                except ProcessLookupError:
                    pass
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=10)


@unittest.skipUnless(IS_REAL_LINUX, "real Ubuntu/Linux installer acceptance requires a Linux host")
class RealInstallSpacesTests(unittest.TestCase):
    """[P324Q-5] A dedicated, isolated HOME containing a space in its
    path -- kept separate from RealInstallTests' shared fixture so the
    space is deliberately exercised end-to-end through the real
    installer, not just asserted statically."""

    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise unittest.SkipTest(f"'{REAL_ENV_NAME}' conda environment is not READY on this machine")

        cls._tmp_dir = TemporaryDirectory()
        tmp_path = Path(cls._tmp_dir.name)
        cls.home_dir = tmp_path / "Home With Spaces"
        cls.home_dir.mkdir(parents=True)
        cls.fake_bin_dir = tmp_path / "fake bin"
        cls.env = _fake_linux_env(cls.home_dir, cls.fake_bin_dir)

        cls.install_result = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            env=cls.env,
            timeout=180,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def test_install_succeeds_with_space_in_home_path(self) -> None:
        self.assertIn(" ", str(self.home_dir))
        self.assertEqual(self.install_result.returncode, 0, self.install_result.stdout + self.install_result.stderr)
        desktop_file = self.home_dir / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
        self.assertTrue(desktop_file.exists())

    def test_exec_line_is_correctly_quoted(self) -> None:
        desktop_file = self.home_dir / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
        text = desktop_file.read_text(encoding="utf-8")
        exec_line = next(line for line in text.splitlines() if line.startswith("Exec="))
        launcher_path = self.home_dir / ".local" / "share" / APP_ID / LINUX_LAUNCHER_NAME
        self.assertEqual(exec_line, f'Exec="{launcher_path}"')


@unittest.skipUnless(IS_REAL_LINUX, "real Ubuntu/Linux installer acceptance requires a Linux host")
class XdgOverrideTests(unittest.TestCase):
    """[P324Q-2,3] Explicit XDG_DATA_HOME / XDG_STATE_HOME overrides are
    honored instead of the defaults."""

    def test_explicit_xdg_data_home_is_used(self) -> None:
        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            self.skipTest(f"'{REAL_ENV_NAME}' conda environment is not READY on this machine")

        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            custom_data_home = tmp_path / "custom-xdg-data"
            env = _fake_linux_env(home_dir, fake_bin_dir, extra={"XDG_DATA_HOME": str(custom_data_home)})

            result = subprocess.run(
                ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
                capture_output=True,
                text=True,
                env=env,
                timeout=180,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((custom_data_home / APP_ID / LINUX_LAUNCHER_NAME).exists())
            self.assertTrue((custom_data_home / "applications" / f"{APP_ID}.desktop").exists())
            # Default location must NOT have been used.
            self.assertFalse((home_dir / ".local" / "share" / APP_ID).exists())

    def test_default_xdg_state_home_used_for_log_when_unset(self) -> None:
        # [P324Q-3, P324C] Exercised via the launcher directly (logging is
        # a launch-time concern, not an install-time one).
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)

            launcher_dir = tmp_path / "installed_launcher"
            launcher_dir.mkdir()
            launcher_copy = launcher_dir / LINUX_LAUNCHER_NAME
            launcher_copy.write_text(LAUNCHER_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            (launcher_dir / "repo_root.txt").write_text(str(tmp_path / "no-such-repo"), encoding="utf-8")

            subprocess.run(["bash", str(launcher_copy)], capture_output=True, text=True, env=env, timeout=30)
            expected_log = home_dir / ".local" / "state" / "split-probe-designer" / "launcher.log"
            self.assertTrue(expected_log.exists())


@unittest.skipUnless(IS_REAL_LINUX, "real Ubuntu/Linux installer acceptance requires a Linux host")
class DesktopFileValidateTests(unittest.TestCase):
    """[P324Q-22] If desktop-file-validate is available, the installed
    entry must PASS it. Skipped (not failed) when the tool isn't
    installed on this machine -- it is optional tooling per the ticket."""

    def test_desktop_file_validate_passes_when_available(self) -> None:
        import shutil as _shutil

        if _shutil.which("desktop-file-validate") is None:
            self.skipTest("desktop-file-validate not installed on this machine")

        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            self.skipTest(f"'{REAL_ENV_NAME}' conda environment is not READY on this machine")

        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)

            result = subprocess.run(
                ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
                capture_output=True,
                text=True,
                env=env,
                timeout=180,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("desktop-file-validate: PASS", result.stdout)


@unittest.skipUnless(IS_REAL_LINUX, "real Ubuntu/Linux installer acceptance requires a Linux host")
class UninstallTests(unittest.TestCase):
    """[P324Q-17,18] Uninstall removes only the launcher dir, .desktop
    entry, and installed icons -- never the repo, env, user data, launcher
    log, or canonical repo icon."""

    def test_uninstall_removes_only_launcher_desktop_and_icons(self) -> None:
        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            self.skipTest(f"'{REAL_ENV_NAME}' conda environment is not READY on this machine")

        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            fake_bin_dir = tmp_path / "fakebin"
            env = _fake_linux_env(home_dir, fake_bin_dir)

            install_result = subprocess.run(
                ["bash", str(INSTALL_SCRIPT), "--yes", "--non-interactive", "--env-name", REAL_ENV_NAME],
                capture_output=True,
                text=True,
                env=env,
                timeout=180,
            )
            self.assertEqual(install_result.returncode, 0, install_result.stdout + install_result.stderr)

            # A user-data marker that must survive uninstall untouched.
            user_data_dir = home_dir / ".split-probe-designer"
            user_data_dir.mkdir(parents=True)
            (user_data_dir / "marker.txt").write_text("keep me", encoding="utf-8")
            # Launcher log must also survive.
            log_file = home_dir / ".local" / "state" / "split-probe-designer" / "launcher.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("keep me too", encoding="utf-8")

            uninstall_result = subprocess.run(
                ["bash", str(UNINSTALL_SCRIPT)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(uninstall_result.returncode, 0, uninstall_result.stdout + uninstall_result.stderr)

            data_home = home_dir / ".local" / "share"
            self.assertFalse((data_home / APP_ID).exists())
            self.assertFalse((data_home / "applications" / f"{APP_ID}.desktop").exists())
            for size in (512, 256, 128, 64):
                self.assertFalse((data_home / "icons" / "hicolor" / f"{size}x{size}" / "apps" / f"{APP_ID}.png").exists())

            # Untouched:
            self.assertTrue(user_data_dir.exists())
            self.assertEqual((user_data_dir / "marker.txt").read_text(encoding="utf-8"), "keep me")
            self.assertTrue(log_file.exists())
            self.assertEqual(log_file.read_text(encoding="utf-8"), "keep me too")
            self.assertTrue(ICON_ASSET.exists(), "canonical repo icon must never be touched by uninstall")
            self.assertTrue((REPO_ROOT / "scripts" / "launch_app.py").exists(), "repo must be untouched")


if __name__ == "__main__":
    unittest.main()
