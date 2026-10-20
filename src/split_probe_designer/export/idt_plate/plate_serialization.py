"""Format-independent serialization support shared by every Plate Export writer.

[P326D] Deliberately stdlib-only (csv, re, pathlib, dataclasses) -- no
pandas / numpy / openpyxl / xlsxwriter reference anywhere in this module
or its import chain, so it is always safe to import regardless of which
output format(s) are actually installed. idt_workbook.py (XLSX) and
idt_delimited.py (CSV/TSV) both import from here rather than duplicating
sequence-name generation, manifest writing, or plate/well ordering --
"writers are serialization only" (P326D-9): the row order and grouping
every writer emits must be identical no matter the format, so it lives in
exactly one place.

[P326B-8/P326C/P326D] Sequence Name length: an attempt was made to verify
IDT's own current official bulk-plate-order template specification
(idtdna.com), but the site could not be reached (redirect loop against
automated fetches) and no independently authoritative secondary source
documented an exact numeric limit at the time this was written.
APP_SEQUENCE_NAME_MAX_LENGTH below is therefore an application-defined
conservative maximum, NOT independently confirmed against an IDT-specified
number, and code/comments referencing it must not attribute it to IDT.
Re-verify against IDT's live portal/template before an actual order
submission. What IS confirmed: a "Well Position" / "Sequence Name" /
"Sequence" column set, one worksheet per plate, empty wells omitted.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import replace
from pathlib import Path

from split_probe_designer.export.idt_plate.model import WellAssignment

# [P326C] Renamed from MAX_SEQUENCE_NAME_LENGTH: this app's own
# conservative choice, never an IDT-verified figure (see module docstring).
APP_SEQUENCE_NAME_MAX_LENGTH = 50
_NAME_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9_-]")

MANIFEST_COLUMNS = [
    "source_fasta",
    "target_label",
    "pair_index",
    "rank",
    "candidate_id",
    "side",
    "plate",
    "well",
    "sequence_name",
    "sequence_length",
    "original_header",
]

WORKBOOK_COLUMNS = ["Well Position", "Sequence Name", "Sequence"]

_ROW_ORDER = "ABCDEFGH"


def _sanitize_name_component(text: str) -> str:
    sanitized = _NAME_UNSAFE_CHARS.sub("_", text.strip())
    sanitized = sanitized.strip("_")
    while "__" in sanitized:
        sanitized = sanitized.replace("__", "_")
    return sanitized or "x"


def _base_sequence_name(assignment: WellAssignment) -> str:
    label = _sanitize_name_component(assignment.target_label)
    rank_or_index = assignment.rank if assignment.rank else str(assignment.pair_index)
    rank_or_index = _sanitize_name_component(rank_or_index)
    # The "_<rank-or-index>_P{1,2}" suffix is the part that actually
    # distinguishes this oligo from its own pair partner -- truncate only
    # target_label (a long, free-text gene name) to make room, never let
    # a naive whole-string [:APP_SEQUENCE_NAME_MAX_LENGTH] silently clip
    # the suffix itself, which would make P1 and P2 for the very same
    # pair collide on name alone (uniqueness would still hold via the
    # collision-disambiguation pass below, but only by accident, not
    # because the name itself remains meaningful).
    suffix = f"_{rank_or_index}_{assignment.side}"
    label_budget = max(1, APP_SEQUENCE_NAME_MAX_LENGTH - len(suffix))
    return f"{label[:label_budget]}{suffix}"


def _truncate_with_suffix(base: str, suffix: str) -> str:
    suffix_part = f"_{suffix}"
    keep = max(1, APP_SEQUENCE_NAME_MAX_LENGTH - len(suffix_part))
    return f"{base[:keep]}{suffix_part}"


def assign_unique_sequence_names(assignments: list[WellAssignment]) -> list[WellAssignment]:
    """Fill in WellAssignment.sequence_name, guaranteeing uniqueness
    across the entire given set (i.e. workbook-wide, or across every CSV/
    TSV plate file -- this runs once, before any format-specific writer).
    Never silently overwrites/coalesces a collision -- each colliding
    name is deterministically disambiguated (first by the source FASTA's
    own stem, then by a numeric suffix) based on the order `assignments`
    is given in.
    """

    used: set[str] = set()
    result: list[WellAssignment] = []
    for assignment in assignments:
        base = _base_sequence_name(assignment)
        name = base
        if name in used:
            source_stem = _sanitize_name_component(Path(assignment.source_fasta).stem)
            name = _truncate_with_suffix(base, source_stem)
        counter = 2
        while name in used:
            name = _truncate_with_suffix(base, str(counter))
            counter += 1
        used.add(name)
        result.append(replace(assignment, sequence_name=name))
    return result


def _plate_sort_key(plate_name: str) -> tuple[int, str]:
    match = re.search(r"(\d+)$", plate_name)
    return (int(match.group(1)) if match else 0, plate_name)


def _well_sort_key(well: str) -> tuple[int, int]:
    row = _ROW_ORDER.index(well[0]) if well[:1] in _ROW_ORDER else 99
    column = int(well[1:]) if well[1:].isdigit() else 0
    return (column, row)


def group_by_plate_sorted(assignments: list[WellAssignment]) -> dict[str, list[WellAssignment]]:
    """The single shared (plate order, in-plate row order) every writer
    must use. [P326D-9] Plate placement must be logically identical
    across xlsx/csv/tsv: no writer recomputes layout -- assign_wells(...)
    (plate_layout.py) is the sole source of truth for *which* well each
    oligo occupies, and this function is the sole source of truth for
    *what order* writers iterate plates/wells in.
    """

    by_plate: dict[str, list[WellAssignment]] = {}
    for assignment in assignments:
        by_plate.setdefault(assignment.plate, []).append(assignment)
    return {
        plate_name: sorted(by_plate[plate_name], key=lambda item: _well_sort_key(item.well))
        for plate_name in sorted(by_plate, key=_plate_sort_key)
    }


def write_manifest_csv(assignments: list[WellAssignment], output_path: str | Path) -> None:
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=MANIFEST_COLUMNS)
    writer.writeheader()
    for assignment in assignments:
        writer.writerow(
            {
                "source_fasta": assignment.source_fasta,
                "target_label": assignment.target_label,
                "pair_index": assignment.pair_index,
                "rank": assignment.rank or "",
                "candidate_id": assignment.candidate_id,
                "side": assignment.side,
                "plate": assignment.plate,
                "well": assignment.well,
                "sequence_name": assignment.sequence_name,
                "sequence_length": assignment.sequence_length,
                "original_header": assignment.original_header,
            }
        )

    from split_probe_designer.export.plate_transaction import publish_bytes
    publish_bytes({Path(output_path): handle.getvalue().encode('utf-8')})


def manifest_output_path(output_stem: str | Path) -> Path:
    """[P326D] `output_stem` is a plain filename stem (no extension --
    see the CLI's own --output contract): returns
    <same directory>/<stem>_manifest.csv, the one manifest path shared by
    every output format.
    """

    output_stem = Path(output_stem)
    return output_stem.parent / f"{output_stem.name}_manifest.csv"
