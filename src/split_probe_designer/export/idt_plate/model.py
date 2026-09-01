"""Data model for the split-probe-designer FASTA -> IDT 96-well plate converter.

[P326B] Pure data types only -- no I/O, no parsing logic. See
split_probe_fasta.py (FASTA -> ProbePair) and plate_layout.py (ProbePair ->
WellAssignment) for the actual conversion logic.
"""

from __future__ import annotations

from dataclasses import dataclass


class IdtPlateContractError(ValueError):
    """Raised for any FASTA-contract or plate-packing violation.

    [P326A] The split-probe-designer FASTA export contract does not
    guarantee enough metadata to safely recover a probe pair from record
    order alone -- every failure mode this raises is a case where the
    converter refuses to guess rather than silently produce a wrong or
    ambiguous plate assignment.
    """


@dataclass(frozen=True, slots=True)
class ProbeOligo:
    """One P1 or P2 FASTA record, exactly as parsed -- no pairing yet."""

    candidate_id: str
    side: str  # "P1" or "P2"
    sequence: str
    rank: str | None
    target_label: str
    source_fasta: str
    original_header: str


@dataclass(frozen=True, slots=True)
class ProbePair:
    """One reconstructed probe pair: exactly one P1 and one P2 sharing a candidate_id."""

    candidate_id: str
    target_label: str
    source_fasta: str
    rank: str | None
    p1: ProbeOligo
    p2: ProbeOligo


@dataclass(frozen=True, slots=True)
class TargetGroup:
    """All probe pairs for one (source_fasta, target_label) unit, in plate order."""

    source_fasta: str
    target_label: str
    pairs: tuple[ProbePair, ...]


@dataclass(frozen=True, slots=True)
class WellAssignment:
    """One oligo (one FASTA record) placed at one plate well."""

    plate: str  # "Plate_01", "Plate_02", ...
    well: str  # "A1".."H12"
    sequence_name: str
    sequence: str
    sequence_length: int
    side: str  # "P1" or "P2"
    pair_index: int  # 1-based position of this pair within its target_label
    candidate_id: str
    rank: str | None
    target_label: str
    source_fasta: str
    original_header: str
