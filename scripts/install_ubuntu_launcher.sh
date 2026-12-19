#!/bin/bash
# [P324E/F/G/H/I/K/L] Ubuntu/Linux desktop-launcher installer for
# split-probe-designer.
#
# Creates a thin OS-specific launcher shell around the P322 runtime
# contract -- this script does NOT implement its own conda create/repair
# logic; it calls scripts/ensure_runtime_environment.sh (P322) and only
# completes the install if that reports the environment READY.
#
# Installs entirely under the user's own XDG base directories -- no sudo,
# no system-wide /usr/share writes, no system package manager involved:
#   launcher runtime : ${XDG_DATA_HOME:-$HOME/.local/share}/split-probe-designer/
#   desktop entry     : ${XDG_DATA_HOME:-$HOME/.local/share}/applications/split-probe-designer.desktop
#   icon              : ${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/<size>x<size>/apps/split-probe-designer.png
#
# This is the Linux sibling of scripts/install_macos_launcher.sh. It does
# not modify or depend on any macOS-specific file, and macOS's installer
# is unaffected by this script's existence.
#
# Usage:
#   bash scripts/install_ubuntu_launcher.sh [--yes] [--non-interactive]
#                                            [--env-name NAME]

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENSURE_SCRIPT="${SCRIPT_DIR}/ensure_runtime_environment.sh"
UBUNTU_ENVIRONMENT_YML="${REPO_ROOT}/environment-ubuntu-x86_64.yml"
LINUX_LAUNCHER_SOURCE="${SCRIPT_DIR}/launch_split_probe_designer_linux.sh"
ICON_SOURCE_PNG="${REPO_ROOT}/assets/app_icon/split_probe_designer_icon.png"

APP_ID="split-probe-designer"
APP_DISPLAY_NAME="Split Probe Designer"
LINUX_LAUNCHER_NAME="launch_split_probe_designer_linux.sh"
ENV_NAME="split-probe-designer-v2.0.0"
ASSUME_YES=0
NON_INTERACTIVE=0

DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
LAUNCHER_DIR="${DATA_HOME}/${APP_ID}"
DESKTOP_DIR="${DATA_HOME}/applications"
DESKTOP_FILE="${DESKTOP_DIR}/${APP_ID}.desktop"
ICON_BASE_DIR="${DATA_HOME}/icons/hicolor"
ICON_SIZES=(512 256 128 64)

usage() {
  cat <<'EOF'
Usage: install_ubuntu_launcher.sh [--yes] [--non-interactive] [--env-name NAME]

Installs a Linux desktop launcher for split-probe-designer entirely under
the current user's XDG base directories, after confirming (via
scripts/ensure_runtime_environment.sh) that the conda runtime environment
is READY. Never requires sudo. Never writes outside
${XDG_DATA_HOME:-$HOME/.local/share}. Validated distro: Ubuntu (other
Debian/Ubuntu-family distros are expected to work; other Linux distros
proceed with an UNVALIDATED warning rather than being rejected).

  --yes               Passed through to ensure_runtime_environment.sh.
  --non-interactive    Passed through to ensure_runtime_environment.sh.
  --env-name NAME      Conda environment name
                       (default: split-probe-designer-v2.0.0).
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

echo "Split Probe Designer -- Ubuntu/Linux launcher installer"
echo "Repository: ${REPO_ROOT}"
echo ""

# --- Repo root check --------------------------------------------------
if [ ! -f "${REPO_ROOT}/scripts/launch_app.py" ]; then
  echo "Repo root: FAIL (scripts/launch_app.py not found under ${REPO_ROOT})" >&2
  exit 1
fi
echo "Repo root: PASS"

# --- OS check (P324G) ---------------------------------------------------
# Hard requirement: a Linux kernel (XDG desktop entries are meaningless
# anywhere else). Ubuntu/Debian-family is this release's validated
# target, but any other Linux distro is allowed to proceed with a warning
# rather than being rejected outright -- the underlying mechanism
# (XDG base dirs + .desktop files) is not Ubuntu-specific.
HOST_KERNEL="$(uname -s)"
if [ "${HOST_KERNEL}" != "Linux" ]; then
  echo "OS: FAIL (kernel is ${HOST_KERNEL}, expected Linux)" >&2
  echo "This installer only supports Linux desktops. Not proceeding on ${HOST_KERNEL}." >&2
  exit 1
fi
echo "OS: PASS (Linux)"

