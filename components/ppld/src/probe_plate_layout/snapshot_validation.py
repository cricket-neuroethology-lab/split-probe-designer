"""Validate stored assignments in place; never generate or repair a layout.

The cursor is an invariant checker derived from PPLD_PLACEMENT_V1. Historical
reads use embedded FASTA bytes and never open source paths or call build_plan.
"""
from .fasta import parse_records, reconstruct_pairs, sha256, target_runs
from dataclasses import replace
from .models import (ContractError, LEGACY_PLACEMENT_ALGORITHM,
                     INPUT_ORDER_PLACEMENT_ALGORITHM)
from .naming import output_name
from .placement import validate_gene_blocks


def _validate_legacy_snapshot(layout):
    policy = layout.policy
    if (policy.orientation not in {"Horizontal", "Vertical"} or
            policy.allocation not in {"Target-separated", "Continuous"} or
            policy.spanning not in {"Allow", "Disallow"}):
        raise ContractError("Invalid snapshot placement policy")
    if not layout.sources or not layout.assignments:
        raise ContractError("Snapshot requires sources and assignments")
    ids = [source.instance_id for source in layout.sources]
    if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        raise ContractError("Duplicate/invalid snapshot source identity")
    options = {item.source_id: item for item in layout.overrides}
    if len(options) != len(layout.overrides) or not set(options) <= set(ids):
        raise ContractError("Unknown/duplicate snapshot source override")
    block = 12 if policy.orientation == "Horizontal" else 8
    separated = policy.allocation == "Target-separated"
    cursor = index = 0
    names, wells = set(), set()
    for source in layout.sources:
        records = parse_records(source.raw_bytes, source.header_contract)
        pairs = reconstruct_pairs(records)
        runs = target_runs(pairs)
        if (sha256(source.raw_bytes) != source.sha256 or records != source.records or
                pairs != source.pairs or runs != source.runs or not pairs):
            raise ContractError("Snapshot source identity/order differs from embedded FASTA")
        option = options.get(source.instance_id)
        span = option.spanning if option and option.spanning is not None else policy.spanning
        naming = option.naming if option and option.naming is not None else layout.naming
        if span not in {"Allow", "Disallow"}:
            raise ContractError("Invalid snapshot spanning override")
        if separated:
            cursor += (-cursor) % block
        footprint = (sum(((len(run.pairs) + block - 1) // block) * block for run in runs)
                     if separated else len(pairs))
        if span == "Disallow":
            if footprint > 48:
                raise ContractError("Snapshot source exceeds a non-spanning plate")
            if cursor % 48 + footprint > 48:
                cursor += (-cursor) % 48
        for run in runs:
            if separated:
                cursor += (-cursor) % block
            for pair in run.pairs:
                for record in (pair.p1, pair.p2):
                    if index >= len(layout.assignments):
                        raise ContractError("Incomplete snapshot assignment coverage")
                    item = layout.assignments[index]
                    index += 1
                    if (item.source_id, item.record_ordinal, item.candidate, item.target,
                            item.side, item.original_name, item.sequence) != (
                            source.instance_id, record.ordinal, pair.candidate, pair.target,
                            record.side, record.original_name, record.sequence):
                        raise ContractError("Snapshot assignment identity/count/order mismatch")
                    # Check the stored coordinate against its monotonic pair-slot.
                    # Sparse block/plate boundaries are permitted only as specified.
                    plate, slot = divmod(cursor, 48)
                    group, within = divmod(slot, block)
                    side = record.side == "P2"
                    row = group * 2 + side if policy.orientation == "Horizontal" else within
                    column = within + 1 if policy.orientation == "Horizontal" else group * 2 + 1 + side
                    if (item.plate, item.well) != (f"Plate_{plate + 1:02d}", f"{'ABCDEFGH'[row]}{column}"):
                        raise ContractError("Snapshot paired-row/plate geometry or allocation mismatch")
                    if (item.plate, item.well) in wells:
                        raise ContractError("Duplicate snapshot occupied well")
                    wells.add((item.plate, item.well))
                    if item.output_name != output_name(record, naming, source.header_contract):
                        raise ContractError("Snapshot output name differs from stored naming settings")
                    if item.output_name in names:
                        raise ContractError("Duplicate snapshot output name across export scope")
                    names.add(item.output_name)
                cursor += 1
        if separated:
            cursor += (-cursor) % block
    if index != len(layout.assignments):
        raise ContractError("Extra snapshot assignments")


def validate_snapshot(layout):
    """Bind validation to the stored placement contract without regenerating wells.

    V1 snapshots keep their exact historic order/coordinates. New V2 snapshots
    require input ordinal order; a transient identity projection reuses the
    unchanged strict V1 coordinate/name checks, never build_plan or source paths.
    """
    if layout.algorithm_version == LEGACY_PLACEMENT_ALGORITHM:
        return _validate_legacy_snapshot(layout)
    if layout.algorithm_version != INPUT_ORDER_PLACEMENT_ALGORITHM:
        raise ContractError("Unsupported snapshot placement algorithm")
    for source in layout.sources:
        validate_gene_blocks(source)
    expected = [(source.instance_id, record.ordinal)
                for source in layout.sources for record in source.records]
    actual = [(item.source_id, item.record_ordinal) for item in layout.assignments]
    if actual != expected:
        raise ContractError("Snapshot assignments do not preserve FASTA input order")
    by_record = {(item.source_id, item.record_ordinal): item for item in layout.assignments}
    try:
        projected = tuple(by_record[(source.instance_id, record.ordinal)]
                          for source in layout.sources for run in source.runs
                          for pair in run.pairs for record in (pair.p1, pair.p2))
    except KeyError as exc:
        raise ContractError("Incomplete snapshot assignment coverage") from exc
    _validate_legacy_snapshot(replace(layout, assignments=projected,
                                      algorithm_version=LEGACY_PLACEMENT_ALGORITHM))
