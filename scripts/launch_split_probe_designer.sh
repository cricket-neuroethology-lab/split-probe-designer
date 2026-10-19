#!/bin/bash
# [P323B] Common launcher runtime for split-probe-designer.
#
# This script is designed to be installed as the Contents/MacOS/<exe> of
# a macOS .app bundle (see scripts/install_macos_launcher.sh), but also
# runs correctly when invoked directly from a repo checkout
# (bash scripts/launch_split_probe_designer.sh) for manual testing.
#
# It never re-implements conda environment creation/repair -- it only
# calls scripts/audit_runtime_environment.py (P322) to confirm the
# environment is READY, then execs the GUI via
# `conda run -n <env> python scripts/launch_app.py`.
#
# Deliberately does not depend on interactive-shell initialization
# (.zshrc / .bashrc / `conda activate`): this script is a plain,
# non-interactive shebang script (Finder/LaunchServices invoke it without
# sourcing any shell rc file), and all paths below are resolved either
# from this script's own on-disk location or from known fixed
# candidates -- never from PATH assumptions that only hold in an
# interactive terminal.

set -u
# NOTE: intentionally *not* `set -e` for the whole script -- the GUI
# process's own exit code must be captured and logged, not treated as a
# fatal shell error (see the guarded invocation near the bottom).

LAUNCHER_VERSION="2"
ENV_NAME="split-probe-designer"

# A packaged application source tree is a release payload, not a Python
# bytecode cache. Prevent bootstrap and environment interpreters from trying
# to create/replace __pycache__ files inside the .app bundle at launch time.
export PYTHONDONTWRITEBYTECODE=1

# [P323B-1] Resolve this script's own installed location.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# [P323B-2/P323F] Resolve the repository root. When installed inside a
# .app bundle, Contents/Resources/repo_root.txt (written by the installer)
# is canonical. When run directly from a repo checkout's scripts/
# directory (no such file next to it), fall back to deriving the repo
# root from this script's own location, exactly like scripts/launch_app.py.
REPO_ROOT_CONFIG="${SCRIPT_DIR}/../Resources/repo_root.txt"
if [ -f "${REPO_ROOT_CONFIG}" ]; then
  REPO_ROOT="$(cat "${REPO_ROOT_CONFIG}")"
  case "${REPO_ROOT}" in
    '@BUNDLE_RESOURCES@/'*)
      REPO_ROOT="${SCRIPT_DIR}/../Resources/${REPO_ROOT#@BUNDLE_RESOURCES@/}"
      ;;
  esac
else
  REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
fi

# Optional override for manual/test invocation only; Finder never passes
# arguments to a double-clicked .app, so this must default correctly with
# zero args. Unknown/legacy arguments (e.g. macOS's old -psn_... process
# serial number) are ignored rather than treated as errors.
while [ $# -gt 0 ]; do
  case "$1" in
    --env-name)
      ENV_NAME="${2:-${ENV_NAME}}"
      shift 2
      ;;
    *)
      shift
      ;;
  esac
done

# Locate a bootstrap interpreter before changing HOME. LaunchServices does
# not preserve a caller-provided HOME, so a test bundle must establish its
# own isolation contract before the first log or application-data write.
find_bootstrap_python() {
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  local candidate
  for candidate in \
    "${REAL_LOGIN_HOME}/anaconda3/bin/python3" \
    "${REAL_LOGIN_HOME}/miniconda3/bin/python3" \
    "${REAL_LOGIN_HOME}/mambaforge/bin/python3" \
    "${REAL_LOGIN_HOME}/miniforge3/bin/python3" \
    "/opt/anaconda3/bin/python3" \
    "/opt/conda/bin/python3" \
    "/usr/bin/python3"
  do
    if [ -x "${candidate}" ]; then
      echo "${candidate}"
      return 0
    fi
  done
  return 1
}

REAL_LOGIN_HOME="${HOME}"
BOOTSTRAP_PYTHON="$(find_bootstrap_python)"
if [ -z "${BOOTSTRAP_PYTHON}" ]; then
  echo "ERROR: No python3 interpreter found to validate launch isolation." >&2
  exit 1
fi

