"""96-well plate ordering, CSV/TSV output -- one file per plate.

[P326D] Stdlib `csv` module only. No pandas / numpy / openpyxl /
xlsxwriter reference anywhere in this module or its import chain --
`import split_probe_designer.export.idt_plate` followed by
`write_idt_delimited(...)` must succeed in an environment with no XLSX
library installed at all.

Row order/grouping is not decided here -- see
plate_serialization.group_by_plate_sorted's own docstring ("writers are
serialization only"): this module only serializes the same, single
already-computed layout every other writer uses.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from split_probe_designer.export.idt_plate.model import WellAssignment
from split_probe_designer.export.idt_plate.plate_serialization import (
    WORKBOOK_COLUMNS,
    group_by_plate_sorted,
)

DELIMITED_FORMATS = ("csv", "tsv")
_DELIMITERS = {"csv": ",", "tsv": "\t"}


def write_idt_delimited(
    assignments: list[WellAssignment],
    output_stem: str | Path,
    *,
    fmt: str,
) -> list[Path]:
    """Write one <output_stem>_<Plate_NN>.<fmt> file per plate.

    Only occupied wells are written -- no blank-well rows. Returns the
    list of paths written, in plate order.
    """

    if fmt not in _DELIMITERS:
        raise ValueError(f"Unsupported delimited format: {fmt!r} (expected one of {DELIMITED_FORMATS})")
    delimiter = _DELIMITERS[fmt]
    output_stem = Path(output_stem)

    written: list[Path] = []
    contents = {}
    for plate_name, plate_assignments in group_by_plate_sorted(assignments).items():
        plate_path = output_stem.parent / f"{output_stem.name}_{plate_name}.{fmt}"
        # newline="" per the csv module's own documented recommendation,
        # so it -- not the platform's universal-newline translation --
        # controls line terminators.
        handle = io.StringIO(newline="")
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerow(WORKBOOK_COLUMNS)
        for assignment in plate_assignments:
            writer.writerow([assignment.well, assignment.sequence_name, assignment.sequence])
        contents[plate_path] = handle.getvalue().encode('utf-8')
        written.append(plate_path)

    from split_probe_designer.export.plate_transaction import publish_bytes
    publish_bytes(contents)
    return written
