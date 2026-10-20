#!/bin/bash
# [P323E/F/G, P323R] macOS .app bundle installer for split-probe-designer.
#
# Creates a thin OS-specific launcher shell around the P322 runtime
# contract -- this script does NOT implement its own conda create/repair
# logic; it calls scripts/ensure_runtime_environment.sh (P322) and only
# completes the .app bundle if that reports the environment READY.
#
# [P323R] CFBundleExecutable is now a small native (Mach-O) launcher
# compiled from launcher/macos/native_launcher.c, not the shell script
# directly -- a shell-script CFBundleExecutable is not reliably
# architecture-identifiable by Finder/LaunchServices on Apple Silicon and
# can trigger a Rosetta 2 install prompt even though every real runtime
# dependency is already native arm64 (see
# docs/native_launcher_architecture_P323R.md). The native stub's only job
# is to exec the bundled copy of scripts/launch_split_probe_designer.sh,
# which keeps all real logic (conda discovery, environment audit, conda
# run, application launch, logging) in one place.
#
# Default install location: ~/Applications/Split Probe Designer.app
# (no sudo, no system-wide /Applications by default).
#
# Usage:
#   bash scripts/install_macos_launcher.sh [--yes] [--non-interactive]
#                                           [--env-name NAME]
#                                           [--install-dir DIR]
#                                           [--isolation-root DIR]
#                                           [--bundle-source]
#                                           [--bundle-wheel PATH]

set -u

# Installer smoke checks import bundled modules. Keep the staged release
# payload free of machine-specific bytecode caches.
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENSURE_SCRIPT="${SCRIPT_DIR}/ensure_runtime_environment.sh"
SHELL_LAUNCHER_SOURCE="${SCRIPT_DIR}/launch_split_probe_designer.sh"
ISOLATION_HELPER_SOURCE="${SCRIPT_DIR}/resolve_launch_isolation.py"
NATIVE_LAUNCHER_SOURCE="${REPO_ROOT}/launcher/macos/native_launcher.c"
ICON_SOURCE_PNG="${REPO_ROOT}/assets/app_icon/split_probe_designer_icon.png"

APP_NAME="Split Probe Designer"
BUNDLE_EXECUTABLE_NAME="split-probe-designer"
SHELL_LAUNCHER_NAME="launch_split_probe_designer.sh"
ICNS_NAME="SplitProbeDesigner.icns"
BUNDLE_IDENTIFIER="org.cricketneuroethology.split-probe-designer"
# [P323A] Matches the existing sibling-project convention found at
# ~/Applications/Integrated Behavior Analysis Launcher.app
# (org.cricketneuroethology.integrated-behavior-analysis-launcher) --
# no bundle-identifier convention existed specifically for this repo, so
# the established lab-wide prefix is reused rather than inventing a new
# one (see docs/macos_launcher_installer_P323.md).
BUNDLE_VERSION="2.1.0"
ENV_NAME="split-probe-designer"
INSTALL_DIR="${HOME}/Applications"
ASSUME_YES=0
NON_INTERACTIVE=0
ISOLATION_ROOT=""
BUNDLE_SOURCE=0
BUNDLE_WHEEL=""

usage() {
  cat <<'EOF'
Usage: install_macos_launcher.sh [--yes] [--non-interactive]
                                  [--env-name NAME] [--install-dir DIR]
                                  [--isolation-root DIR]
                                  [--bundle-source]
                                  [--bundle-wheel PATH]

Builds a macOS .app bundle for split-probe-designer at
~/Applications/Split Probe Designer.app (by default), after confirming
(via scripts/ensure_runtime_environment.sh) that the conda runtime
environment is READY. Never requires sudo. Never writes outside the
chosen --install-dir (default: ~/Applications). Only supports arm64
(Apple Silicon) hosts in this release; never adds x86_64/Rosetta/Universal
2 support automatically.

  --yes               Passed through to ensure_runtime_environment.sh.
  --non-interactive    Passed through to ensure_runtime_environment.sh.
  --env-name NAME      Conda environment name (default: split-probe-designer).
  --install-dir DIR    Install parent directory (default: ~/Applications).
  --isolation-root DIR Build a test-only bundle whose writable state is
                       confined to an existing absolute directory outside
                       the login home. Omit for a normal user installation.
  --bundle-source      Copy the runtime source into the application bundle
                       so it does not depend on the build checkout path.
  --bundle-wheel PATH  Populate the bundled runtime from a qualified wheel,
                       including its distribution metadata. Implies
                       --bundle-source.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --yes)
      ASSUME_YES=1
      shift
      ;;
    --non-interactive)
      NON_INTERACTIVE=1
      shift
      ;;
    --env-name)
      ENV_NAME="${2:?--env-name requires a value}"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="${2:?--install-dir requires a value}"
      shift 2
      ;;
    --isolation-root)
      ISOLATION_ROOT="${2:?--isolation-root requires a value}"
      shift 2
      ;;
    --bundle-source)
      BUNDLE_SOURCE=1
      shift
      ;;
    --bundle-wheel)
      BUNDLE_WHEEL="${2:?--bundle-wheel requires a value}"
      BUNDLE_SOURCE=1
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 64
      ;;
  esac