ISOLATION_CONFIG="${SCRIPT_DIR}/../Resources/isolation_root.txt"
ISOLATION_HELPER="${SCRIPT_DIR}/resolve_launch_isolation.py"
if [ -f "${ISOLATION_CONFIG}" ]; then
  if [ ! -f "${ISOLATION_HELPER}" ]; then
    echo "ERROR: Isolation is configured but its validator is missing." >&2
    exit 1
  fi
  VALIDATED_ISOLATION_ROOT="$("${BOOTSTRAP_PYTHON}" "${ISOLATION_HELPER}" --config "${ISOLATION_CONFIG}" --real-home "${REAL_LOGIN_HOME}" 2>&1)"
  ISOLATION_EXIT_CODE=$?
  if [ "${ISOLATION_EXIT_CODE}" -ne 0 ]; then
    echo "ERROR: Invalid launch isolation configuration: ${VALIDATED_ISOLATION_ROOT}" >&2
    exit 1
  fi
  if { [ -n "${SPLIT_PROBE_DESIGNER_ISOLATION:-}" ] && [ "${SPLIT_PROBE_DESIGNER_ISOLATION}" != "1" ]; } || \
     { [ -n "${SPLIT_PROBE_DESIGNER_DATA_ROOT:-}" ] && [ "${SPLIT_PROBE_DESIGNER_DATA_ROOT}" != "${VALIDATED_ISOLATION_ROOT}" ]; }; then
    echo "ERROR: Launch isolation configuration conflicts with inherited environment." >&2
    exit 1
  fi
  export SPLIT_PROBE_DESIGNER_ISOLATION=1
  export SPLIT_PROBE_DESIGNER_DATA_ROOT="${VALIDATED_ISOLATION_ROOT}"
  export SPLIT_PROBE_DESIGNER_REAL_HOME="${REAL_LOGIN_HOME}"
  export HOME="${VALIDATED_ISOLATION_ROOT}/home"
  export XDG_CONFIG_HOME="${VALIDATED_ISOLATION_ROOT}/config"
  export XDG_CACHE_HOME="${VALIDATED_ISOLATION_ROOT}/cache"
  export XDG_DATA_HOME="${VALIDATED_ISOLATION_ROOT}/data"
  export XDG_STATE_HOME="${VALIDATED_ISOLATION_ROOT}/state"
  export TMPDIR="${VALIDATED_ISOLATION_ROOT}/tmp"
  if ! mkdir -p "${HOME}" "${XDG_CONFIG_HOME}" "${XDG_CACHE_HOME}" "${XDG_DATA_HOME}" "${XDG_STATE_HOME}" "${TMPDIR}" "${VALIDATED_ISOLATION_ROOT}/logs"; then
    echo "ERROR: Could not initialize launch isolation directories." >&2
    exit 1
  fi
  LOG_DIR="${VALIDATED_ISOLATION_ROOT}/logs"
elif [ -n "${SPLIT_PROBE_DESIGNER_ISOLATION:-}" ] || [ -n "${SPLIT_PROBE_DESIGNER_DATA_ROOT:-}" ]; then
  echo "ERROR: Inherited isolation variables are not authorized by this application bundle." >&2
  exit 1
else
  LOG_DIR="${HOME}/Library/Logs/SplitProbeDesigner"
fi

# [P323C] Logging -- the isolated root for acceptance bundles, otherwise
# ~/Library/Logs/SplitProbeDesigner/launcher.log.
# Source of truth for failure diagnosis (see P323D); silent failure is
# not permitted, so every log() call also echoes to stderr regardless of
# whether the log *file* write itself succeeds.
LOG_FILE="${LOG_DIR}/launcher.log"
LOG_DIR_READY=0
if mkdir -p "${LOG_DIR}" 2>/dev/null; then
  LOG_DIR_READY=1
fi

log() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S %z')] $*"
  if [ "${LOG_DIR_READY}" -eq 1 ]; then
    echo "${line}" >>"${LOG_FILE}" 2>/dev/null
  fi
  echo "${line}" >&2
}

escape_for_applescript() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# [P323D] Native failure notification via osascript when available. Must
# never crash the launcher itself if osascript is missing or fails -- the
# log file remains the source of truth either way. Uses `display
# notification` (a non-modal Notification Center banner) rather than
# `display alert` (a modal dialog): `display alert` blocks osascript until
# the user clicks a button, which would leave this launcher process (and
# therefore its exit-status reporting) hanging until dismissed -- with no
# terminal visible under a Finder launch, there would be nothing telling
# the user a dialog is even waiting. A notification is fire-and-forget.
show_failure_alert() {
  local message="$1"
  if ! command -v osascript >/dev/null 2>&1; then
    log "osascript not available; skipping native notification."
    return 0
  fi
  local escaped
  escaped="$(escape_for_applescript "${message}")"
  osascript -e "display notification \"${escaped}\" with title \"Split Probe Designer\" subtitle \"Could not start\"" \
    >/dev/null 2>&1 \
    || log "osascript notification itself failed (non-fatal; see log for the real error above)."
  return 0
}

fail() {
  local reason="$1"
  log "ERROR: ${reason}"
  show_failure_alert "${reason} -- see log: ${LOG_FILE}"
  exit 1
}

if [ "${LOG_DIR_READY}" -ne 1 ]; then
  # Still not silent: stderr already has it via log(); note it explicitly
  # since the rest of this run's history will only exist there.
  log "WARNING: could not create log directory ${LOG_DIR}; logging to stderr only for this run."
fi

