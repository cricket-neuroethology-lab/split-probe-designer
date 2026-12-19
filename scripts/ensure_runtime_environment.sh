#!/usr/bin/env bash
# [P322G] Canonical create/repair orchestrator for the split-probe-designer
# conda runtime environment.
#
# This script is a thin shell wrapper around
# scripts/audit_runtime_environment.py. All status-determination logic
# (conda discovery, environment existence, Python compatibility, required
# package/tool checks) lives in Python
# (src/split_probe_designer/external/runtime_environment.py) so it stays
# unit-testable; this script only reacts to the audit's machine-readable
# output and issues the minimal conda command needed.
#
# Safety contract:
#   - never deletes an existing conda environment
#   - never runs a blanket `conda env update -f environment.yml`
#     (that could silently upgrade/downgrade unrelated packages)
#   - never installs conda/Miniconda/Anaconda itself
#   - MISSING           -> create the named env from environment.yml
#   - REPAIR_REQUIRED   -> conda-install only the specific missing
#                          required package(s); other REQUIRED_CHECK_NAMES
#                          gaps that have no known package mapping (e.g.
#                          APP_IMPORT) are reported, not "fixed" blindly
#   - INCOMPATIBLE / CONDA_NOT_FOUND -> stop, explicit error, no action
#
# Exit code contract: after a create/repair action, this script re-runs
# the audit and exits with *that* result's own code (see
# scripts/audit_runtime_environment.py). If an action was needed but not
# confirmed (see --yes/--non-interactive below), it exits with the
# pre-action status code instead, without having changed anything.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENVIRONMENT_YML="${REPO_ROOT}/environment.yml"
AUDIT_SCRIPT="${SCRIPT_DIR}/audit_runtime_environment.py"
PYTHON_BIN="${PYTHON_BIN:-python3}"

ENV_NAME="split-probe-designer-v2.1.0"
ASSUME_YES=0
NON_INTERACTIVE=0
ALLOW_REPAIR_EXISTING=1

usage() {
  cat <<'EOF'
Usage: ensure_runtime_environment.sh [--env-name NAME]
                                     [--environment-file FILE]
                                     [--no-repair-existing]
                                     [--yes] [--non-interactive]

Audits, and -- only with confirmation -- creates or repairs the conda
runtime environment used by split-probe-designer.

  --env-name NAME     Conda environment name to audit/create/repair
                       (default: split-probe-designer-v2.1.0).
  --environment-file FILE
                       Definition used only to create a missing environment
                       (default: environment.yml).
  --no-repair-existing
                       Never modify an existing environment. Stop if its
                       read-only audit is not READY.
  --yes                Assume "yes" to any confirmation prompt (needed for
                       non-interactive/installer use together with
                       --non-interactive, or on its own to skip prompts in
                       an interactive shell).
  --non-interactive    Never prompt. Without --yes, this means any action
                       that would need confirmation is skipped (nothing is
                       changed) and the script exits with the pre-action
                       status code.

This script never deletes an existing environment, never runs a blanket
`conda env update`, and never installs conda itself.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --env-name)
      ENV_NAME="${2:?--env-name requires a value}"
      shift 2
      ;;
    --environment-file)
      ENVIRONMENT_YML="${2:?--environment-file requires a value}"
      shift 2
      ;;
    --no-repair-existing)
      ALLOW_REPAIR_EXISTING=0
      shift
      ;;
    --yes)
      ASSUME_YES=1
      shift
      ;;
    --non-interactive)
      NON_INTERACTIVE=1
      shift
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

if [ ! -f "${ENVIRONMENT_YML}" ] || [ -L "${ENVIRONMENT_YML}" ]; then
  echo "[ensure_runtime_environment] Invalid environment definition: ${ENVIRONMENT_YML}" >&2
  exit 64
fi

confirm() {
  local prompt="$1"
  if [ "${ASSUME_YES}" -eq 1 ]; then
    return 0
  fi
  if [ "${NON_INTERACTIVE}" -eq 1 ]; then
    return 1
  fi
  read -r -p "${prompt} [y/N] " reply
  case "${reply}" in
    [yY][eE][sS]|[yY]) return 0 ;;
    *) return 1 ;;
  esac
}

extract_field() {
  # extract_field <key> <<<"$audit_output"
  local key="$1"
  grep "^${key}=" | head -1 | cut -d= -f2-
}