done

APP_BUNDLE="${INSTALL_DIR}/${APP_NAME}.app"

echo "Split Probe Designer -- macOS launcher installer"
echo "Repository: ${REPO_ROOT}"
echo ""

# --- Repo root check --------------------------------------------------
if [ ! -f "${REPO_ROOT}/scripts/launch_app.py" ]; then
  echo "Repo root: FAIL (scripts/launch_app.py not found under ${REPO_ROOT})" >&2
  exit 1
fi
echo "Repo root: PASS"

# --- Architecture contract (P323R-5/7) ---------------------------------
# This release only validates arm64 (Apple Silicon). It never builds an
# x86_64 or Universal 2 binary and never introduces a Rosetta dependency
# to paper over an unsupported host.
HOST_ARCH="$(uname -m)"
if [ "${HOST_ARCH}" != "arm64" ]; then
  echo "Architecture: FAIL (host is ${HOST_ARCH})" >&2
  echo "Intel macOS is not validated by this release. Not building an x86_64 or Universal 2 launcher, and not introducing a Rosetta dependency." >&2
  exit 1
fi
echo "Architecture: PASS (arm64)"

# --- Toolchain check (P323R-6) ------------------------------------------
# Never auto-installs Command Line Tools (`xcode-select --install`).
CLANG_BIN="$(command -v clang || true)"
if [ -z "${CLANG_BIN}" ]; then
  CLANG_BIN="$(xcrun --find clang 2>/dev/null || true)"
fi
if [ -z "${CLANG_BIN}" ]; then
  echo "Toolchain: FAIL (clang not found)" >&2
  echo "No C compiler found (checked PATH and 'xcrun --find clang'). Install Xcode Command Line Tools yourself (this installer will not run 'xcode-select --install' for you), then re-run." >&2
  exit 1
fi
echo "Toolchain: PASS (${CLANG_BIN})"

if [ ! -f "${NATIVE_LAUNCHER_SOURCE}" ]; then
  echo "FAIL: native launcher source not found: ${NATIVE_LAUNCHER_SOURCE}" >&2
  exit 1
fi

if [ ! -f "${ISOLATION_HELPER_SOURCE}" ]; then
  echo "FAIL: isolation helper not found: ${ISOLATION_HELPER_SOURCE}" >&2
  exit 1
fi

if [ -n "${BUNDLE_WHEEL}" ]; then
  if [ ! -f "${BUNDLE_WHEEL}" ]; then
    echo "FAIL: bundled wheel not found: ${BUNDLE_WHEEL}" >&2
    exit 1
  fi
  BUNDLE_WHEEL="$(cd "$(dirname "${BUNDLE_WHEEL}")" && pwd)/$(basename "${BUNDLE_WHEEL}")"
fi

if [ -n "${ISOLATION_ROOT}" ]; then
  ISOLATION_ROOT="$(python3 "${ISOLATION_HELPER_SOURCE}" --root "${ISOLATION_ROOT}" --real-home "${HOME}" 2>&1)"
  ISOLATION_EXIT_CODE=$?
  if [ "${ISOLATION_EXIT_CODE}" -ne 0 ]; then
    echo "Isolation root: FAIL (${ISOLATION_ROOT})" >&2
    exit 1
  fi
  echo "Isolation root: PASS (${ISOLATION_ROOT})"
