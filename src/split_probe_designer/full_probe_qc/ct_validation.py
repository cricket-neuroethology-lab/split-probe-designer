from __future__ import annotations

from dataclasses import dataclass
import math
import re


class CtValidationError(ValueError):
    """RNAstructure CT bytes do not satisfy the supported single-structure contract."""


_FINITE_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_HEADER_RE = re.compile(
    rf"^(?P<length>[1-9]\d*)\s+"
    rf"(?:(?:ENERGY\s*=\s*(?P<energy>{_FINITE_NUMBER}))\s+)?"
    rf"(?P<title>\S(?:.*\S)?)$",
    re.IGNORECASE,
)
_BASES = frozenset("ACGTUN")


@dataclass(frozen=True)
class CtStructure:
    length: int
    title: str
    sequence: str
    pair_indices: tuple[int, ...]
    dot_bracket: str
    header_energy: float | None


def _normalized_sequence(sequence: str, *, label: str) -> str:
    if not isinstance(sequence, str):
        raise CtValidationError(f"{label} sequence is missing")
    normalized = "".join(sequence.split()).upper()
    if not normalized or any(base not in _BASES for base in normalized):
        raise CtValidationError(f"{label} sequence has an unsupported nucleotide")
    return normalized.replace("U", "T")


def parse_ct_text(
    text: str,
    expected_sequence: str,
    *,
    expected_title: str | None = None,
) -> CtStructure:
    """Parse the product's supported RNAstructure 6.6 single-structure CT dialect."""
    if not isinstance(text, str) or not text:
        raise CtValidationError("RNAstructure CT output is empty")
    lines = text.splitlines()
    if not lines or any(not line.strip() for line in lines):
        raise CtValidationError("RNAstructure CT output contains an empty record")

    header = _HEADER_RE.fullmatch(lines[0].strip())
    if header is None:
        raise CtValidationError("RNAstructure CT header is malformed or ambiguous")
    length = int(header.group("length"))
    title = header.group("title").strip()
    if expected_title is not None and title != expected_title:
        raise CtValidationError("RNAstructure CT structure title differs from probe identity")
    if len(lines) != length + 1:
        raise CtValidationError(
            "RNAstructure CT must contain exactly one complete structure block"
        )

    expected = _normalized_sequence(expected_sequence, label="expected")
    if length != len(expected):
        raise CtValidationError("RNAstructure CT length differs from input sequence")

    header_energy = None
    if header.group("energy") is not None:
        header_energy = float(header.group("energy"))
        if not math.isfinite(header_energy):
            raise CtValidationError("RNAstructure CT title energy is nonfinite")

    observed_bases: list[str] = []
    pair_indices: list[int] = []
    for expected_index, line in enumerate(lines[1:], 1):
        fields = line.split()
        if len(fields) != 6:
            raise CtValidationError("RNAstructure CT row must contain exactly six fields")
        try:
            index, previous, following, pair, natural = (
                int(fields[0]),
                int(fields[2]),
                int(fields[3]),
                int(fields[4]),
                int(fields[5]),
            )
        except ValueError as exc:
            raise CtValidationError("RNAstructure CT row contains a malformed integer") from exc
        base = fields[1].upper()
        if len(base) != 1 or base not in _BASES:
            raise CtValidationError("RNAstructure CT row contains an unsupported nucleotide")
        if index != expected_index:
            raise CtValidationError("RNAstructure CT nucleotide indices are not consecutive")
        if natural != expected_index:
            raise CtValidationError("RNAstructure CT natural index differs from row index")
        expected_previous = 0 if expected_index == 1 else expected_index - 1
        expected_following = 0 if expected_index == length else expected_index + 1
        if previous != expected_previous or following != expected_following:
            raise CtValidationError("RNAstructure CT neighbor indices are invalid")
        if pair < 0 or pair > length:
            raise CtValidationError("RNAstructure CT pair index is outside the structure")
        if pair == expected_index:
            raise CtValidationError("RNAstructure CT self-pairing is invalid")
        observed_bases.append(base)
        pair_indices.append(pair)

    observed = "".join(observed_bases)
    if observed.replace("U", "T") != expected:
        raise CtValidationError("RNAstructure CT sequence differs from input sequence")
    for index, pair in enumerate(pair_indices, 1):
        if pair and pair_indices[pair - 1] != index:
            raise CtValidationError("RNAstructure CT pairing is not reciprocal")

    pairs = [(index, pair) for index, pair in enumerate(pair_indices, 1) if index < pair]
    for pair_index, (left, right) in enumerate(pairs):
        for other_left, other_right in pairs[pair_index + 1 :]:
            if left < other_left < right < other_right:
                raise CtValidationError(
                    "RNAstructure CT crossing pairs cannot be represented as dot-bracket"
                )

    dot = ["."] * length
    for left, right in pairs:
        dot[left - 1] = "("
        dot[right - 1] = ")"
    return CtStructure(
        length=length,
        title=title,
        sequence=observed,
        pair_indices=tuple(pair_indices),
        dot_bracket="".join(dot),
        header_energy=header_energy,
    )
