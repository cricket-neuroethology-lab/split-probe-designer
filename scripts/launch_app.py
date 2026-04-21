#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


# [P0003] begin
REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from split_probe_designer.app import main
# [P0003] end


if __name__ == "__main__":
    raise SystemExit(main())
