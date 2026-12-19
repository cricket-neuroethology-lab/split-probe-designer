from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
INSTALL_SCRIPT = SCRIPTS_DIR / "install_macos_launcher.sh"
UNINSTALL_SCRIPT = SCRIPTS_DIR / "uninstall_macos_launcher.sh"
LAUNCHER_SCRIPT = SCRIPTS_DIR / "launch_split_probe_designer.sh"
ENSURE_SCRIPT = SCRIPTS_DIR / "ensure_runtime_environment.sh"
NATIVE_LAUNCHER_SOURCE = REPO_ROOT / "launcher" / "macos" / "native_launcher.c"
ICON_ASSET = REPO_ROOT / "assets" / "app_icon" / "split_probe_designer_icon.png"
ICON_ASSET_SHA256 = "7bde1d94dd226bbb1c0c896998b2d49247d508d33fc81aaac600a68f644c95b5"

REAL_ENV_NAME = "split-probe-designer-v2.1.0"
NONEXISTENT_ENV_NAME = "split-probe-designer-p323-does-not-exist"

SHELL_SCRIPTS = [INSTALL_SCRIPT, UNINSTALL_SCRIPT, LAUNCHER_SCRIPT, ENSURE_SCRIPT]
# [P323R-13] Files that must never contain a Rosetta/x86_64/Universal-2
# workaround string.
ROSETTA_AUDITED_FILES = SHELL_SCRIPTS + [NATIVE_LAUNCHER_SOURCE]


def _strip_comments_and_heredoc_bodies(source: str) -> str:
    """Returns only the lines that are actually executed shell code: drops
    '#' comment lines and the *body* of any heredoc (e.g. `usage()`'s
    `cat <<'EOF' ... EOF` help text), since prose describing what a script
    does/doesn't do would otherwise produce false positives in substring
    based safety checks (e.g. a usage string that says "no sudo required"
    contains the word "sudo")."""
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


def _isolated_home_env(home_dir: Path) -> dict[str, str]:
    """A subprocess environment with HOME redirected to a throwaway
    directory, so tests never write into the real user's
    ~/Library/Logs/SplitProbeDesigner or otherwise touch real machine
    state."""
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    # The application launcher deliberately refuses inherited qualification
    # isolation. Keep the launcher subprocess contract independent from the
    # parent test runner's data-root isolation.
    env.pop("SPLIT_PROBE_DESIGNER_ISOLATION", None)
    env.pop("SPLIT_PROBE_DESIGNER_DATA_ROOT", None)
    return env


