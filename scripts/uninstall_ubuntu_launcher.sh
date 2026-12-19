#!/bin/bash
# [P324M] Uninstalls the split-probe-designer Ubuntu/Linux desktop launcher.
#
# Removes ONLY:
#   - launcher-owned files in (${XDG_DATA_HOME:-~/.local/share}/split-probe-designer/)
#   - the .desktop entry (.../applications/split-probe-designer.desktop)
#   - the installed icon(s) (.../icons/hicolor/<size>x<size>/apps/split-probe-designer.png)
#
# Never touches:
#   - the git repository
#   - the conda environment
#   - ~/.split-probe-designer (asset store / run history / app settings)
#   - the launcher log (${XDG_STATE_HOME:-~/.local/state}/split-probe-designer/launcher.log)
#   - the canonical repo icon (assets/app_icon/split_probe_designer_icon.png)
#
# None of the above are auto-deleted by this script, by design. This is
# the Linux sibling of scripts/uninstall_macos_launcher.sh; it does not
# modify or depend on that script.

set -u

APP_ID="split-probe-designer"
DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
LAUNCHER_DIR="${DATA_HOME}/${APP_ID}"
DESKTOP_DIR="${DATA_HOME}/applications"
DESKTOP_FILE="${DESKTOP_DIR}/${APP_ID}.desktop"
ICON_BASE_DIR="${DATA_HOME}/icons/hicolor"
ICON_SIZES=(512 256 128 64)
LINUX_LAUNCHER_NAME="launch_split_probe_designer_linux.sh"

usage() {
  cat <<'EOF'
Usage: uninstall_ubuntu_launcher.sh

Removes only the installed split-probe-designer desktop launcher
directory, its .desktop entry, and its installed icon(s) under
${XDG_DATA_HOME:-$HOME/.local/share}. Does not touch the repository, the
conda environment, ~/.split-probe-designer data, run history, user
assets, the launcher log, or the canonical repo icon -- none of those are
deleted by this script.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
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

REMOVED_SOMETHING=0

# [P324M] Sanity check before removal: only remove the launcher directory
# if it actually looks like our own install (contains our launcher
# script), so a misconfigured XDG_DATA_HOME can never delete an unrelated
# directory that merely happens to share the app id.
if [ -L "${LAUNCHER_DIR}" ]; then
  echo "Refusing to use symlinked launcher directory: ${LAUNCHER_DIR}" >&2
  exit 1
elif [ -d "${LAUNCHER_DIR}" ]; then
  if [ -f "${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" ] && [ ! -L "${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" ]; then
    if [ -L "${LAUNCHER_DIR}/repo_root.txt" ] || [ -L "${LAUNCHER_DIR}/env_name.txt" ]; then
      echo "Refusing to remove symlinked launcher configuration." >&2
      exit 1
    fi
    rm -f "${LAUNCHER_DIR}/${LINUX_LAUNCHER_NAME}" "${LAUNCHER_DIR}/repo_root.txt" "${LAUNCHER_DIR}/env_name.txt" || exit 1
    # Preserve all other files including potentially user-managed data.
    rmdir "${LAUNCHER_DIR}" 2>/dev/null || true
    echo "Removed launcher-owned files from: ${LAUNCHER_DIR}"
    REMOVED_SOMETHING=1
  else
    echo "Refusing to remove ${LAUNCHER_DIR}: it does not look like a Split Probe Designer launcher directory (missing ${LINUX_LAUNCHER_NAME})." >&2
    exit 1
  fi
else
  echo "Nothing to remove: ${LAUNCHER_DIR} does not exist."
fi

# [P324M] Sanity check before removal: only remove the .desktop entry if
# it actually looks like ours (matches our Name= / Icon=).
if [ -f "${DESKTOP_FILE}" ]; then
  if grep -q "^Icon=${APP_ID}$" "${DESKTOP_FILE}" 2>/dev/null; then
    rm -f "${DESKTOP_FILE}"
    echo "Removed: ${DESKTOP_FILE}"
    REMOVED_SOMETHING=1
  else
    echo "Refusing to remove ${DESKTOP_FILE}: it does not look like a Split Probe Designer desktop entry (missing Icon=${APP_ID})." >&2
    exit 1
  fi
else
  echo "Nothing to remove: ${DESKTOP_FILE} does not exist."
fi

for size in "${ICON_SIZES[@]}"; do
  icon_path="${ICON_BASE_DIR}/${size}x${size}/apps/${APP_ID}.png"
  if [ -f "${icon_path}" ]; then
    rm -f "${icon_path}"
    echo "Removed: ${icon_path}"
    REMOVED_SOMETHING=1
  fi
done

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${DESKTOP_DIR}" >/dev/null 2>&1 \
    && echo "update-desktop-database: OK" \
    || echo "update-desktop-database: ran but reported an error (non-fatal)"
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${ICON_BASE_DIR}" >/dev/null 2>&1 \
    && echo "gtk-update-icon-cache: OK" \
    || echo "gtk-update-icon-cache: ran but reported an error (non-fatal)"
fi

echo ""
if [ "${REMOVED_SOMETHING}" -eq 1 ]; then
  echo "Uninstall complete."
else
  echo "Nothing was installed; nothing to uninstall."
fi
echo "Untouched: repository, conda environment, ~/.split-probe-designer data, launcher log, canonical repo icon."
