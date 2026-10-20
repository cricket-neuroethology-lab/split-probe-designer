#!/usr/bin/env python3
"""Plate Export command for a source checkout."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from split_probe_designer.export.plate_export.cli import main
if __name__ == '__main__':
    raise SystemExit(main())
