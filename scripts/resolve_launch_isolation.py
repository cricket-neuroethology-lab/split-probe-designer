#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
import sys


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT_CONFIG = SCRIPT_DIR / "repo_root.txt"
if REPO_ROOT_CONFIG.is_file():
    raw_root = REPO_ROOT_CONFIG.read_text(encoding="utf-8").strip()
    marker = "@BUNDLE_RESOURCES@/"
    if raw_root.startswith(marker):
        REPO_ROOT = SCRIPT_DIR / raw_root[len(marker):]
    else:
        REPO_ROOT = Path(raw_root)
else:
    REPO_ROOT = SCRIPT_DIR.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from split_probe_designer.isolation import validate_isolation_root


def main() -> int:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--root")
    source.add_argument("--config", type=Path)
    parser.add_argument("--real-home")
    args = parser.parse_args()

    if args.config is not None:
        try:
            raw = args.config.read_text(encoding="utf-8")
        except OSError as exc:
            parser.error(f"cannot read isolation config: {exc}")
        if raw.endswith("\n"):
            raw = raw[:-1]
    else:
        raw = args.root

    try:
        root = validate_isolation_root(raw, real_home=args.real_home)
    except ValueError as exc:
        parser.error(str(exc))
    print(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
