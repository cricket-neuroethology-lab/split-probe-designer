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

import os
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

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


_CANONICAL_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
_CANONICAL_CORE_TIMESTAMP = "1980-01-01T00:00:00Z"
_CORE_TIMESTAMP_TAGS = {
    "{http://purl.org/dc/terms/}created",
    "{http://purl.org/dc/terms/}modified",
}


def _canonicalize_core_properties(data: bytes) -> bytes:
    root = ElementTree.fromstring(data)
    for element in root.iter():
        if element.tag in _CORE_TIMESTAMP_TAGS:
            element.text = _CANONICAL_CORE_TIMESTAMP
    ElementTree.register_namespace("cp", "http://schemas.openxmlformats.org/package/2006/metadata/core-properties")
    ElementTree.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
    ElementTree.register_namespace("dcterms", "http://purl.org/dc/terms/")
    ElementTree.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=False)


def _write_canonical_xlsx(source: Path, destination: Path) -> None:
    """Rewrite volatile OOXML package metadata without changing workbook content."""

    with zipfile.ZipFile(source, "r") as source_archive, zipfile.ZipFile(
        destination, "w", allowZip64=True
    ) as destination_archive:
        destination_archive.comment = source_archive.comment
        for source_info in source_archive.infolist():
            data = source_archive.read(source_info.filename)
            if source_info.filename == "docProps/core.xml":
                data = _canonicalize_core_properties(data)

            canonical_info = zipfile.ZipInfo(source_info.filename, _CANONICAL_ZIP_TIMESTAMP)
            canonical_info.compress_type = source_info.compress_type
            canonical_info.create_system = source_info.create_system
            canonical_info.create_version = source_info.create_version
            canonical_info.extract_version = source_info.extract_version
            canonical_info.external_attr = source_info.external_attr
            canonical_info.internal_attr = source_info.internal_attr
            canonical_info.flag_bits = source_info.flag_bits
            destination_archive.writestr(canonical_info, data)


def _save_deterministic_workbook(workbook: Workbook, output_path: Path) -> None:
    output_path = Path(output_path)
    raw_path: Path | None = None
    canonical_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output_path.parent, prefix=f".{output_path.name}.", suffix=".raw", delete=False
        ) as handle:
            raw_path = Path(handle.name)
        with tempfile.NamedTemporaryFile(
            dir=output_path.parent, prefix=f".{output_path.name}.", suffix=".canonical", delete=False
        ) as handle:
            canonical_path = Path(handle.name)

        workbook.save(str(raw_path))
        _write_canonical_xlsx(raw_path, canonical_path)
        os.replace(canonical_path, output_path)
        canonical_path = None
    finally:
        for temporary_path in (raw_path, canonical_path):
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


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

    _save_deterministic_workbook(workbook, Path(output_path))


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
