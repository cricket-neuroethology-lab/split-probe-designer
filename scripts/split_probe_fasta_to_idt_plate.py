#!/usr/bin/env python3
"""Legacy compatibility alias for the canonical Plate Export command."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from split_probe_designer.export.idt_plate import cli as _cli
# Retain existing script-import function/constant access; all implementations
# are defined only in the installed package, shared with the headless workflow.
globals().update({k:v for k,v in vars(_cli).items() if not k.startswith('__')})
if __name__=='__main__':raise SystemExit(_cli.main())