fi

if [ ! -x "${ENSURE_SCRIPT}" ] && [ ! -f "${ENSURE_SCRIPT}" ]; then
  echo "FAIL: ${ENSURE_SCRIPT} not found; cannot verify the runtime environment." >&2
  exit 1
fi

# --- Environment setup integration (P323G) -----------------------------
# [P322 reuse] All create/repair decision logic lives in
# ensure_runtime_environment.sh / runtime_environment.py. This installer
# never assembles its own `conda create`/`conda install` command.
ENSURE_ARGS=("--env-name" "${ENV_NAME}")
if [ "${ASSUME_YES}" -eq 1 ]; then
  ENSURE_ARGS+=("--yes")
fi
if [ "${NON_INTERACTIVE}" -eq 1 ]; then
  ENSURE_ARGS+=("--non-interactive")
fi

bash "${ENSURE_SCRIPT}" "${ENSURE_ARGS[@]}"
ENSURE_EXIT_CODE=$?

case "${ENSURE_EXIT_CODE}" in
  0)
    echo "Conda: PASS"
    echo "Environment: READY"
    ;;
  1)
    echo "Environment: REPAIR_REQUIRED (not resolved)" >&2
    echo "FAIL: environment repair was needed but not completed (see output above). Not creating the application bundle." >&2
    exit 1
    ;;
  2)
    echo "Environment: MISSING (not created)" >&2
    echo "FAIL: environment creation was needed but not completed (see output above). Not creating the application bundle." >&2
    exit 1
    ;;
  3)
    echo "Environment: INCOMPATIBLE" >&2
    echo "FAIL: the existing '${ENV_NAME}' environment is not safely auto-repairable (see output above). Not creating the application bundle." >&2
    exit 1
    ;;
  4)
    echo "Conda: FAIL (not found)" >&2
    echo "FAIL: no conda executable found. This installer will not download or install Miniconda/Anaconda. Install conda yourself, then re-run." >&2
    exit 1
    ;;
  *)
    echo "FAIL: unexpected ensure_runtime_environment.sh exit code (${ENSURE_EXIT_CODE})." >&2
    exit 1
    ;;
esac

# --- Icon generation helper (P323R-1/2/9/10, L1-A) -----------------------
# Resizes only, via macOS's own sips -- the canonical source PNG
# (assets/app_icon/split_probe_designer_icon.png) is never modified, and
# no blur/glow/shadow/sharpening/color-correction/crop/aspect-ratio/content
# changes are ever applied. iconutil is still attempted first, but macOS
# 26.4.1 can reject a valid PNG iconset with "Invalid Iconset"; when that
# happens, the installer writes the same validated PNG payloads into a
# minimal modern .icns container with the documented Retina type codes.
validate_icon_png() {
  local png_path="$1"
  local expected_px="$2"
  local info width height
  info="$(sips -g pixelWidth -g pixelHeight "${png_path}" 2>/dev/null)" || return 1
  width="$(printf '%s\n' "${info}" | awk '/pixelWidth:/ {print $2; exit}')"
  height="$(printf '%s\n' "${info}" | awk '/pixelHeight:/ {print $2; exit}')"
  [ "${width}" = "${expected_px}" ] && [ "${height}" = "${expected_px}" ]
}

write_icns_from_iconset() {
  local set_dir="$1"
  local output_icns="$2"
  python3 - "${set_dir}" "${output_icns}" <<'PY'
import struct
import sys
from pathlib import Path

set_dir = Path(sys.argv[1])
output = Path(sys.argv[2])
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

payloads = []
for icns_type, name in entries:
    png_path = set_dir / name
    data = png_path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise SystemExit(f"{png_path} is not a PNG")
    payloads.append((icns_type.encode("ascii"), data))

total_size = 8 + sum(8 + len(data) for _, data in payloads)
with output.open("wb") as fh:
    fh.write(b"icns")
    fh.write(struct.pack(">I", total_size))
    for icns_type, data in payloads:
        fh.write(icns_type)
        fh.write(struct.pack(">I", 8 + len(data)))
        fh.write(data)
PY
}

