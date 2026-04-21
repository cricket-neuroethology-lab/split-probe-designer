from __future__ import annotations

# [P0013] begin
from dataclasses import dataclass
from pathlib import Path


CANONICAL_BASES = set("ACGT")
AMBIGUOUS_BASES = set("NRYMKSWBDHV")


@dataclass(slots=True)
class TargetRecord:
    target_id: str
    target_name: str
    sequence: str
    length: int
    canonical_count: int
    ambiguous_count: int
    invalid_count: int
    status: str
    checked: bool = True


def normalize_sequence(raw_sequence: str) -> str:
    pieces = []
    for line in raw_sequence.splitlines():
        stripped = "".join(line.split())
        if stripped:
            pieces.append(stripped)
    return "".join(pieces).upper().replace("U", "T")


def classify_sequence(sequence: str) -> tuple[int, int, int]:
    canonical = 0
    ambiguous = 0
    invalid = 0
    for base in sequence:
        if base in CANONICAL_BASES:
            canonical += 1
        elif base in AMBIGUOUS_BASES:
            ambiguous += 1
        else:
            invalid += 1
    return canonical, ambiguous, invalid


def infer_target_status(sequence: str) -> str:
    if not sequence:
        return "empty"
    canonical, ambiguous, invalid = classify_sequence(sequence)
    if invalid > 0:
        return "invalid_chars"
    if canonical == 0 and ambiguous > 0:
        return "ambiguous_only"
    if ambiguous > 0:
        return "contains_ambiguity"
    return "loaded"


def make_target_record(target_id: str, target_name: str, raw_sequence: str) -> TargetRecord:
    normalized = normalize_sequence(raw_sequence)
    canonical, ambiguous, invalid = classify_sequence(normalized)
    status = infer_target_status(normalized)
    return TargetRecord(
        target_id=target_id,
        target_name=target_name,
        sequence=normalized,
        length=len(normalized),
        canonical_count=canonical,
        ambiguous_count=ambiguous,
        invalid_count=invalid,
        status=status,
    )


def parse_fasta_text(text: str) -> list[TargetRecord]:
    records: list[TargetRecord] = []

    current_name: str | None = None
    current_lines: list[str] = []
    record_index = 0

    def flush_current() -> None:
        nonlocal record_index, current_name, current_lines
        if current_name is None:
            return
        record_index += 1
        record = make_target_record(
            target_id=f"T{record_index:03d}",
            target_name=current_name,
            raw_sequence="".join(current_lines),
        )
        records.append(record)
        current_name = None
        current_lines = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\n")
        if not line.strip():
            continue
        if line.startswith(">"):
            flush_current()
            current_name = line[1:].strip() or f"target_{record_index + 1}"
            current_lines = []
        else:
            if current_name is None:
                current_name = f"target_{record_index + 1}"
            current_lines.append(line.strip())

    flush_current()
    return records



def build_target_record(target_name: str, sequence: str, *, target_id: str | None = None) -> TargetRecord:
    normalized_name = str(target_name or "").strip() or "unnamed_target"
    normalized_sequence = str(sequence or "").strip().upper()

    canonical_bases = set("ACGTU")
    ambiguous_bases = set("RYSWKMBDHVN")

    canonical_count = 0
    ambiguous_count = 0
    invalid_count = 0

    for ch in normalized_sequence:
        if ch in canonical_bases:
            canonical_count += 1
        elif ch in ambiguous_bases:
            ambiguous_count += 1
        else:
            invalid_count += 1

    status = "ok" if invalid_count == 0 else "invalid"

    return TargetRecord(
        target_id=str(target_id or "").strip() or "T000",
        target_name=normalized_name,
        sequence=normalized_sequence,
        length=len(normalized_sequence),
        canonical_count=canonical_count,
        ambiguous_count=ambiguous_count,
        invalid_count=invalid_count,
        status=status,
        checked=True,
    )


def load_fasta_file(path: str | Path) -> list[TargetRecord]:
    text = Path(path).expanduser().resolve().read_text(encoding="utf-8")
    return parse_fasta_text(text)


def build_target_preview(record: TargetRecord) -> str:
    head = record.sequence[:80] if record.sequence else ""
    tail = record.sequence[-80:] if record.sequence else ""
    if record.length <= 160:
        sequence_preview = record.sequence
    else:
        sequence_preview = f"{head} ... {tail}"

    return (
        f"target_id={record.target_id}\n"
        f"target_name={record.target_name}\n"
        f"length={record.length}\n"
        f"status={record.status}\n"
        f"canonical={record.canonical_count}, "
        f"ambiguous={record.ambiguous_count}, "
        f"invalid={record.invalid_count}\n"
        f"sequence={sequence_preview}"
    )
# [P0013] end
