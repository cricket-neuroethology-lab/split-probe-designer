"""One monotonic pair-slot cursor; no rank/anchor/target sorting or backfill."""
from .models import ContractError, PlacementPolicy, NamingPolicy, WellAssignment, LayoutPlan
from .naming import output_name


def validate_gene_blocks(source):
    """A pair may interleave within one contiguous target block, not across it."""
    pair_blocks = {}
    block = -1
    previous_target = None
    for record in source.records:
        if record.target != previous_target:
            block += 1
            previous_target = record.target
        first_block = pair_blocks.setdefault(record.candidate, block)
        if first_block != block:
            raise ContractError("Pair crosses gene blocks: " + record.candidate +
                                "; keep complete pairs within one contiguous gene block")


def build_plan(sources, policy=PlacementPolicy(), naming=NamingPolicy(), overrides=()):
    sources, overrides = tuple(sources), tuple(overrides)
    if policy.orientation not in {'Horizontal', 'Vertical'} or policy.allocation not in {'Target-separated', 'Continuous'} or policy.spanning not in {'Allow', 'Disallow'}:
        raise ContractError("Invalid placement policy")
    ids = [s.instance_id for s in sources]
    if len(ids) != len(set(ids)) or len({s.physical_key for s in sources}) != len(sources):
        raise ContractError("Duplicate source instance or physical file")
    options = {o.source_id: o for o in overrides}
    if len(options) != len(overrides) or not set(options) <= set(ids):
        raise ContractError("Unknown/duplicate source override")
    block = 12 if policy.orientation == 'Horizontal' else 8
    cursor = 0
    assignments = []
    names = set()
    for source in sources:
        validate_gene_blocks(source)
        option = options.get(source.instance_id)
        span = option.spanning if option and option.spanning is not None else policy.spanning
        effective_name = option.naming if option and option.naming is not None else naming
        if span not in {'Allow', 'Disallow'}:
            raise ContractError("Invalid source spanning override")
        if not source.pairs:
            raise ContractError("Source has no complete pairs")
        separated = policy.allocation == 'Target-separated'
        if separated:
            cursor = ((cursor + block - 1) // block) * block
        footprint = sum(((len(run.pairs) + block - 1) // block) * block for run in source.runs) if separated else len(source.pairs)
        if span == 'Disallow':
            if footprint > 48:
                raise ContractError(f"{source.path}: entire FASTA footprint {footprint} pair slots exceeds a fresh plate (48)")
            if cursor % 48 + footprint > 48:
                cursor = ((cursor + 47) // 48) * 48
        for run in source.runs:
            if separated:
                cursor = ((cursor + block - 1) // block) * block
            for pair in run.pairs:
                plate_index, slot = divmod(cursor, 48)
                block_index, within = divmod(slot, block)
                if policy.orientation == 'Horizontal':
                    wells = (f'{"ABCDEFGH"[block_index * 2]}{within + 1}', f'{"ABCDEFGH"[block_index * 2 + 1]}{within + 1}')
                else:
                    wells = (f'{"ABCDEFGH"[within]}{block_index * 2 + 1}', f'{"ABCDEFGH"[within]}{block_index * 2 + 2}')
                for record, well in zip((pair.p1, pair.p2), wells):
                    name = output_name(record, effective_name, source.header_contract)
                    if name in names:
                        raise ContractError('Colliding output name: ' + name + '; choose an explicit per-FASTA prefix/normalized name')
                    names.add(name)
                    assignments.append(WellAssignment(source.instance_id, record.ordinal, pair.candidate, pair.target, record.side,
                                                       f'Plate_{plate_index + 1:02d}', well, record.original_name, name, record.sequence))
                cursor += 1
        if separated:
            cursor = ((cursor + block - 1) // block) * block
    # Pair identities reserve the existing role-specific coordinates. Emit the
    # assignment sequence using immutable FASTA ordinals, never role order.
    by_record = {(item.source_id, item.record_ordinal): item for item in assignments}
    ordered = tuple(by_record[(source.instance_id, record.ordinal)]
                    for source in sources for record in source.records)
    plan = LayoutPlan(sources, policy, naming, overrides, ordered)
    validate_geometry(plan)
    return plan


def validate_geometry(plan):
    expected = {(s.instance_id, r.ordinal): r for s in plan.sources for r in s.records}
    actual = {}
    wells = set()
    pairs = {}
    for a in plan.assignments:
        key = (a.source_id, a.record_ordinal)
        if key in actual or key not in expected or (a.plate, a.well) in wells:
            raise ContractError('Missing/duplicate record or well mapping')
        record = expected[key]
        if (a.sequence, a.original_name, a.candidate, a.side, a.target) != (record.sequence, record.original_name, record.candidate, record.side, record.target):
            raise ContractError('Scientific input/mapping mismatch')
        if a.well[0] not in 'ABCDEFGH' or not a.well[1:].isdigit() or not 1 <= int(a.well[1:]) <= 12:
            raise ContractError('Invalid well')
        actual[key] = a
        wells.add((a.plate, a.well))
        pairs.setdefault((a.source_id, a.candidate), []).append(a)
    if set(actual) != set(expected):
        raise ContractError('Incomplete assignment coverage')
    for arms in pairs.values():
        if len(arms) != 2 or {x.side for x in arms} != {'P1', 'P2'}:
            raise ContractError('Invalid pair mapping')
        p1, p2 = sorted(arms, key=lambda a: a.side)
        if p1.plate != p2.plate:
            raise ContractError('Pair split across plates')
        if plan.policy.orientation == 'Horizontal':
            valid = p1.well[1:] == p2.well[1:] and 'ABCDEFGH'.index(p1.well[0]) % 2 == 0 and ord(p2.well[0]) == ord(p1.well[0]) + 1
        else:
            valid = p1.well[0] == p2.well[0] and int(p1.well[1:]) % 2 == 1 and int(p2.well[1:]) == int(p1.well[1:]) + 1
        if not valid:
            raise ContractError('Pair geometry mismatch')