def _assert_canonical_icon_provenance(test_case: unittest.TestCase, icon_path: Path) -> None:
    test_case.assertTrue(icon_path.is_file(), f"canonical icon asset missing: {icon_path}")
    icon_bytes = icon_path.read_bytes()
    test_case.assertTrue(icon_bytes.startswith(b"\x89PNG\r\n\x1a\n"), "canonical icon is not PNG")
    test_case.assertEqual(hashlib.sha256(icon_bytes).hexdigest(), ICON_ASSET_SHA256)


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class ShellSyntaxTests(unittest.TestCase):
    """[P323L-14] bash -n on every new/reused shell script."""

    def test_all_scripts_pass_bash_syntax_check(self) -> None:
        for script in SHELL_SCRIPTS:
            with self.subTest(script=script.name):
                result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class StaticSafetyTests(unittest.TestCase):
    """Regression guards that don't require running conda at all."""

    def test_no_script_requires_sudo(self) -> None:
        # [P323L-13]
        for script in [INSTALL_SCRIPT, UNINSTALL_SCRIPT, LAUNCHER_SCRIPT]:
            with self.subTest(script=script.name):
                code = _strip_comments_and_heredoc_bodies(script.read_text(encoding="utf-8"))
                self.assertNotIn("sudo", code)

    def test_installer_never_references_user_data_directory(self) -> None:
        # [P323L-11, static half] Neither the installer nor the uninstaller
        # performs a *file operation* (rm/mv/find/cp/etc.) that mentions
        # the user data directory name. A bare mention is fine and
        # expected: e.g. the bundle identifier
        # "org.cricketneuroethology.split-probe-designer" contains
        # ".split-probe-designer" as a harmless substring, and
        # uninstall_macos_launcher.sh's own "Untouched: ...
        # ~/.split-probe-designer ..." message *reassures* the reader
        # rather than acting on it.
        destructive_commands = ("rm ", "rm\t", "mv ", "find ", "rmdir ")
        for script in [INSTALL_SCRIPT, UNINSTALL_SCRIPT]:
            with self.subTest(script=script.name):
                code = _strip_comments_and_heredoc_bodies(script.read_text(encoding="utf-8"))
                for line in code.splitlines():
                    if ".split-probe-designer" in line and any(cmd in line for cmd in destructive_commands):
                        self.fail(f"{script.name}: destructive-looking reference to user data dir: {line!r}")

    def test_key_variables_are_always_double_quoted(self) -> None:
        # [P323L-3] Static stand-in for "conda path with spaces": every
        # reference to variables that can legitimately contain a space
        # (paths) must be double-quoted, or invocation would break apart
        # on whitespace regardless of which real conda install produced
        # the path.
        risky_vars = (
            "CONDA_EXECUTABLE",
            "REPO_ROOT",
            "GUI_ENTRY",
            "APP_BUNDLE",
            "INSTALL_DIR",
            "STAGING_DIR",
            "BOOTSTRAP_PYTHON",
        )
        for script in [INSTALL_SCRIPT, LAUNCHER_SCRIPT]:
            source = script.read_text(encoding="utf-8")
            for var in risky_vars:
                unquoted = f"${var}"  # bare $VAR, not ${VAR} and not "${VAR}"
                # every occurrence of the variable must be inside ${...}
                # AND (when used as a command argument) wrapped in quotes;
                # a cheap, effective proxy check: the bare unbraced form
                # must never appear at all in these scripts.
                self.assertNotIn(unquoted, source, f"{script.name} uses unquoted/unbraced ${var}")


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class InstallFailureTests(unittest.TestCase):
    """[P323L-5] Environment not READY -> no bundle is created. Uses a
    nonexistent env name so this resolves quickly (MISSING short-circuits
    before any `conda run` probing) and never touches the real
    split-probe-designer environment."""

    def test_missing_environment_prevents_bundle_creation(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            install_dir = Path(tmp_dir) / "Applications"
            home_dir = Path(tmp_dir) / "home"
            home_dir.mkdir()
            # Deliberately --non-interactive WITHOUT --yes: nothing may be
            # confirmed, so this must report MISSING and stop without ever
            # actually creating a (real, disk- and time-consuming) conda
            # environment -- passing --yes here would make the installer
            # genuinely create NONEXISTENT_ENV_NAME for real.
            result = subprocess.run(
                [
                    "bash",
                    str(INSTALL_SCRIPT),
                    "--non-interactive",
                    "--env-name",
                    NONEXISTENT_ENV_NAME,
                    "--install-dir",
                    str(install_dir),
                ],
                capture_output=True,
                text=True,
                env=_isolated_home_env(home_dir),
                timeout=60,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((install_dir / "Split Probe Designer.app").exists())


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class LauncherRepoMovedTests(unittest.TestCase):
    """[P323L-6] A launcher copy whose repo_root.txt points at a
    nonexistent path must fail with an explicit, actionable error --
    never a confusing downstream failure -- and must never attempt to
    launch anything."""

    def test_missing_repository_yields_explicit_error(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            home_dir = Path(tmp_dir) / "home"
            home_dir.mkdir()
            bundle_macos = Path(tmp_dir) / "Fake.app" / "Contents" / "MacOS"
            bundle_resources = Path(tmp_dir) / "Fake.app" / "Contents" / "Resources"
            bundle_macos.mkdir(parents=True)
            bundle_resources.mkdir(parents=True)
            launcher_copy = bundle_macos / "split-probe-designer"
            shutil.copy(LAUNCHER_SCRIPT, launcher_copy)
            launcher_copy.chmod(launcher_copy.stat().st_mode | stat.S_IEXEC)
            (bundle_resources / "repo_root.txt").write_text(
                str(Path(tmp_dir) / "this-repo-does-not-exist"), encoding="utf-8"
            )

            result = subprocess.run(
                [str(launcher_copy)],
                capture_output=True,
                text=True,
                env=_isolated_home_env(home_dir),
                timeout=30,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Repository moved or no longer exists", result.stderr)

            log_file = home_dir / "Library" / "Logs" / "SplitProbeDesigner" / "launcher.log"
            self.assertTrue(log_file.exists(), "launcher log was not created")
            self.assertIn("Repository moved or no longer exists", log_file.read_text(encoding="utf-8"))


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class RealInstallTests(unittest.TestCase):
    """Uses the real, already-validated 'split-probe-designer-v2.1.0' conda
    environment (READY -- confirmed by P322's own real-env audit), so
    ensure_runtime_environment.sh resolves immediately without creating
    or modifying anything. Installs to an isolated temp --install-dir
    (never the real ~/Applications) and an isolated HOME (never the real
    ~/Library/Logs). Shared across assertions via setUpClass because each
    real audit involves several `conda run` probes and is not free."""

    @classmethod
    def setUpClass(cls) -> None:
        if os.uname().sysname != "Darwin":
            raise unittest.SkipTest("macOS-only")
        result = subprocess.run(
            ["bash", str(ENSURE_SCRIPT), "--env-name", REAL_ENV_NAME],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise unittest.SkipTest(
                f"'{REAL_ENV_NAME}' conda environment is not READY on this machine "
                f"(exit {result.returncode}); skipping real-install tests. "
                f"See P322/scripts/audit_runtime_environment.py."
            )

        cls._tmp_dir = TemporaryDirectory()
        tmp_path = Path(cls._tmp_dir.name)
        # [P323L-2] Deliberately include a space in the install path.
        cls.install_dir = tmp_path / "Install Target With Spaces" / "Applications"
        cls.home_dir = tmp_path / "home"
        cls.home_dir.mkdir(parents=True)
        cls.env = _isolated_home_env(cls.home_dir)

        cls.first_install = subprocess.run(
            [
                "bash",
                str(INSTALL_SCRIPT),
                "--yes",
                "--non-interactive",
                "--env-name",
                REAL_ENV_NAME,
                "--install-dir",
                str(cls.install_dir),
            ],
            capture_output=True,
            text=True,
            env=cls.env,
            timeout=120,
        )
        cls.app_bundle = cls.install_dir / "Split Probe Designer.app"

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def test_install_succeeds(self) -> None:
        self.assertEqual(self.first_install.returncode, 0, self.first_install.stdout + self.first_install.stderr)
        self.assertTrue(self.app_bundle.exists())

    def test_repo_root_config_generated_correctly(self) -> None:
        # [P323L-1]
        repo_root_file = self.app_bundle / "Contents" / "Resources" / "repo_root.txt"
        self.assertTrue(repo_root_file.exists())
        self.assertEqual(repo_root_file.read_text(encoding="utf-8").strip(), str(REPO_ROOT))

    def test_install_path_with_spaces_handled(self) -> None:
        # [P323L-2]
        self.assertIn(" ", str(self.install_dir))
        self.assertTrue(self.app_bundle.exists())

    def test_info_plist_required_keys_present(self) -> None:
        # [P323L-8, P323R-13-10] CFBundleIconFile added by P323R.
        plist_text = (self.app_bundle / "Contents" / "Info.plist").read_text(encoding="utf-8")
        for key in (
            "CFBundleName",
            "CFBundleDisplayName",
            "CFBundleIdentifier",
            "CFBundleVersion",
            "CFBundleShortVersionString",
            "CFBundleExecutable",
            "CFBundleIconFile",
            "CFBundlePackageType",
            "NSHighResolutionCapable",
        ):
            self.assertIn(f"<key>{key}</key>", plist_text)

    def test_native_executable_is_arm64_macho_not_a_script(self) -> None:
        # [P323R-13: 1,2,3] CFBundleExecutable must be a real Mach-O binary
        # (not the shell script directly), and on this arm64 host it must
        # be an arm64 build -- never x86_64/Universal 2.
        executable = self.app_bundle / "Contents" / "MacOS" / "split-probe-designer"
        file_output = subprocess.run(
            ["file", str(executable)], capture_output=True, text=True, timeout=10
        ).stdout
        self.assertIn("Mach-O", file_output)
        self.assertIn("arm64", file_output)
        self.assertNotIn("shell script", file_output)
        # A shell script would start with "#!"; a Mach-O binary never does.
        with executable.open("rb") as fh:
            magic = fh.read(2)
        self.assertNotEqual(magic, b"#!")

    def test_icns_present_in_resources(self) -> None:
        # [P323R-13: 9,11]
        icns_path = self.app_bundle / "Contents" / "Resources" / "SplitProbeDesigner.icns"
        self.assertTrue(icns_path.exists())
        self.assertGreater(icns_path.stat().st_size, 0)
        file_output = subprocess.run(
            ["file", str(icns_path)], capture_output=True, text=True, timeout=10
        ).stdout
        self.assertIn("icon", file_output.lower())

    def test_iconset_dimensions_are_correct(self) -> None:
        # [P323R-13-12] Round-trip the installed .icns back into a PNG
        # iconset (iconutil -c iconset) and check every required image is
        # present and exactly square at its expected pixel size.
        icns_path = self.app_bundle / "Contents" / "Resources" / "SplitProbeDesigner.icns"
        with TemporaryDirectory() as tmp_dir:
            out_iconset = Path(tmp_dir) / "roundtrip.iconset"
            result = subprocess.run(
                ["iconutil", "-c", "iconset", str(icns_path), "-o", str(out_iconset)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            expected_sizes = {
                "icon_16x16.png": 16,
                "icon_16x16@2x.png": 32,
                "icon_32x32.png": 32,
                "icon_32x32@2x.png": 64,
                "icon_128x128.png": 128,
                "icon_128x128@2x.png": 256,
                "icon_256x256.png": 256,
                "icon_256x256@2x.png": 512,
                "icon_512x512.png": 512,
                "icon_512x512@2x.png": 1024,
            }
            for name, expected_px in expected_sizes.items():
                png_path = out_iconset / name
                self.assertTrue(png_path.exists(), f"missing {name} in round-tripped iconset")
                info = subprocess.run(
                    ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(png_path)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                ).stdout
                self.assertIn(f"pixelWidth: {expected_px}", info)
                self.assertIn(f"pixelHeight: {expected_px}", info)

    def test_native_launcher_execs_bundled_shell_launcher(self) -> None:
        # [P323R-13-20] Running the installed native executable directly
        # must reach the bundled shell launcher (confirmed via its log
        # output) rather than failing to locate/exec it. Killed early so
        # this test never waits for (or opens) the real GUI.
        log_file = self.home_dir / "Library" / "Logs" / "SplitProbeDesigner" / "launcher.log"
        if log_file.exists():
            log_file.unlink()
        executable = self.app_bundle / "Contents" / "MacOS" / "split-probe-designer"
        proc = subprocess.Popen(
            [str(executable)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self.env,
        )
        try:
            import time

            deadline = time.time() + 15
            found = False
            while time.time() < deadline:
                if log_file.exists() and "bootstrap python:" in log_file.read_text(encoding="utf-8"):
                    found = True
                    break
                time.sleep(0.5)
            self.assertTrue(
                found,
                "native launcher never reached the bundled shell launcher's "
                "'bootstrap python:' log line within 15s",
            )
        finally:
            proc.kill()
            proc.wait(timeout=10)

    def test_executable_has_execute_permission(self) -> None:
        # [P323L-9]
        executable = self.app_bundle / "Contents" / "MacOS" / "split-probe-designer"
        self.assertTrue(executable.exists())
        mode = executable.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR)

    def test_user_data_directory_untouched(self) -> None:
        # [P323L-11] The isolated HOME's ~/.split-probe-designer must not
        # have been created by the installer (no code path references it).
        fake_user_data = self.home_dir / ".split-probe-designer"
        self.assertFalse(fake_user_data.exists())

    def test_reinstall_is_safe_and_updates_bundle(self) -> None:
        # [P323L-12] Reinstalling must succeed again and leave no stray
        # staging artifacts behind in the install directory.
        second_install = subprocess.run(
            [
                "bash",
                str(INSTALL_SCRIPT),
                "--yes",
                "--non-interactive",
                "--env-name",
                REAL_ENV_NAME,
                "--install-dir",
                str(self.install_dir),
            ],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=120,
        )
        self.assertEqual(second_install.returncode, 0, second_install.stdout + second_install.stderr)
        self.assertTrue(self.app_bundle.exists())
        leftovers = [p for p in self.install_dir.iterdir() if p.name != "Split Probe Designer.app"]
        self.assertEqual(leftovers, [], f"unexpected leftovers in install dir: {leftovers}")

    def test_uninstall_removes_only_the_app_bundle(self) -> None:
        # [P323L-10] Create a sentinel file elsewhere in the install
        # directory to prove the uninstaller does not touch anything else.
        sentinel = self.install_dir / "unrelated_user_file.txt"
        sentinel.write_text("do not delete me", encoding="utf-8")
        self.addCleanup(lambda: sentinel.unlink(missing_ok=True))

        result = subprocess.run(
            ["bash", str(UNINSTALL_SCRIPT), "--install-dir", str(self.install_dir)],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.install_dir / "Split Probe Designer.app").exists())
        self.assertTrue(sentinel.exists(), "uninstaller removed something other than the .app bundle")

        # Restore the bundle for any later test in this class (tests may
        # run in any order under some runners).
        reinstall = subprocess.run(
            [
                "bash",
                str(INSTALL_SCRIPT),
                "--yes",
                "--non-interactive",
                "--env-name",
                REAL_ENV_NAME,
                "--install-dir",
                str(self.install_dir),
            ],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=120,
        )
        self.assertEqual(reinstall.returncode, 0, reinstall.stdout + reinstall.stderr)


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class IconAssetTests(unittest.TestCase):
    """[P323R-1] Canonical icon source lives in the repository; the
    installer never depends on ~/Downloads at runtime."""

    def test_canonical_icon_asset_exists(self) -> None:
        # [P323R-13-7]
        self.assertTrue(ICON_ASSET.exists(), f"canonical icon asset missing: {ICON_ASSET}")
        self.assertGreater(ICON_ASSET.stat().st_size, 0)

    def test_canonical_icon_is_a_valid_square_png(self) -> None:
        file_output = subprocess.run(
            ["file", str(ICON_ASSET)], capture_output=True, text=True, timeout=10
        ).stdout
        self.assertIn("PNG image data", file_output)
        info = subprocess.run(
            ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(ICON_ASSET)],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        widths = re.findall(r"pixelWidth:\s*(\d+)", info)
        heights = re.findall(r"pixelHeight:\s*(\d+)", info)
        self.assertTrue(widths and heights)
        self.assertEqual(widths[0], heights[0], "canonical icon source is not square")

    def test_canonical_icon_matches_repository_provenance(self) -> None:
        # [R0-F1] Provenance is pinned to the tracked canonical bytes, so the
        # test is portable and never depends on a developer's home directory.
        _assert_canonical_icon_provenance(self, ICON_ASSET)

    def test_canonical_icon_provenance_is_portable_to_temporary_checkout(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            icon_copy = Path(tmp_dir) / "alternate home" / "checkout" / ICON_ASSET.name
            icon_copy.parent.mkdir(parents=True)
            shutil.copyfile(ICON_ASSET, icon_copy)
            _assert_canonical_icon_provenance(self, icon_copy)

    def test_canonical_icon_provenance_rejects_missing_and_invalid_files(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            missing_icon = Path(tmp_dir) / "missing.png"
            with self.assertRaises(AssertionError):
                _assert_canonical_icon_provenance(self, missing_icon)

            invalid_icon = Path(tmp_dir) / "invalid.png"
            invalid_icon.write_bytes(b"not a png")
            with self.assertRaises(AssertionError):
                _assert_canonical_icon_provenance(self, invalid_icon)

    def test_installer_never_references_downloads_path(self) -> None:
        # [P323R-13-8]
        code = _strip_comments_and_heredoc_bodies(INSTALL_SCRIPT.read_text(encoding="utf-8"))
        self.assertNotIn("Downloads", code)

    def test_icns_generation_succeeds_standalone(self) -> None:
        # [P323R-13-9, L1-A] Exercises the same validated iconset plus
        # iconutil-first / built-in-writer-fallback pipeline the installer
        # uses, independent of a full install run.
        with TemporaryDirectory() as tmp_dir:
            iconset_dir = Path(tmp_dir) / "icon.iconset"
            iconset_dir.mkdir()
            sizes = {
                "icon_16x16.png": 16,
                "icon_16x16@2x.png": 32,
                "icon_32x32.png": 32,
                "icon_32x32@2x.png": 64,
                "icon_128x128.png": 128,
                "icon_128x128@2x.png": 256,
                "icon_256x256.png": 256,
                "icon_256x256@2x.png": 512,
                "icon_512x512.png": 512,
                "icon_512x512@2x.png": 1024,
            }
            for name, px in sizes.items():
                result = subprocess.run(
                    ["sips", "-z", str(px), str(px), str(ICON_ASSET), "--out", str(iconset_dir / name)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                info = subprocess.run(
                    ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(iconset_dir / name)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                ).stdout
                self.assertIn(f"pixelWidth: {px}", info)
                self.assertIn(f"pixelHeight: {px}", info)

            output_icns = Path(tmp_dir) / "Test.icns"
            result = subprocess.run(
                ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(output_icns)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode != 0:
                entries = [
                    ("icp4", "icon_16x16.png"),
                    ("ic11", "icon_16x16@2x.png"),
                    ("icp5", "icon_32x32.png"),
                    ("ic12", "icon_32x32@2x.png"),
                    ("ic07", "icon_128x128.png"),
                    ("ic13", "icon_128x128@2x.png"),
                    ("ic08", "icon_256x256.png"),
                    ("ic14", "icon_256x256@2x.png"),
                    ("ic09", "icon_512x512.png"),
                    ("ic10", "icon_512x512@2x.png"),
                ]
                payloads = [(kind.encode("ascii"), (iconset_dir / name).read_bytes()) for kind, name in entries]
                total_size = 8 + sum(8 + len(data) for _, data in payloads)
                with output_icns.open("wb") as fh:
                    fh.write(b"icns")
                    fh.write(struct.pack(">I", total_size))
                    for kind, data in payloads:
                        fh.write(kind)
                        fh.write(struct.pack(">I", 8 + len(data)))
                        fh.write(data)
            self.assertTrue(output_icns.exists())
            self.assertGreater(output_icns.stat().st_size, 0)
            roundtrip_dir = Path(tmp_dir) / "roundtrip.iconset"
            roundtrip = subprocess.run(
                ["iconutil", "-c", "iconset", str(output_icns), "-o", str(roundtrip_dir)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(roundtrip.returncode, 0, roundtrip.stdout + roundtrip.stderr)
            for name, px in sizes.items():
                png_path = roundtrip_dir / name
                self.assertTrue(png_path.exists(), f"missing {name} after .icns roundtrip")
                info = subprocess.run(
                    ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(png_path)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                ).stdout
                self.assertIn(f"pixelWidth: {px}", info)
                self.assertIn(f"pixelHeight: {px}", info)


class RosettaAvoidanceStaticTests(unittest.TestCase):
    """[P323R-7, P323R-13: 4,5,6] No installer/launcher/native-launcher
    source may contain a Rosetta/x86_64/Universal-2 workaround string."""

    FORBIDDEN_STRINGS = (
        "arch -x86_64",
        "softwareupdate --install-rosetta",
        "CONDA_SUBDIR=osx-64",
        "osx-64",
    )

    def test_no_rosetta_workaround_strings(self) -> None:
        for path in ROSETTA_AUDITED_FILES:
            with self.subTest(file=path.name):
                self.assertTrue(path.exists(), f"expected file missing: {path}")
                source = path.read_text(encoding="utf-8")
                # Comments are still checked here (unlike the sudo/user-data
                # checks) -- even a *comment* suggesting one of these
                # workarounds would be a policy violation worth catching,
                # since P323R-7 forbids introducing the *concept*, not just
                # the executed command.
                for forbidden in self.FORBIDDEN_STRINGS:
                    self.assertNotIn(forbidden, source, f"{path.name} contains forbidden string {forbidden!r}")

    def test_no_lsrequiresnativeexecution_as_primary_mechanism(self) -> None:
        # [P323R-7] Not forbidden outright, but must not be relied on
        # *instead of* the native Mach-O launcher -- i.e. the installer
        # must still always compile/install a real Mach-O executable.
        code = _strip_comments_and_heredoc_bodies(INSTALL_SCRIPT.read_text(encoding="utf-8"))
        self.assertIn("clang", code)
        self.assertIn("-arch arm64", code)


@unittest.skipUnless(os.uname().sysname == "Darwin", "macOS-only launcher/installer scripts")
class ArchitectureAndToolchainFailureTests(unittest.TestCase):
    """[P323R-13: 17,18] Missing clang / unsupported host architecture
    must produce an explicit failure, never a silent workaround."""

    def _minimal_bin_dir_without(self, tmp_dir: Path, *, exclude: str) -> Path:
        """A PATH directory containing symlinks to every real system tool
        the installer/ensure scripts need, except `exclude` -- used to
        simulate "clang not found" without touching the real toolchain."""
        bin_dir = tmp_dir / "bin"
        bin_dir.mkdir()
        needed = (
            "bash", "cat", "grep", "cut", "head", "mkdir", "mv", "rm", "cp", "chmod",
            "printf", "mktemp", "uname", "file", "plutil", "sips", "iconutil", "awk",
            "conda", "python3", "sh", "test", "true", "false", "tr", "dirname",
        )
        for name in needed:
            if name == exclude:
                continue
            real = shutil.which(name)
            if real:
                (bin_dir / name).symlink_to(real)
        return bin_dir

    def test_missing_clang_yields_explicit_failure(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            bin_dir = self._minimal_bin_dir_without(tmp_path, exclude="clang")
            home_dir = tmp_path / "home"
            home_dir.mkdir()
            install_dir = tmp_path / "Applications"

            env = dict(os.environ)
            env["HOME"] = str(home_dir)
            env["PATH"] = str(bin_dir)

            result = subprocess.run(
                [
                    "bash",
                    str(INSTALL_SCRIPT),
                    "--yes",
                    "--non-interactive",
                    "--env-name",
                    NONEXISTENT_ENV_NAME,
                    "--install-dir",
                    str(install_dir),
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("clang", (result.stdout + result.stderr).lower())
            self.assertFalse((install_dir / "Split Probe Designer.app").exists())

    def test_unsupported_host_architecture_yields_explicit_failure(self) -> None:
        # Shadow `uname` on PATH with a stub reporting x86_64, without
        # touching the real host or any conda/build tooling.
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            fake_uname = bin_dir / "uname"
            fake_uname.write_text("#!/bin/bash\necho x86_64\n", encoding="utf-8")
            fake_uname.chmod(0o755)

            home_dir = tmp_path / "home"
            home_dir.mkdir()
            install_dir = tmp_path / "Applications"

            env = dict(os.environ)
            env["HOME"] = str(home_dir)
            env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"

            result = subprocess.run(
                [
                    "bash",
                    str(INSTALL_SCRIPT),
                    "--yes",
                    "--non-interactive",
                    "--env-name",
                    NONEXISTENT_ENV_NAME,
                    "--install-dir",
                    str(install_dir),
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            combined = result.stdout + result.stderr
            self.assertIn("Intel macOS is not validated", combined)
            self.assertFalse((install_dir / "Split Probe Designer.app").exists())
            # Must not have attempted any Rosetta/x86_64 workaround.
            for forbidden in RosettaAvoidanceStaticTests.FORBIDDEN_STRINGS:
                self.assertNotIn(forbidden, combined)


if __name__ == "__main__":
    unittest.main()