DISTRO_ID="unknown"
DISTRO_ID_LIKE=""
if [ -r /etc/os-release ]; then
  DISTRO_ID="$( . /etc/os-release; echo "${ID:-unknown}" )"
  DISTRO_ID_LIKE="$( . /etc/os-release; echo "${ID_LIKE:-}" )"
fi
case " ${DISTRO_ID} ${DISTRO_ID_LIKE} " in
  *" ubuntu "*|*" debian "*)
    echo "Distro: ${DISTRO_ID} (Ubuntu/Debian-family) -- PASS"
    ;;
  *)
    echo "Distro: ${DISTRO_ID} -- UNVALIDATED (this release is validated on Ubuntu; continuing anyway)"
    ;;
esac

if [ ! -f "${LINUX_LAUNCHER_SOURCE}" ]; then
  echo "FAIL: Linux launcher source not found: ${LINUX_LAUNCHER_SOURCE}" >&2
  exit 1
fi

if [ ! -f "${ENSURE_SCRIPT}" ]; then
  echo "FAIL: ${ENSURE_SCRIPT} not found; cannot verify the runtime environment." >&2
  exit 1
fi

if [ ! -f "${UBUNTU_ENVIRONMENT_YML}" ] || [ -L "${UBUNTU_ENVIRONMENT_YML}" ]; then
  echo "FAIL: Ubuntu environment definition not found or unsafe: ${UBUNTU_ENVIRONMENT_YML}" >&2
  exit 1
fi

# --- Environment setup integration ---------------------------------------
# [P322 reuse] All create/repair decision logic lives in
# ensure_runtime_environment.sh / runtime_environment.py, unchanged from
# the macOS installer's use of the same contract. This installer never
# assembles its own `conda create`/`conda install` command.
ENSURE_ARGS=("--env-name" "${ENV_NAME}" "--environment-file" "${UBUNTU_ENVIRONMENT_YML}" "--no-repair-existing")
if [ "${ASSUME_YES}" -eq 1 ]; then
  ENSURE_ARGS+=("--yes")
fi
if [ "${NON_INTERACTIVE}" -eq 1 ]; then
  ENSURE_ARGS+=("--non-interactive")
fi

ENSURE_OUTPUT="$(bash "${ENSURE_SCRIPT}" "${ENSURE_ARGS[@]}" 2>&1)"
ENSURE_EXIT_CODE=$?
printf '%s\n' "${ENSURE_OUTPUT}"

case "${ENSURE_EXIT_CODE}" in
  0)
    echo "Conda: PASS"
    echo "Environment: READY"
    ;;
  1)
    echo "Environment: REPAIR_REQUIRED (not resolved)" >&2
    echo "FAIL: environment repair was needed but not completed (see output above). Not installing the desktop launcher." >&2
    exit 1
    ;;
  2)
    echo "Environment: MISSING (not created)" >&2
    echo "FAIL: environment creation was needed but not completed (see output above). Not installing the desktop launcher." >&2
    exit 1
    ;;
  3)
    echo "Environment: INCOMPATIBLE" >&2
    echo "FAIL: the existing '${ENV_NAME}' environment is not safely auto-repairable (see output above). Not installing the desktop launcher." >&2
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

# The conda executable actually resolved by the READY audit above --
# needed below to run the icon-resize helper inside the same env (reuses
# PyQt6, already a mandatory dependency, instead of introducing a new
# one). L1-B keeps installer/runtime duties separate and avoids a second
# audit in the real-install path; the installer consumes the authoritative
# ensure_runtime_environment.sh output it already required.
CONDA_EXECUTABLE="$(printf '%s\n' "${ENSURE_OUTPUT}" | grep '^CONDA_EXECUTABLE=' | tail -1 | cut -d= -f2-)"
if [ -z "${CONDA_EXECUTABLE}" ]; then
  echo "FAIL: could not resolve the conda executable from the READY environment audit; this should not happen." >&2
  exit 1
fi

