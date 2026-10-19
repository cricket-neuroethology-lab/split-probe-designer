"""Metrics on a validated non-pseudoknotted base-pair table."""
from __future__ import annotations

def structure_metrics(dot_bracket: str) -> dict[str, float | int]:
    structure = str(dot_bracket or '').strip()
    stack = []
    pairs = {}
    for i, char in enumerate(structure):
        if char == '(':
            stack.append(i)
        elif char == ')':
            if not stack:
                raise ValueError('Unbalanced dot-bracket structure')
            pairs[stack.pop()] = i
        elif char != '.':
            raise ValueError('Invalid dot-bracket alphabet')
    if stack:
        raise ValueError('Unbalanced dot-bracket structure')
    maximum = 0
    for i, j in pairs.items():
        if pairs.get(i-1) == j+1:
            continue
        count = 1
        while pairs.get(i+count) == j-count:
            count += 1
        maximum = max(maximum, count)
    paired = 2 * len(pairs)
    return dict(paired_count=paired, unpaired_count=len(structure)-paired,
                paired_fraction=round(paired/len(structure), 6) if structure else 0.0,
                max_stem_bp=maximum,
                max_loop_nt=max((len(s) for s in structure.replace('(', ' ').replace(')', ' ').split()), default=0))
