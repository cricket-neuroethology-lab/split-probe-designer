"""Parse the split-probe-designer FASTA export contract into ProbePairs.

[P326A/P326B] The canonical contract (results_tab.py's own
_build_export_header / _build_fasta_export_text, audited in P326A):

    >{target_label}|rank=...|candidate=<candidate_id>|tile=...|P1
    >{target_label}|rank=...|candidate=<candidate_id>|tile=...|P2

Every field except the first (target_label) and the last (side, always
literally "P1" or "P2") is OPTIONAL and may be entirely absent from the
header -- the exporter's own header fields are individually user-toggled
checkboxes. This module never assumes a fixed field count and never infers
a probe pair from record order; pairing is by candidate_id only.
"""

from __future__ import annotations

import re
from typing import Iterable

from split_probe_designer.export.idt_plate.model import (
    IdtPlateContractError,
    ProbeOligo,
    ProbePair,
    TargetGroup,
)

_VALID_SIDES = frozenset({"P1", "P2"})
_VALID_BASES = frozenset("ACGT")
_CANDIDATE_FIELD_PREFIX = "candidate="
_RANK_FIELD_PREFIX = "rank="
_ANCHOR_INDEX_PATTERN = re.compile(r"__A(\d{6})__")


def parse_split_probe_fasta(text: str, *, source_fasta: str, header_contract: str | None = None) -> list[ProbeOligo]:
    """Parse raw FASTA text into ProbeOligo records, in file order.

    Raises IdtPlateContractError for any record that does not satisfy the
    minimum contract (candidate_id present, side is exactly P1/P2,
    non-empty valid-DNA sequence) or for an exact duplicate header within
    this file.
    """

    oligos: list[ProbeOligo] = []
    seen_headers: set[str] = set()

    current_header: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        if current_header is None:
            return
        if current_header in seen_headers:
            raise IdtPlateContractError(
                f"{source_fasta}: duplicate FASTA record header (header/ID ambiguity): "
                f"{current_header!r}"
            )
        seen_headers.add(current_header)
        oligos.append(_parse_record(current_header, "".join(current_lines), source_fasta=source_fasta, header_contract=header_contract))

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">"):
            flush()
            current_header = line
            current_lines = []
        else:
            if current_header is None:
                raise IdtPlateContractError(
                    f"{source_fasta}: sequence data found before any FASTA header (malformed FASTA)"
                )
            current_lines.append(line)
    flush()

    if not oligos:
        raise IdtPlateContractError(f"{source_fasta}: no FASTA records found (malformed or empty FASTA)")

    return oligos


def _parse_record(header_line: str, raw_sequence: str, *, source_fasta: str, header_contract: str | None = None) -> ProbeOligo:
    header = header_line[1:].strip()
    if not header:
        raise IdtPlateContractError(f"{source_fasta}: empty FASTA header (malformed FASTA)")

    fields = header.split("|")
    if len(fields) < 2:
        raise IdtPlateContractError(
            f"{source_fasta}: malformed header (need at least target_label and side): {header_line!r}"
        )

    target_label = fields[0].strip()
    if not target_label:
        raise IdtPlateContractError(f"{source_fasta}: empty target_label in header: {header_line!r}")

    side = fields[-1].strip()
    if side not in _VALID_SIDES:
        raise IdtPlateContractError(
            f"{source_fasta}: unknown side token (must be exactly P1 or P2): {header_line!r}"
        )

    candidate_id: str | None = None
    rank: str | None = None
    for field in fields[1:-1]:
        field = field.strip()
        if field.startswith(_CANDIDATE_FIELD_PREFIX):
            candidate_id = field[len(_CANDIDATE_FIELD_PREFIX) :].strip()
        elif field.startswith(_RANK_FIELD_PREFIX):
            rank = field[len(_RANK_FIELD_PREFIX) :].strip()

    if not candidate_id:
        raise IdtPlateContractError(
            f"{source_fasta}: missing candidate_id (no 'candidate=' field) in header: {header_line!r}"
        )

    if header_contract is not None:
        from split_probe_designer.jobs.annotation_integrity import HEADER_CONTRACT, escape, unescape
        if header_contract != HEADER_CONTRACT:
            raise IdtPlateContractError("Unknown native header identity contract")
        def decode(token: str) -> str:
            value = unescape(token)
            if escape(value) != token:
                raise IdtPlateContractError("Noncanonical escaped native identity")
            if any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise IdtPlateContractError("Control characters in native identity are unsupported")
            return value
        target_label = decode(target_label)
        candidate_id = decode(candidate_id)

    sequence = _validate_sequence(raw_sequence, source_fasta=source_fasta, header=header_line)

    return ProbeOligo(
        candidate_id=candidate_id,
        side=side,
        sequence=sequence,
        rank=rank or None,
        target_label=target_label,
        source_fasta=source_fasta,
        original_header=header_line,
    )


def _validate_sequence(raw_sequence: str, *, source_fasta: str, header: str) -> str:
    stripped = "".join(raw_sequence.split())
    if not stripped:
        raise IdtPlateContractError(f"{source_fasta}: empty sequence for record: {header!r}")
    normalized = stripped.upper()
    invalid = sorted(set(normalized) - _VALID_BASES)
    if invalid:
        raise IdtPlateContractError(
            f"{source_fasta}: invalid DNA character(s) {invalid} in record {header!r} "
            "(only A/C/G/T accepted; U, N, ambiguity codes, and modification syntax are rejected)"
        )
    return normalized