# --- Icon resize helper (P324K) ------------------------------------------
# Resizes only, via the conda env's own PyQt6 (QImage) -- already a
# mandatory dependency (environment.yml), so this introduces no new tool
# requirement. The canonical source PNG
# (assets/app_icon/split_probe_designer_icon.png) is never modified, and
# no AI regeneration/recolor/blur/crop/shadow is ever applied. PNG is
# used natively on Linux -- unlike macOS, no .icns packaging step exists
# or is needed.
generate_linux_icons() {
  local source_png="$1"
  local conda_exe="$2"
  local env_name="$3"
  local icon_base_dir="$4"
  local app_id="$5"
  shift 5
  local sizes=("$@")

  local size dest_dir
  local -a dest_paths=()
  for size in "${sizes[@]}"; do
    dest_dir="${icon_base_dir}/${size}x${size}/apps"
    mkdir -p "${dest_dir}" || return 1
    dest_paths+=("${dest_dir}/${app_id}.png" "${size}")
  done

  "${conda_exe}" run -n "${env_name}" python -c '
import sys
from PyQt6.QtGui import QImage
from PyQt6.QtCore import Qt

src = sys.argv[1]
img = QImage(src)
if img.isNull():
    sys.exit(1)

pairs = sys.argv[2:]
ok = True
for i in range(0, len(pairs), 2):
    dest, size = pairs[i], int(pairs[i + 1])
    scaled = img.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if not scaled.save(dest, "PNG"):
        ok = False
sys.exit(0 if ok else 1)
' "${source_png}" "${dest_paths[@]}"
}

