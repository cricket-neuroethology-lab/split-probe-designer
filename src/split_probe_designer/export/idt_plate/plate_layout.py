"""Pack ordered TargetGroups into IDT 96-well plate positions.

[P326B-5/P326B-6] Fixed plate contract:

- 96-well plate: rows A-H (8), columns 1-12.
- One pair occupies one row's two adjacent columns in one "block":
  P1 -> odd column, P2 -> the following even column.
- One block = 8 pairs (one per row) x 2 columns = 16 wells.
- One plate = 6 blocks = 48 pairs, 12 columns.
- A target's pairs occupy consecutive blocks starting at the next
  globally-unused block; a target never reuses another target's own
  partially-filled block, and a target's own block run is never
  interrupted by a different target's pairs (even across a plate
  boundary -- a target that outgrows one plate simply continues into the
  next plate's own Col 1/2 relative to that plate, and the next different
  target starts at the following free block, never inside the first
  target's own run).
"""

from __future__ import annotations

import math

from split_probe_designer.export.idt_plate.model import TargetGroup, WellAssignment

PAIRS_PER_BLOCK = 8
BLOCKS_PER_PLATE = 6
PAIRS_PER_PLATE = PAIRS_PER_BLOCK * BLOCKS_PER_PLATE
_ROW_LETTERS = "ABCDEFGH"


def assign_wells(target_groups: list[TargetGroup]) -> list[WellAssignment]:
    """Assign every oligo in `target_groups` (in the given target order,
    each target's own pairs in their own already-decided plate order) to
    a deterministic (plate, well) position.
    """

    assignments: list[WellAssignment] = []
    next_free_block = 0

    for group in target_groups:
        start_block = next_free_block
        blocks_needed = math.ceil(len(group.pairs) / PAIRS_PER_BLOCK) if group.pairs else 0
        next_free_block = start_block + blocks_needed

        for local_index, pair in enumerate(group.pairs):
            global_block = start_block + (local_index // PAIRS_PER_BLOCK)
            row_index = local_index % PAIRS_PER_BLOCK
            plate_index = global_block // BLOCKS_PER_PLATE
            block_within_plate = global_block % BLOCKS_PER_PLATE

            plate_name = f"Plate_{plate_index + 1:02d}"
            row_letter = _ROW_LETTERS[row_index]
            p1_column = block_within_plate * 2 + 1
            p2_column = p1_column + 1
            pair_index = local_index + 1

            for oligo, column in ((pair.p1, p1_column), (pair.p2, p2_column)):
                assignments.append(
                    WellAssignment(
                        plate=plate_name,
                        well=f"{row_letter}{column}",
                        sequence_name="",  # filled in by idt_workbook.py once uniqueness is resolved
                        sequence=oligo.sequence,
                        sequence_length=len(oligo.sequence),
                        side=oligo.side,
                        pair_index=pair_index,
                        candidate_id=pair.candidate_id,
                        rank=pair.rank,
                        target_label=group.target_label,
                        source_fasta=group.source_fasta,
                        original_header=oligo.original_header,
                    )
                )

    return assignments


def plate_count(target_groups: list[TargetGroup]) -> int:
    total_blocks = 0
    for group in target_groups:
        total_blocks += math.ceil(len(group.pairs) / PAIRS_PER_BLOCK) if group.pairs else 0
    if total_blocks == 0:
        return 0
    return math.ceil(total_blocks / BLOCKS_PER_PLATE)