generate_icns() {
  local source_png="$1"
  local output_icns="$2"
  local iconset_root
  iconset_root="$(mktemp -d "${TMPDIR:-/tmp}/split-probe-designer-iconset.XXXXXX")"
  local set_dir="${iconset_root}/icon.iconset"
  mkdir -p "${set_dir}"

  local sizes=(
    "16 icon_16x16.png"
    "32 icon_16x16@2x.png"
    "32 icon_32x32.png"
    "64 icon_32x32@2x.png"
    "128 icon_128x128.png"
    "256 icon_128x128@2x.png"
    "256 icon_256x256.png"
    "512 icon_256x256@2x.png"
    "512 icon_512x512.png"
    "1024 icon_512x512@2x.png"
  )
  local entry px name
  for entry in "${sizes[@]}"; do
    px="${entry%% *}"
    name="${entry#* }"
    if ! sips -z "${px}" "${px}" "${source_png}" --out "${set_dir}/${name}" >/dev/null 2>&1; then
      echo "FAIL: sips resize failed for ${name} (${px}x${px})" >&2
      rm -rf "${iconset_root}"
      return 1
    fi
    if ! validate_icon_png "${set_dir}/${name}" "${px}"; then
      echo "FAIL: generated icon ${name} does not have expected ${px}x${px} dimensions" >&2
      rm -rf "${iconset_root}"
      return 1
    fi
  done

  if ! iconutil -c icns "${set_dir}" -o "${output_icns}" >/dev/null 2>&1; then
    echo "WARN: iconutil -c icns rejected the validated iconset; using built-in .icns writer fallback." >&2
    if ! write_icns_from_iconset "${set_dir}" "${output_icns}"; then
      echo "FAIL: fallback .icns writer failed" >&2
      rm -rf "${iconset_root}"
      return 1
    fi
  fi

  if [ ! -s "${output_icns}" ]; then
    echo "FAIL: .icns output was not created" >&2
    rm -rf "${iconset_root}"
    return 1
  fi
  rm -rf "${iconset_root}"
  return 0
}

# --- Build the .app bundle (only reached if READY) ---------------------
mkdir -p "${INSTALL_DIR}"

# [P323R-11] Build into a staging directory first, then swap it into
# place, so a reinstall never leaves a partially-written bundle visible
# at APP_BUNDLE. There is a brief window where APP_BUNDLE does not exist
# (macOS `mv` cannot atomically replace an existing directory), but the
# app is never observed half-written -- either the previous install or
# the new one is present at the final path, never a mix of both.
STAGING_DIR="$(mktemp -d "${TMPDIR:-/tmp}/split-probe-designer-app.XXXXXX")"
trap 'rm -rf "${STAGING_DIR}"' EXIT

CONTENTS_DIR="${STAGING_DIR}/${APP_NAME}.app/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
RESOURCES_DIR="${CONTENTS_DIR}/Resources"
mkdir -p "${MACOS_DIR}" "${RESOURCES_DIR}"

# [P323F] Persisted repo root config -- inspectable and updatable. Release
# bundles carry their runtime source and use a relocatable marker; developer
# bundles retain the established absolute-checkout behavior.
if [ "${BUNDLE_SOURCE}" -eq 1 ]; then
  BUNDLED_REPO_ROOT="${RESOURCES_DIR}/application"
  mkdir -p "${BUNDLED_REPO_ROOT}/scripts"
  if [ -n "${BUNDLE_WHEEL}" ]; then
    mkdir -p "${BUNDLED_REPO_ROOT}/src"
    python3 -m zipfile -e "${BUNDLE_WHEEL}" "${BUNDLED_REPO_ROOT}/src"
  else
    cp -R "${REPO_ROOT}/src" "${BUNDLED_REPO_ROOT}/src"
    # Development/test runs may have created local bytecode caches. They are
    # never release source and must not be embedded in the application.
    find "${BUNDLED_REPO_ROOT}/src" -type f -name '*.pyc' -delete
    find "${BUNDLED_REPO_ROOT}/src" -type d -name '__pycache__' -empty -delete
  fi
  cp "${REPO_ROOT}/scripts/launch_app.py" "${BUNDLED_REPO_ROOT}/scripts/launch_app.py"
  cp "${REPO_ROOT}/scripts/audit_runtime_environment.py" "${BUNDLED_REPO_ROOT}/scripts/audit_runtime_environment.py"
  printf '%s\n' '@BUNDLE_RESOURCES@/application' > "${RESOURCES_DIR}/repo_root.txt"
