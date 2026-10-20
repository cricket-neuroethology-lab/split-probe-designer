"""Canonical Plate Export API; legacy module imports remain compatible."""
from split_probe_designer.export.idt_plate import (
    IdtPlateContractError as PlateExportContractError,
    ProbeOligo, ProbePair, TargetGroup, WellAssignment,
    DELIMITED_FORMATS, assign_unique_sequence_names, assign_wells, group_by_target,
    manifest_output_path, order_pairs_within_target, pair_oligos, parse_split_probe_fasta,
    plate_count, write_manifest_csv, write_idt_delimited as write_plate_delimited,
)

def __getattr__(name):
    if name in ('read_plate_workbook', 'write_plate_workbook'):
        from split_probe_designer.export import idt_plate
        return getattr(idt_plate, name.replace('_plate_', '_idt_'))
    raise AttributeError(name)
