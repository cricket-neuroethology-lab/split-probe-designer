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

LAUNCHER_VERSION="1"
ENV_NAME="split-probe-designer"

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

# [P323C] Logging -- ~/Library/Logs/SplitProbeDesigner/launcher.log.
# Source of truth for failure diagnosis (see P323D); silent failure is
# not permitted, so every log() call also echoes to stderr regardless of
# whether the log *file* write itself succeeds.
LOG_DIR="${HOME}/Library/Logs/SplitProbeDesigner"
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

# [P323F] Repo-moved contract: an explicit, actionable error rather than a
# confusing downstream failure.
if [ ! -d "${REPO_ROOT}" ] || [ ! -f "${REPO_ROOT}/scripts/launch_app.py" ]; then
  fail "Repository moved or no longer exists (expected at: ${REPO_ROOT}). Re-run the installer."
fi

AUDIT_SCRIPT="${REPO_ROOT}/scripts/audit_runtime_environment.py"
if [ ! -f "${AUDIT_SCRIPT}" ]; then
  fail "Runtime environment audit script not found (expected at: ${AUDIT_SCRIPT}). Repository may be incomplete; re-run the installer."
fi

# [P323B-4] Locate *a* Python interpreter capable of running the (pure
# stdlib) audit script. This is not conda-environment logic -- it is the
# minimal bootstrap needed to invoke scripts/audit_runtime_environment.py
# at all, since a Finder-launched process's PATH cannot be assumed to
# include python3. Mirrors the same "known fixed locations" philosophy as
# tool_resolver.find_conda_candidates(), independently, because that is
# Python code and cannot itself be invoked before a bootstrap interpreter
# is found.
find_bootstrap_python() {
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  local candidate
  for candidate in \
    "${HOME}/anaconda3/bin/python3" \
    "${HOME}/miniconda3/bin/python3" \
    "${HOME}/mambaforge/bin/python3" \
    "${HOME}/miniforge3/bin/python3" \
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

BOOTSTRAP_PYTHON="$(find_bootstrap_python)"
if [ -z "${BOOTSTRAP_PYTHON}" ]; then
  fail "No python3 interpreter found (checked PATH and known Anaconda/Miniconda locations) to run the environment audit."
fi
log "bootstrap python: ${BOOTSTRAP_PYTHON}"

# [P322 reuse] Read-only audit -- never creates/repairs here. Consumed by
# scripts/ensure_runtime_environment.sh (installer-time) and by this
# launcher (launch-time) alike, so both stay in sync automatically.
AUDIT_OUTPUT="$("${BOOTSTRAP_PYTHON}" "${AUDIT_SCRIPT}" --env-name "${ENV_NAME}" --quiet 2>&1)"
AUDIT_EXIT_CODE=$?
log "audit output:"
while IFS= read -r audit_line; do
  log "  ${audit_line}"
done <<<"${AUDIT_OUTPUT}"

ENV_STATUS="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^ENV_STATUS=' | head -1 | cut -d= -f2-)"
CONDA_EXECUTABLE="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^CONDA_EXECUTABLE=' | head -1 | cut -d= -f2-)"
PYTHON_VERSION="$(printf '%s\n' "${AUDIT_OUTPUT}" | grep '^PYTHON_VERSION=' | head -1 | cut -d= -f2-)"

log "audit exit code: ${AUDIT_EXIT_CODE}"
log "audit status: ${ENV_STATUS:-UNKNOWN}"
log "conda executable: ${CONDA_EXECUTABLE:-(none)}"
log "python version (env): ${PYTHON_VERSION:-(unknown)}"

if [ "${ENV_STATUS}" != "READY" ]; then
  fail "Runtime environment is not ready (status: ${ENV_STATUS:-UNKNOWN}). Run scripts/ensure_runtime_environment.sh from a terminal to diagnose/repair, then re-launch."
fi

if [ -z "${CONDA_EXECUTABLE}" ]; then
  fail "Environment audit reported READY but no conda executable was recorded; this should not happen. See audit output above in the log."
fi

GUI_ENTRY="${REPO_ROOT}/scripts/launch_app.py"
log "launch command: ${CONDA_EXECUTABLE} run -n ${ENV_NAME} python ${GUI_ENTRY}"

if [ "${LOG_DIR_READY}" -eq 1 ]; then
  "${CONDA_EXECUTABLE}" run -n "${ENV_NAME}" python "${GUI_ENTRY}" >>"${LOG_FILE}" 2>&1
  GUI_EXIT_CODE=$?
else
  "${CONDA_EXECUTABLE}" run -n "${ENV_NAME}" python "${GUI_ENTRY}" 1>&2 2>&1
  GUI_EXIT_CODE=$?
fi

log "GUI process exit status: ${GUI_EXIT_CODE}"

if [ "${GUI_EXIT_CODE}" -ne 0 ]; then
  fail "Split Probe Designer exited with a non-zero status (${GUI_EXIT_CODE}). See the log above for details."
fi

log "===== Split Probe Designer launcher end (success) ====="
exit 0
