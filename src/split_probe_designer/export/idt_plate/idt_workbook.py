"""IDT 96-well plate ordering workbook (XLSX) reader/writer.

[P326D] XLSX-only. This module is the sole place openpyxl is imported
in this package -- it must never be imported by code that only needs
CSV/TSV or manifest output (see idt_delimited.py / plate_serialization.py,
both stdlib-only). __init__.py does not import this module at package-
import time; it is loaded lazily (PEP 562 `__getattr__`), and the CLI
only imports it inside the `--format xlsx` branch, so
`import split_probe_designer.export.idt_plate` and `--format csv`/`tsv`
runs succeed in an environment without openpyxl installed.

Row order and grouping are not decided here -- see
plate_serialization.group_by_plate_sorted's own docstring ("writers are
serialization only").
"""

from __future__ import annotations

from pathlib import Path

try:
    from openpyxl import Workbook, load_workbook
except ImportError as exc:  # pragma: no cover - exercised only without openpyxl installed
    # [P326C/P326D] openpyxl is an OPTIONAL feature dependency (XLSX
    # export only -- see runtime_environment.py:probe_openpyxl's own
    # P326D comment for the READY-classification rationale). The runtime
    # audit reports its presence/absence, but by design does not block on
    # it; this is the backstop for whoever imports this XLSX-specific
    # module directly (or via `--format xlsx`) without openpyxl
    # installed -- fail with an explicit, actionable message instead of a
    # bare ModuleNotFoundError traceback from deep inside openpyxl's own
    # import machinery.
    raise ImportError(
        "openpyxl is required for XLSX IDT plate workbook read/write "
        "(split_probe_designer.export.idt_plate.idt_workbook) but is not "
        "installed in this Python environment. CSV/TSV output "
        "(--format csv / --format tsv) does not need openpyxl. To enable "
        "XLSX, install it via 'pip install -r requirements.txt' or "
        "'conda install -c conda-forge openpyxl'."
    ) from exc

from split_probe_designer.export.idt_plate.model import WellAssignment
from split_probe_designer.export.idt_plate.plate_serialization import (
    WORKBOOK_COLUMNS,
    group_by_plate_sorted,
)


def write_idt_workbook(assignments: list[WellAssignment], output_path: str | Path) -> None:
    """Write one worksheet per plate: Well Position / Sequence Name / Sequence.

    Only occupied wells are written -- no blank-well rows.
    """

    workbook = Workbook()
    default_sheet = workbook.active
    workbook.remove(default_sheet)

    for plate_name, plate_assignments in group_by_plate_sorted(assignments).items():
        worksheet = workbook.create_sheet(title=plate_name)
        worksheet.append(WORKBOOK_COLUMNS)
        for assignment in plate_assignments:
            worksheet.append([assignment.well, assignment.sequence_name, assignment.sequence])

    workbook.save(str(output_path))


def read_idt_workbook(path: str | Path) -> dict[str, list[tuple[str, str, str]]]:
    """Read a previously-written workbook back into {plate_name: [(well, name, sequence), ...]}.

    Used for verification and tests -- not part of the write path.
    """

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    try:
        result: dict[str, list[tuple[str, str, str]]] = {}
        for sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
            rows = list(worksheet.iter_rows(values_only=True))
            data_rows = rows[1:] if rows else []
            result[sheet_name] = [tuple(str(cell) for cell in row) for row in data_rows]
        return result
    finally:
        workbook.close()
