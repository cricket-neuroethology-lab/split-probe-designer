#!/bin/bash
# [P323I] Uninstalls the split-probe-designer macOS .app bundle.
#
# Removes ONLY the .app bundle at the install location. Never touches:
#   - the git repository
#   - the conda environment
#   - ~/.split-probe-designer (asset store / run history / app settings)
#   - the launcher log (~/Library/Logs/SplitProbeDesigner/launcher.log)
#
# None of the above are auto-deleted by this script, by design.

set -u

APP_NAME="Split Probe Designer"
INSTALL_DIR="${HOME}/Applications"

usage() {
  cat <<'EOF'
Usage: uninstall_macos_launcher.sh [--install-dir DIR]

Removes only the "Split Probe Designer.app" bundle (default location:
~/Applications). Does not touch the repository, the conda environment,
~/.split-probe-designer data, run history, user assets, or the launcher
log -- none of those are deleted by this script.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --install-dir)
      INSTALL_DIR="${2:?--install-dir requires a value}"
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

if [ ! -d "${APP_BUNDLE}" ]; then
  echo "Nothing to uninstall: ${APP_BUNDLE} does not exist."
  exit 0
fi

# [P323I] Sanity check before removal: only remove something that actually
# looks like our own bundle (has Contents/Info.plist with our identifier),
# so a misconfigured --install-dir can never delete an unrelated directory
# that merely happens to share the app name.
if [ ! -f "${APP_BUNDLE}/Contents/Info.plist" ] || ! grep -q "org.cricketneuroethology.split-probe-designer" "${APP_BUNDLE}/Contents/Info.plist" 2>/dev/null; then
  echo "Refusing to remove ${APP_BUNDLE}: it does not look like a Split Probe Designer bundle (missing/unexpected Info.plist)." >&2
  exit 1
fi

rm -rf "${APP_BUNDLE}"
echo "Removed: ${APP_BUNDLE}"
echo "Untouched: repository, conda environment, ~/.split-probe-designer data, launcher log."
