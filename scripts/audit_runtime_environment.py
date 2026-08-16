#!/usr/bin/env python3
"""[P322F] Read-only, machine- and human-readable audit of the
split-probe-designer conda runtime environment.

Exit code contract (mirrors
src/split_probe_designer/external/runtime_environment.py):
  0  READY             -- nothing to do
  1  REPAIR_REQUIRED   -- env exists, compatible Python, some required
                          package/tool missing
  2  MISSING           -- named conda environment does not exist yet
  3  INCOMPATIBLE       -- env exists but is not safely auto-repairable
                          (e.g. wrong Python major/minor)
  4  CONDA_NOT_FOUND    -- no conda executable could be discovered

This script performs no installs, upgrades, downgrades, or deletions --
see scripts/ensure_runtime_environment.sh for the (confirmation-gated)
create/repair orchestrator that consumes this script's output.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# [P0003]-style bootstrap, matching scripts/launch_app.py: working-
# directory independent, no PYTHONPATH requirement.
REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from split_probe_designer.external.runtime_environment import (  # noqa: E402
    CANONICAL_ENV_NAME,
    audit_runtime_environment,
    repair_packages,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit the split-probe-designer conda runtime environment (read-only).",
    )
    parser.add_argument(
        "--env-name",
        default=CANONICAL_ENV_NAME,
        help=f"Conda environment name to audit (default: {CANONICAL_ENV_NAME}).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Print only the machine-readable KEY=VALUE lines (no detail/message lines).",
    )
    parser.add_argument(
        "--print-repair-packages",
        action="store_true",
        help=(
            "Print only the conda package specs needed to repair the "
            "environment (one per line, empty output if not REPAIR_REQUIRED "
            "or no known package mapping exists), for use by "
            "ensure_runtime_environment.sh. Suppresses all other output."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = audit_runtime_environment(env_name=args.env_name, src_dir=SRC_DIR)

    if args.print_repair_packages:
        for package in repair_packages(result):
            print(package)
        return result.exit_code

    if args.quiet:
        print("\n".join(result.to_lines()))
    else:
        print(result.to_text())

    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