run_audit() {
  "${PYTHON_BIN}" "${AUDIT_SCRIPT}" --env-name "${ENV_NAME}"
}

status_to_exit_code() {
  case "$1" in
    READY) echo 0 ;;
    REPAIR_REQUIRED) echo 1 ;;
    MISSING) echo 2 ;;
    INCOMPATIBLE) echo 3 ;;
    CONDA_NOT_FOUND) echo 4 ;;
    *) echo 10 ;;
  esac
}

AUDIT_OUTPUT="$(run_audit)" || true
echo "${AUDIT_OUTPUT}"
ENV_STATUS="$(printf '%s\n' "${AUDIT_OUTPUT}" | extract_field ENV_STATUS)"
CONDA_EXECUTABLE="$(printf '%s\n' "${AUDIT_OUTPUT}" | extract_field CONDA_EXECUTABLE)"

if [ -z "${ENV_STATUS}" ]; then
  echo "[ensure_runtime_environment] Could not parse audit output; aborting without changes." >&2
  exit 10
fi

case "${ENV_STATUS}" in
  READY)
    echo "[ensure_runtime_environment] '${ENV_NAME}' is READY. Nothing to do."
    exit 0
    ;;

  CONDA_NOT_FOUND)
    echo "[ensure_runtime_environment] No conda executable found. This script will not download or install Miniconda/Anaconda. Install conda yourself, then re-run." >&2
    exit 4
    ;;

  INCOMPATIBLE)
    echo "[ensure_runtime_environment] '${ENV_NAME}' is INCOMPATIBLE (not safely auto-repairable -- e.g. wrong Python major/minor version, or the environment could not be probed). Manual intervention required; no changes made." >&2
    exit 3
    ;;

  MISSING)
    echo "[ensure_runtime_environment] '${ENV_NAME}' does not exist yet."
    if confirm "Create conda environment '${ENV_NAME}' from ${ENVIRONMENT_YML}?"; then
      "${CONDA_EXECUTABLE}" env create -n "${ENV_NAME}" -f "${ENVIRONMENT_YML}"
    else
      echo "[ensure_runtime_environment] Not confirmed; not creating. Re-run with --yes to proceed non-interactively." >&2
      exit 2
    fi
    ;;

  REPAIR_REQUIRED)
    echo "[ensure_runtime_environment] '${ENV_NAME}' exists but is missing required packages/tools."
    if [ "${ALLOW_REPAIR_EXISTING}" -ne 1 ]; then
      echo "[ensure_runtime_environment] Existing-environment repair is disabled; no changes made." >&2
      exit 1
    fi
    MISSING_PACKAGES="$("${PYTHON_BIN}" "${AUDIT_SCRIPT}" --env-name "${ENV_NAME}" --print-repair-packages)" || true
    if [ -z "${MISSING_PACKAGES}" ]; then
      echo "[ensure_runtime_environment] REPAIR_REQUIRED, but no known conda package maps to the failing check(s) -- see the detail lines above (this commonly means APP_IMPORT failed, which is a source-tree/PYTHONPATH problem, not something 'conda install' can fix). Not attempting automatic repair; please inspect manually." >&2
      exit 1
    fi
    echo "[ensure_runtime_environment] Package(s) to install: $(printf '%s' "${MISSING_PACKAGES}" | tr '\n' ' ')"
    if confirm "Install the above package(s) into '${ENV_NAME}' via conda install? (existing packages are never removed)"; then
      # shellcheck disable=SC2086
      "${CONDA_EXECUTABLE}" install -n "${ENV_NAME}" -c conda-forge -c bioconda -y $(printf '%s' "${MISSING_PACKAGES}" | tr '\n' ' ')
    else
      echo "[ensure_runtime_environment] Not confirmed; not installing. Re-run with --yes to proceed non-interactively." >&2
      exit 1
    fi
    ;;

  *)
    echo "[ensure_runtime_environment] Unrecognized ENV_STATUS='${ENV_STATUS}'; aborting without changes." >&2
    exit 10
    ;;
esac

echo ""
echo "[ensure_runtime_environment] Re-running audit after action..."
FINAL_OUTPUT="$(run_audit)" || true
echo "${FINAL_OUTPUT}"
FINAL_STATUS="$(printf '%s\n' "${FINAL_OUTPUT}" | extract_field ENV_STATUS)"
exit "$(status_to_exit_code "${FINAL_STATUS}")"