else
  printf '%s' "${REPO_ROOT}" > "${RESOURCES_DIR}/repo_root.txt"
fi

cp "${ISOLATION_HELPER_SOURCE}" "${RESOURCES_DIR}/resolve_launch_isolation.py"
chmod +x "${RESOURCES_DIR}/resolve_launch_isolation.py"
if [ -n "${ISOLATION_ROOT}" ]; then
  printf '%s\n' "${ISOLATION_ROOT}" > "${RESOURCES_DIR}/isolation_root.txt"
fi

# [P323R-8] The full shell launcher (conda discovery / environment audit /
# conda run / logging) is copied into the bundle; the native executable
# below only execs this bundled copy, never a live path back into the
# repo's own scripts/ directory.
cp "${SHELL_LAUNCHER_SOURCE}" "${RESOURCES_DIR}/${SHELL_LAUNCHER_NAME}"
chmod +x "${RESOURCES_DIR}/${SHELL_LAUNCHER_NAME}"

# [P323R-3/4/5] Compile the native (Mach-O) launcher for this bundle.
# arm64-only, per the architecture contract checked above; never falls
# back to an x86_64 or Universal 2 build.
if ! "${CLANG_BIN}" -arch arm64 -O2 -Wall -Wextra \
     -o "${MACOS_DIR}/${BUNDLE_EXECUTABLE_NAME}" \
     "${NATIVE_LAUNCHER_SOURCE}"; then
  echo "Application bundle: FAILED (native launcher compile failed)" >&2
  exit 1
fi
chmod +x "${MACOS_DIR}/${BUNDLE_EXECUTABLE_NAME}"
echo "Native launcher: COMPILED (arm64)"

# [P323R-1] Canonical icon source lives in the repository, not in
# ~/Downloads -- the installer never depends on a path under the user's
# Downloads folder at runtime.
if [ ! -f "${ICON_SOURCE_PNG}" ]; then
  echo "FAIL: canonical icon source not found: ${ICON_SOURCE_PNG}" >&2
  exit 1
fi
if ! generate_icns "${ICON_SOURCE_PNG}" "${RESOURCES_DIR}/${ICNS_NAME}"; then
  echo "Application bundle: FAILED (icon generation failed)" >&2
  exit 1
fi
echo "Icon: GENERATED (${ICNS_NAME})"

cat > "${CONTENTS_DIR}/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>

  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>

  <key>CFBundleIdentifier</key>
  <string>${BUNDLE_IDENTIFIER}</string>

  <key>CFBundleVersion</key>
  <string>${BUNDLE_VERSION}</string>

  <key>CFBundleShortVersionString</key>
  <string>${BUNDLE_VERSION}</string>

  <key>CFBundleExecutable</key>
  <string>${BUNDLE_EXECUTABLE_NAME}</string>

  <key>CFBundleIconFile</key>
  <string>SplitProbeDesigner</string>

  <key>CFBundlePackageType</key>
  <string>APPL</string>

  <key>NSHighResolutionCapable</key>
  <true/>

  <key>NSPrincipalClass</key>
  <string>NSApplication</string>

  <key>LSBackgroundOnly</key>
  <false/>
</dict>
</plist>
PLIST

# --- Launcher smoke check (does not launch the real GUI) ---------------
# [P323H, P323R-11] A full GUI launch is intentionally not performed here
# (an installer popping a live application window would be surprising and
# would block non-interactive/CI use); this checks that the installed
# artifacts are structurally correct and internally consistent instead.
# Real Finder double-click / GUI-launch validation is a separate, explicit
# step (P323M/P323R-15).
SMOKE_OK=1
SMOKE_REASON=""

NATIVE_FILE_OUTPUT="$(file "${MACOS_DIR}/${BUNDLE_EXECUTABLE_NAME}" 2>/dev/null)"
case "${NATIVE_FILE_OUTPUT}" in
  *"Mach-O"*"arm64"*) : ;;
  *)
    SMOKE_OK=0
    SMOKE_REASON="native executable is not an arm64 Mach-O binary (file: ${NATIVE_FILE_OUTPUT})"
    ;;