log "===== Split Probe Designer launcher start ====="
log "launcher version: ${LAUNCHER_VERSION}"
log "OS/uname: $(uname -a 2>&1)"
log "repo root: ${REPO_ROOT}"
log "environment name: ${ENV_NAME}"
log "inherited CONDA_EXE: ${CONDA_EXE:-<unset>}"
log "real login home: ${REAL_LOGIN_HOME}"
log "effective HOME: ${HOME}"
log "XDG config/cache/data/state: ${XDG_CONFIG_HOME:-<unset>} | ${XDG_CACHE_HOME:-<unset>} | ${XDG_DATA_HOME:-<unset>} | ${XDG_STATE_HOME:-<unset>}"
log "TMPDIR: ${TMPDIR:-<unset>}"
log "isolation root: ${SPLIT_PROBE_DESIGNER_DATA_ROOT:-<normal user mode>}"

# [P323F] Repo-moved contract: an explicit, actionable error rather than a
# confusing downstream failure.
if [ ! -d "${REPO_ROOT}" ] || [ ! -f "${REPO_ROOT}/scripts/launch_app.py" ]; then
  fail "Repository moved or no longer exists (expected at: ${REPO_ROOT}). Re-run the installer."
fi

AUDIT_SCRIPT="${REPO_ROOT}/scripts/audit_runtime_environment.py"
if [ ! -f "${AUDIT_SCRIPT}" ]; then
  fail "Runtime environment audit script not found (expected at: ${AUDIT_SCRIPT}). Repository may be incomplete; re-run the installer."
fi

log "bootstrap python: ${BOOTSTRAP_PYTHON}"

# [P322 reuse] Read-only audit -- never creates/repairs here. Consumed by
# scripts/ensure_runtime_environment.sh (installer-time) and by this
# launcher (launch-time) alike, so both stay in sync automatically.
AUDIT_OUTPUT="$("${BOOTSTRAP_PYTHON}" "${AUDIT_SCRIPT}" --env-name "${ENV_NAME}" 2>&1)"
AUDIT_EXIT_CODE=$?
log "audit output:"
while IFS= read -r audit_line; do
  log "  ${audit_line}"
done <<<"${AUDIT_OUTPUT}"

ENV_STATUS="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^ENV_STATUS=' | head -1 | cut -d= -f2-)"
CONDA_EXECUTABLE="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^CONDA_EXECUTABLE=' | head -1 | cut -d= -f2-)"
PYTHON_VERSION="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^PYTHON_VERSION=' | head -1 | cut -d= -f2-)"
ENV_PYTHON_EXECUTABLE="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^ENV_PYTHON_EXECUTABLE=' | head -1 | cut -d= -f2-)"

log "audit exit code: ${AUDIT_EXIT_CODE}"
log "audit status: ${ENV_STATUS:-UNKNOWN}"
log "conda executable: ${CONDA_EXECUTABLE:-(none)}"
log "python version (env): ${PYTHON_VERSION:-(unknown)}"
log "environment python: ${ENV_PYTHON_EXECUTABLE:-(none)}"

if [ "${ENV_STATUS}" != "READY" ]; then
  fail "Runtime environment is not ready (status: ${ENV_STATUS:-UNKNOWN}). Run scripts/ensure_runtime_environment.sh from a terminal to diagnose/repair, then re-launch."
fi

if [ -z "${CONDA_EXECUTABLE}" ]; then
  fail "Environment audit reported READY but no conda executable was recorded; this should not happen. See audit output above in the log."
fi
if [ -z "${ENV_PYTHON_EXECUTABLE}" ] || [ ! -x "${ENV_PYTHON_EXECUTABLE}" ]; then
  fail "Environment audit reported READY but no executable environment Python was recorded. See audit output above in the log."
fi

GUI_ENTRY="${REPO_ROOT}/scripts/launch_app.py"
ENV_BIN_DIR="$(dirname "${ENV_PYTHON_EXECUTABLE}")"
export PATH="${ENV_BIN_DIR}:${PATH}"
log "launch command: ${ENV_PYTHON_EXECUTABLE} ${GUI_ENTRY}"

if [ "${LOG_DIR_READY}" -eq 1 ]; then
  "${ENV_PYTHON_EXECUTABLE}" "${GUI_ENTRY}" >>"${LOG_FILE}" 2>&1
  GUI_EXIT_CODE=$?
else
  "${ENV_PYTHON_EXECUTABLE}" "${GUI_ENTRY}" 1>&2 2>&1
  GUI_EXIT_CODE=$?
fi

log "GUI process exit status: ${GUI_EXIT_CODE}"

if [ "${GUI_EXIT_CODE}" -ne 0 ]; then
  fail "Split Probe Designer exited with a non-zero status (${GUI_EXIT_CODE}). See the log above for details."
fi

log "===== Split Probe Designer launcher end (success) ====="
exit 0