# --- desktop Exec= quoting (P324I) ---------------------------------------
# Per the freedesktop Desktop Entry Specification's Exec key grammar: a
# value containing spaces (or other shell-meaningful characters) must be
# wrapped in double quotes, with backslash and double-quote escaped.
# Needed because the installed launcher path lives under the user's own
# XDG_DATA_HOME, which may contain spaces (P324Q test scenario 5).
quote_desktop_exec_arg() {
  local val="$1"
  case "${val}" in
    *' '*|*'"'*|*'\'*|*'`'*|*'$'*)
      val="${val//\\/\\\\}"
      val="${val//\"/\\\"}"
      printf '"%s"' "${val}"
      ;;
    *)
      printf '%s' "${val}"
      ;;
  esac
}

# --- Stage everything first, validate, then place (P324L) ----------------
# True single-operation atomicity isn't possible here the way it is for
# a single macOS .app bundle -- the launcher dir, the .desktop file, and
# the icon files live in three separate XDG locations by design. Instead,
# everything is fully built and validated in one temp staging root first;
# nothing under the real XDG paths is touched unless every validation
# below passes, so a failed/interrupted install never leaves a
# half-written launcher, desktop entry, or icon set live.
STAGING_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/split-probe-designer-install.XXXXXX")"
BACKUP_ROOT="${STAGING_ROOT}/previous-install"
DEPLOYMENT_STARTED=0
DEPLOYMENT_COMMITTED=0

backup_owned_file() {
  local destination="$1"
  local key="$2"
  if [ -L "${destination}" ]; then
    echo "FAIL: installer-owned destination is a symlink: ${destination}" >&2
    return 1
  fi
  if [ -e "${destination}" ]; then
    mkdir -p "${BACKUP_ROOT}/$(dirname "${key}")" || return 1
    cp -p "${destination}" "${BACKUP_ROOT}/${key}" || return 1
  fi
}

restore_owned_file() {
  local destination="$1"
  local key="$2"
  rm -f "${destination}" 2>/dev/null || true
  if [ -f "${BACKUP_ROOT}/${key}" ]; then
    mkdir -p "$(dirname "${destination}")" 2>/dev/null || true
    cp -p "${BACKUP_ROOT}/${key}" "${destination}" 2>/dev/null || \
      echo "ROLLBACK WARNING: could not restore ${destination}" >&2
  fi
}

rollback_deployment() {
  local size
  echo "Desktop launcher: rolling back interrupted/failed deployment" >&2
  restore_owned_file "${LAUNCHER_DIR}/repo_root.txt" "launcher/repo_root.txt"
  restore_owned_file "${LAUNCHER_DIR}/env_name.txt" "launcher/env_name.txt"
  restore_owned_file "${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" "launcher/${LINUX_LAUNCHER_NAME}"
  restore_owned_file "${DESKTOP_FILE}" "desktop/${APP_ID}.desktop"
  for size in "${ICON_SIZES[@]}"; do
    restore_owned_file "${ICON_BASE_DIR}/${size}x${size}/apps/${APP_ID}.png" "icons/${size}.png"
  done
}

cleanup_install() {
  local status=$?
  if [ "${DEPLOYMENT_STARTED}" -eq 1 ] && [ "${DEPLOYMENT_COMMITTED}" -ne 1 ]; then
    rollback_deployment
  fi
  rm -rf "${STAGING_ROOT}"
  return "${status}"
}

trap cleanup_install EXIT
trap 'exit 130' HUP INT TERM

STAGED_LAUNCHER_DIR="${STAGING_ROOT}/launcher"
STAGED_ICON_DIR="${STAGING_ROOT}/icons"
mkdir -p "${STAGED_LAUNCHER_DIR}" "${STAGED_ICON_DIR}"

# [P324H] Persisted repo root config -- inspectable, updatable on
# reinstall, and avoids shell-quoting hazards from hardcoding a path
# (possibly containing spaces) directly into the launcher script.
printf '%s' "${REPO_ROOT}" > "${STAGED_LAUNCHER_DIR}/repo_root.txt"
printf '%s' "${ENV_NAME}" > "${STAGED_LAUNCHER_DIR}/env_name.txt"

# [P324B/H] The full Linux launcher (conda discovery / environment audit
# / conda run / logging) is copied into the install dir; the .desktop
# entry only execs this installed copy, never a live path back into the
# repo's own scripts/ directory.
cp "${LINUX_LAUNCHER_SOURCE}" "${STAGED_LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}"
chmod +x "${STAGED_LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}"

if ! generate_linux_icons "${ICON_SOURCE_PNG}" "${CONDA_EXECUTABLE}" "${ENV_NAME}" "${STAGED_ICON_DIR}" "${APP_ID}" "${ICON_SIZES[@]}"; then
  echo "Desktop launcher: FAILED (icon generation failed)" >&2
  exit 1
fi
echo "Icon: GENERATED (${#ICON_SIZES[@]} sizes: ${ICON_SIZES[*]})"

FINAL_LAUNCHER_PATH="${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}"
EXEC_VALUE="$(quote_desktop_exec_arg "${FINAL_LAUNCHER_PATH}")"

STAGED_DESKTOP_FILE="${STAGING_ROOT}/${APP_ID}.desktop"
cat > "${STAGED_DESKTOP_FILE}" <<DESKTOP
[Desktop Entry]
Version=1.0
Type=Application
Name=${APP_DISPLAY_NAME}
Comment=Design and evaluate split probes
Exec=${EXEC_VALUE}
Icon=${APP_ID}
Terminal=false
Categories=Science;
StartupNotify=true
DESKTOP

# --- Validate staged artifacts before touching the real XDG paths -------
SMOKE_OK=1
SMOKE_REASON=""

if ! bash -n "${STAGED_LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}"; then
  SMOKE_OK=0
  SMOKE_REASON="staged launcher failed bash -n"
fi
if [ ! -x "${STAGED_LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="staged launcher is not executable"
fi
if [ "$(cat "${STAGED_LAUNCHER_DIR}/repo_root.txt")" != "${REPO_ROOT}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="repo_root.txt content mismatch"
fi
if [ "$(cat "${STAGED_LAUNCHER_DIR}/env_name.txt")" != "${ENV_NAME}" ]; then
  SMOKE_OK=0
  SMOKE_REASON="env_name.txt content mismatch"
fi
for size in "${ICON_SIZES[@]}"; do
  if [ ! -s "${STAGED_ICON_DIR}/${size}x${size}/apps/${APP_ID}.png" ]; then
    SMOKE_OK=0
    SMOKE_REASON="missing/empty icon for ${size}x${size}"
  fi
done
for required_key in "Type=Application" "Name=${APP_DISPLAY_NAME}" "Exec=" "Icon=${APP_ID}" "Terminal=false" "Categories="; do
  if ! grep -qF "${required_key}" "${STAGED_DESKTOP_FILE}"; then
    SMOKE_OK=0
    SMOKE_REASON="desktop entry missing key ${required_key}"
  fi
done
# [P324J] desktop-file-validate is optional tooling -- PASS is confirmed
# when present, but its absence is not itself a failure.
if command -v desktop-file-validate >/dev/null 2>&1; then
  if desktop-file-validate "${STAGED_DESKTOP_FILE}" >/dev/null 2>&1; then
    echo "desktop-file-validate: PASS"
  else
    SMOKE_OK=0
    SMOKE_REASON="desktop-file-validate reported errors"
  fi
else
  echo "desktop-file-validate: not available (skipped)"
fi

if [ "${SMOKE_OK}" -ne 1 ]; then
  echo "Desktop launcher: FAILED (validation failed: ${SMOKE_REASON}; not installing)" >&2
  exit 1
fi

# --- Place into the real XDG locations -----------------------------------
mkdir -p "$(dirname "${LAUNCHER_DIR}")" "${DESKTOP_DIR}" "${ICON_BASE_DIR}" || { echo "FAIL: cannot create XDG directories" >&2; exit 1; }

# This directory can already contain an application's persistent profile.
# Replace only the three launcher-owned files; never remove the directory or
# unrelated contents. Refuse a symlink so installation cannot redirect writes.
if [ -L "${LAUNCHER_DIR}" ] || { [ -e "${LAUNCHER_DIR}" ] && [ ! -d "${LAUNCHER_DIR}" ]; }; then
  echo "FAIL: launcher location is not a real directory: ${LAUNCHER_DIR}" >&2
  exit 1
fi
mkdir -p "${LAUNCHER_DIR}" || { echo "FAIL: cannot create launcher directory" >&2; exit 1; }

# Snapshot only installer-owned files. Unrelated files and co-located research
# profiles are neither copied nor moved. If any later placement fails (or the
# process receives HUP/INT/TERM), the EXIT trap restores these exact files and
# removes only newly placed installer-owned files.
mkdir -p "${BACKUP_ROOT}" || { echo "FAIL: cannot create deployment backup" >&2; exit 1; }
backup_owned_file "${LAUNCHER_DIR}/repo_root.txt" "launcher/repo_root.txt" || exit 1
backup_owned_file "${LAUNCHER_DIR}/env_name.txt" "launcher/env_name.txt" || exit 1
backup_owned_file "${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" "launcher/${LINUX_LAUNCHER_NAME}" || exit 1
backup_owned_file "${DESKTOP_FILE}" "desktop/${APP_ID}.desktop" || exit 1
for size in "${ICON_SIZES[@]}"; do
  backup_owned_file "${ICON_BASE_DIR}/${size}x${size}/apps/${APP_ID}.png" "icons/${size}.png" || exit 1
done
DEPLOYMENT_STARTED=1

for owned_file in repo_root.txt env_name.txt "${LINUX_LAUNCHER_NAME}"; do
  if [ -L "${LAUNCHER_DIR}/${owned_file}" ]; then
    echo "FAIL: launcher file is a symlink: ${LAUNCHER_DIR}/${owned_file}" >&2
    exit 1
  fi
  mv -f "${STAGED_LAUNCHER_DIR}/${owned_file}" "${LAUNCHER_DIR}/${owned_file}" || {
    echo "FAIL: could not install launcher file: ${owned_file}" >&2
    exit 1
  }
done

for size in "${ICON_SIZES[@]}"; do
  dest_dir="${ICON_BASE_DIR}/${size}x${size}/apps"
  mkdir -p "${dest_dir}" || { echo "FAIL: cannot create icon directory ${dest_dir}" >&2; exit 1; }
  mv -f "${STAGED_ICON_DIR}/${size}x${size}/apps/${APP_ID}.png" "${dest_dir}/${APP_ID}.png" || { echo "FAIL: cannot install icon ${size}" >&2; exit 1; }
done

mv -f "${STAGED_DESKTOP_FILE}" "${DESKTOP_FILE}" || { echo "FAIL: cannot install desktop entry" >&2; exit 1; }
chmod 644 "${DESKTOP_FILE}" || { echo "FAIL: cannot set desktop entry permissions" >&2; exit 1; }

DEPLOYMENT_COMMITTED=1

# [P324F] Re-index caches so the new/updated entry and icon are picked up
# without requiring logout/relogin -- both are optional tooling; their
# absence does not fail the install (the .desktop/icon files are still
# correctly in place per the XDG spec either way).
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${DESKTOP_DIR}" >/dev/null 2>&1 \
    && echo "update-desktop-database: OK" \
    || echo "update-desktop-database: ran but reported an error (non-fatal)"
else
  echo "update-desktop-database: not available (skipped)"
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${ICON_BASE_DIR}" >/dev/null 2>&1 \
    && echo "gtk-update-icon-cache: OK" \
    || echo "gtk-update-icon-cache: ran but reported an error (non-fatal)"
fi

echo ""
echo "Desktop launcher: INSTALLED"
echo "Launcher smoke: PASS"
echo ""
echo "Installed:"
echo "  Launcher:      ${FINAL_LAUNCHER_PATH}"
echo "  Desktop entry: ${DESKTOP_FILE}"
echo "  Icons:         ${ICON_BASE_DIR}/{${ICON_SIZES[*]}}x*/apps/${APP_ID}.png"
