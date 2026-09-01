from __future__ import annotations

from split_probe_designer.export.idt_plate.idt_delimited import (
    DELIMITED_FORMATS,
    write_idt_delimited,
)
from split_probe_designer.export.idt_plate.model import (
    IdtPlateContractError,
    ProbeOligo,
    ProbePair,
    TargetGroup,
    WellAssignment,
)
from split_probe_designer.export.idt_plate.plate_layout import assign_wells, plate_count
from split_probe_designer.export.idt_plate.plate_serialization import (
    assign_unique_sequence_names,
    manifest_output_path,
    write_manifest_csv,
)
from split_probe_designer.export.idt_plate.split_probe_fasta import (
    group_by_target,
    order_pairs_within_target,
    pair_oligos,
    parse_split_probe_fasta,
)

__all__ = [
    "DELIMITED_FORMATS",
    "IdtPlateContractError",
    "ProbeOligo",
    "ProbePair",
    "TargetGroup",
    "WellAssignment",
    "assign_unique_sequence_names",
    "assign_wells",
    "group_by_target",
    "manifest_output_path",
    "order_pairs_within_target",
    "pair_oligos",
    "parse_split_probe_fasta",
    "plate_count",
    "read_idt_workbook",
    "write_idt_delimited",
    "write_idt_workbook",
    "write_manifest_csv",
]

# [P326D] read_idt_workbook / write_idt_workbook are XLSX-specific and
# import openpyxl -- deferred via PEP 562 module __getattr__ so that
# `import split_probe_designer.export.idt_plate` (and every CSV/TSV-only
# caller) succeeds without openpyxl installed. Only actually accessing
# one of these two names triggers idt_workbook's own import (and its own
# explicit ImportError if openpyxl is missing).
_LAZY_XLSX_NAMES = ("read_idt_workbook", "write_idt_workbook")


def __getattr__(name: str):
    if name in _LAZY_XLSX_NAMES:
        from split_probe_designer.export.idt_plate import idt_workbook

        value = getattr(idt_workbook, name)
        globals()[name] = value  # cache on this module so future lookups skip __getattr__
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