def pair_oligos(oligos: Iterable[ProbeOligo], *, source_fasta: str) -> list[ProbePair]:
    """Reconstruct ProbePairs from ProbeOligos by candidate_id only.

    Never infers pairing from record order/adjacency. Raises
    IdtPlateContractError for any candidate_id that does not resolve to
    exactly one P1 and exactly one P2.
    """

    by_candidate: dict[str, dict[str, ProbeOligo]] = {}
    order: list[str] = []
    for oligo in oligos:
        sides = by_candidate.setdefault(oligo.candidate_id, {})
        if oligo.candidate_id not in order:
            order.append(oligo.candidate_id)
        if oligo.side in sides:
            raise IdtPlateContractError(
                f"{source_fasta}: duplicate {oligo.side} for candidate_id={oligo.candidate_id!r}"
            )
        sides[oligo.side] = oligo

    pairs: list[ProbePair] = []
    for candidate_id in order:
        sides = by_candidate[candidate_id]
        missing = _VALID_SIDES - sides.keys()
        if missing:
            raise IdtPlateContractError(
                f"{source_fasta}: candidate_id={candidate_id!r} is missing side(s) {sorted(missing)} "
                "(exactly one P1 and one P2 are required)"
            )
        p1 = sides["P1"]
        p2 = sides["P2"]
        if p1.target_label != p2.target_label:
            raise IdtPlateContractError(
                f"{source_fasta}: candidate_id={candidate_id!r} has mismatched target_label "
                f"between P1 ({p1.target_label!r}) and P2 ({p2.target_label!r})"
            )
        pairs.append(
            ProbePair(
                candidate_id=candidate_id,
                target_label=p1.target_label,
                source_fasta=source_fasta,
                rank=p1.rank if p1.rank == p2.rank else None,
                p1=p1,
                p2=p2,
            )
        )
    return pairs


def group_by_target(pairs: Iterable[ProbePair], *, source_fasta: str) -> list[TargetGroup]:
    """Group pairs into one TargetGroup per (source_fasta, target_label).

    Preserves the first-appearance order of target_label among `pairs`
    (which callers should supply in original FASTA record order).
    Different source FASTA files are never merged, even if they share a
    target_label -- the internal key is always (source_fasta, target_label).
    """

    pairs = list(pairs)
    target_labels_in_order = list(dict.fromkeys(pair.target_label for pair in pairs))
    buckets: dict[str, list[ProbePair]] = {label: [] for label in target_labels_in_order}
    for pair in pairs:
        buckets[pair.target_label].append(pair)

    return [
        TargetGroup(
            source_fasta=source_fasta,
            target_label=label,
            pairs=tuple(order_pairs_within_target(buckets[label], source_fasta=source_fasta, target_label=label)),
        )
        for label in target_labels_in_order
    ]


def order_pairs_within_target(
    pairs: Iterable[ProbePair],
    *,
    source_fasta: str,
    target_label: str,
) -> list[ProbePair]:
    """Deterministically order one target's pairs for plate packing.

    Ordering strategy, in priority order (never mixed within one target):

    1. rank=<integer>, ascending -- only if every pair has a rank and all
       ranks are distinct integers.
    2. The __A<anchor_index>__ token embedded in candidate_id (see
       design_run_stub.py's own anchor_id = f"{target_id}__A{index:06d}"),
       ascending -- only if every pair's candidate_id yields one and all
       are distinct.
    3. Lexical sort of candidate_id -- always available and always
       deterministic (Python string comparison is a total order), used
       only when neither 1 nor 2 applies cleanly. This never silently
       picks an arbitrary/input-order-dependent ordering: it is the same
       result for the same input set regardless of FASTA record order.
    """

    pairs = list(pairs)
    if not pairs:
        return []

    ranked = _try_order_by_rank(pairs)
    if ranked is not None:
        return ranked

    anchored = _try_order_by_anchor_index(pairs)
    if anchored is not None:
        return anchored

    return sorted(pairs, key=lambda pair: pair.candidate_id)


def _try_order_by_rank(pairs: list[ProbePair]) -> list[ProbePair] | None:
    parsed: list[tuple[int, ProbePair]] = []
    for pair in pairs:
        if pair.rank is None:
            return None
        try:
            parsed.append((int(pair.rank), pair))
        except ValueError:
            return None
    values = [value for value, _ in parsed]
    if len(set(values)) != len(values):
        return None
    return [pair for _, pair in sorted(parsed, key=lambda item: item[0])]


def _try_order_by_anchor_index(pairs: list[ProbePair]) -> list[ProbePair] | None:
    parsed: list[tuple[int, ProbePair]] = []
    for pair in pairs:
        match = _ANCHOR_INDEX_PATTERN.search(pair.candidate_id)
        if match is None:
            return None
        parsed.append((int(match.group(1)), pair))
    values = [value for value, _ in parsed]
    if len(set(values)) != len(values):
        return None
    return [pair for _, pair in sorted(parsed, key=lambda item: item[0])]
