"""Canonical Plate Export command, shared with the legacy command alias."""
from split_probe_designer.export.idt_plate.cli import main, build_parser
if __name__ == '__main__':
    raise SystemExit(main())
