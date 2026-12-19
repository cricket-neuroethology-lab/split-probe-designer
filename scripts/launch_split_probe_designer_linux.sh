#!/bin/bash
# [P324B] Common launcher runtime for split-probe-designer on Linux/Ubuntu.
#
# This is the Linux sibling of scripts/launch_split_probe_designer.sh
# (macOS). It is NOT a modification of that file and does not replace it
# -- the two are installed and invoked independently per platform. This
# script is designed to be installed as the `Exec=` target of a .desktop
# entry (see scripts/install_ubuntu_launcher.sh), but also runs correctly
# when invoked directly from a repo checkout
# (bash scripts/launch_split_probe_designer_linux.sh) for manual testing.
#
# It never re-implements conda environment creation/repair -- it only
# calls scripts/audit_runtime_environment.py (P322) to confirm the
# environment is READY, then execs the GUI via
# `conda run -n <env> python scripts/launch_app.py`.
#
# Deliberately does not depend on interactive-shell initialization
# (.bashrc / .profile / .zshrc / `conda activate`): a desktop-entry launch
# does not source any shell rc file, and all paths below are resolved
# either from this script's own on-disk location or from known fixed
# candidates -- never from PATH assumptions that only hold in an
# interactive terminal.

set -u
# NOTE: intentionally *not* `set -e` for the whole script -- the GUI
# process's own exit code must be captured and logged, not treated as a
# fatal shell error (see the guarded invocation near the bottom).

LAUNCHER_VERSION="1"
ENV_NAME="split-probe-designer-v2.1.0"

# [P324B-1] Resolve this script's own installed location.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Installed launchers persist the environment selected by the installer.
# Direct source-checkout execution keeps the historical default above.
ENV_NAME_CONFIG="${SCRIPT_DIR}/env_name.txt"
if [ -L "${ENV_NAME_CONFIG}" ]; then
  echo "Unsafe symlinked environment-name configuration: ${ENV_NAME_CONFIG}" >&2
  exit 1
elif [ -f "${ENV_NAME_CONFIG}" ]; then
  RECORDED_ENV_NAME="$(cat "${ENV_NAME_CONFIG}")"
  case "${RECORDED_ENV_NAME}" in
    ""|*[!A-Za-z0-9_.-]*)
      echo "Invalid environment name in ${ENV_NAME_CONFIG}" >&2
      exit 1
      ;;
    *) ENV_NAME="${RECORDED_ENV_NAME}" ;;
  esac
fi

# [P324B-1/P324H] Resolve the repository root. When installed by
# scripts/install_ubuntu_launcher.sh, repo_root.txt sits next to this
# script in the installed launcher directory and is canonical. When run
# directly from a repo checkout's scripts/ directory (no such file next
# to it), fall back to deriving the repo root from this script's own
# location, exactly like scripts/launch_app.py.
REPO_ROOT_CONFIG="${SCRIPT_DIR}/repo_root.txt"
if [ -f "${REPO_ROOT_CONFIG}" ]; then
  REPO_ROOT="$(cat "${REPO_ROOT_CONFIG}")"
else
  REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
fi

# Optional override for manual/test invocation only; a .desktop Exec=
# never passes arguments to a menu-launched app, so this must default
# correctly with zero args.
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

# [P324C] Logging -- XDG_STATE_HOME (falls back to ~/.local/state).
# Source of truth for failure diagnosis (see P324D); silent failure is
# not permitted, so every log() call also echoes to stderr regardless of
# whether the log *file* write itself succeeds.
STATE_HOME="${XDG_STATE_HOME:-${HOME}/.local/state}"
LOG_DIR="${STATE_HOME}/split-probe-designer"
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

# [P324D] Native failure notification. Priority: zenity error dialog ->
# notify-send desktop notification -> stderr + launcher.log only. Must
# never crash the launcher itself if neither command is available or a
# notification command itself fails -- the log file remains the source
# of truth either way.
show_failure_alert() {
  local message="$1"
  if command -v zenity >/dev/null 2>&1; then
    zenity --error --title="Split Probe Designer" --text="${message}" >/dev/null 2>&1 \
      && return 0
    log "zenity notification failed (non-fatal; see log for the real error above)."
  fi
  if command -v notify-send >/dev/null 2>&1; then
    notify-send "Split Probe Designer" "${message}" >/dev/null 2>&1 \
      && return 0
    log "notify-send notification failed (non-fatal; see log for the real error above)."
  fi
  log "No notification command (zenity/notify-send) available or all failed; log file is the source of truth."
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

# [P324H] Repo-moved contract: an explicit, actionable error rather than a
# confusing downstream failure.
if [ ! -d "${REPO_ROOT}" ] || [ ! -f "${REPO_ROOT}/scripts/launch_app.py" ]; then
  fail "Repository moved or no longer exists (expected at: ${REPO_ROOT}). Re-run the installer."
fi

AUDIT_SCRIPT="${REPO_ROOT}/scripts/audit_runtime_environment.py"
if [ ! -f "${AUDIT_SCRIPT}" ]; then
  fail "Runtime environment audit script not found (expected at: ${AUDIT_SCRIPT}). Repository may be incomplete; re-run the installer."
fi

# [P324B-3] Locate *a* Python interpreter capable of running the (pure
# stdlib) audit script. This is not conda-environment logic -- it is the
# minimal bootstrap needed to invoke scripts/audit_runtime_environment.py
# at all, since a desktop-entry-launched process's PATH cannot be assumed
# to include python3. Mirrors the same "known fixed locations" philosophy
# as tool_resolver.find_conda_candidates(), independently, because that
# is Python code and cannot itself be invoked before a bootstrap
# interpreter is found. The audit script itself must remain importable
# under any of these (see [P323R note] in process_utils.py /
# tool_resolver.py / runtime_environment.py -- no dataclass slots=True on
# that import path, for exactly this reason).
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
    "/opt/anaconda3/bin/python3" \
    "/opt/miniconda3/bin/python3" \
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