esac
if [ ! -x "${MACOS_DIR}/${BUNDLE_EXECUTABLE_NAME}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="native executable is not executable"
fi
if ! bash -n "${RESOURCES_DIR}/${SHELL_LAUNCHER_NAME}"; then
  SMOKE_OK=0
  SMOKE_REASON="bundled shell launcher failed bash -n"
fi
if [ ! -x "${RESOURCES_DIR}/${SHELL_LAUNCHER_NAME}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="bundled shell launcher is not executable"
fi
if [ ! -x "${RESOURCES_DIR}/resolve_launch_isolation.py" ]; then
  SMOKE_OK=0
  SMOKE_REASON="bundled isolation helper is not executable"
fi
if [ -n "${ISOLATION_ROOT}" ]; then
  VALIDATED_ISOLATION_ROOT="$(python3 "${RESOURCES_DIR}/resolve_launch_isolation.py" --config "${RESOURCES_DIR}/isolation_root.txt" --real-home "${HOME}" 2>/dev/null)"
  if [ "${VALIDATED_ISOLATION_ROOT}" != "${ISOLATION_ROOT}" ]; then
    SMOKE_OK=0
    SMOKE_REASON="isolation_root.txt failed validation"
  fi
elif [ -e "${RESOURCES_DIR}/isolation_root.txt" ]; then
  SMOKE_OK=0
  SMOKE_REASON="normal bundle unexpectedly contains isolation_root.txt"
fi
if [ ! -s "${RESOURCES_DIR}/${ICNS_NAME}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="${ICNS_NAME} missing or empty"
fi
if command -v plutil >/dev/null 2>&1; then
  if ! plutil -lint "${CONTENTS_DIR}/Info.plist" >/dev/null 2>&1; then
    SMOKE_OK=0
    SMOKE_REASON="Info.plist failed plutil -lint"
  fi
fi
for required_key in CFBundleName CFBundleDisplayName CFBundleIdentifier CFBundleVersion CFBundleShortVersionString CFBundleExecutable CFBundleIconFile CFBundlePackageType NSHighResolutionCapable; do
  if ! grep -q "${required_key}" "${CONTENTS_DIR}/Info.plist"; then
    SMOKE_OK=0
    SMOKE_REASON="Info.plist missing key ${required_key}"
  fi
done
if [ "${BUNDLE_SOURCE}" -eq 1 ]; then
  if [ ! -f "${RESOURCES_DIR}/application/scripts/launch_app.py" ] || \
     [ ! -f "${RESOURCES_DIR}/application/scripts/audit_runtime_environment.py" ] || \
     [ ! -d "${RESOURCES_DIR}/application/src/split_probe_designer" ]; then
    SMOKE_OK=0
    SMOKE_REASON="bundled application source is incomplete"
  elif [ "$(cat "${RESOURCES_DIR}/repo_root.txt")" != '@BUNDLE_RESOURCES@/application' ]; then
    SMOKE_OK=0
    SMOKE_REASON="bundled application source marker is invalid"
  elif [ -n "${BUNDLE_WHEEL}" ] && ! find "${RESOURCES_DIR}/application/src" -maxdepth 1 -type d -name 'split_probe_designer-*.dist-info' -exec test -f '{}/METADATA' \; -print | grep -q .; then
    SMOKE_OK=0
    SMOKE_REASON="bundled wheel distribution metadata is missing"
  fi
elif [ "$(cat "${RESOURCES_DIR}/repo_root.txt")" != "${REPO_ROOT}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="repo_root.txt content mismatch"
fi

if [ "${SMOKE_OK}" -ne 1 ]; then
  echo "Application bundle: FAILED (smoke check failed: ${SMOKE_REASON}; not installing)" >&2
  exit 1
fi

# --- Swap into place -----------------------------------------------------
rm -rf "${APP_BUNDLE}"
mv "${STAGING_DIR}/${APP_NAME}.app" "${APP_BUNDLE}"
trap - EXIT
rm -rf "${STAGING_DIR}"

echo "Application bundle: CREATED"
echo "Launcher smoke: PASS"
echo ""
echo "Installed:"
echo "${APP_BUNDLE}"
