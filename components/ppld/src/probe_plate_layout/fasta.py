"""Lossless sequence-case input, strict SPD pairing, no biological inference."""
from pathlib import Path
import hashlib
import json
import uuid
from .models import ContractError, SourceRecord, SourceInstance, ProbePair, TargetRun
from .naming import FIELDS, HEADER_CONTRACT, decode, has_controls


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_records(data: bytes, contract=None):
    try:
        text = data.decode("utf-8")
    except UnicodeError as exc:
        raise ContractError("FASTA must be UTF-8") from exc
    records = []
    header = None
    chunks = []
    seen = set()

    def flush():
        if header is None:
            return
        if header in seen:
            raise ContractError("Duplicate FASTA header")
        seen.add(header)
        parts = header[1:].split("|")
        if len(parts) < 3 or parts[-1] not in {"P1", "P2"}:
            raise ContractError("Require target|candidate=...|P1 or P2")
        target = parts[0]
        if not target.strip() or any(target.startswith(x + "=") for x in FIELDS):
            raise ContractError("Missing or ambiguous target label; metadata cannot be inferred")
        target = decode(target, contract)
        fields = {}
        for token in parts[1:-1]:
            key, sep, value = token.partition("=")
            if not sep or key not in FIELDS or key in fields or not value.strip():
                raise ContractError("Unknown, repeated or empty header field: " + key)
            fields[key] = decode(value, contract) if key in {"candidate", "adapter"} else value
        if not fields.get("candidate"):
            raise ContractError("Missing candidate= identity; pairing by adjacency is forbidden")
        if any(has_controls(x) for x in (target, *fields.values(), header)):
            raise ContractError("Control characters in FASTA header")
        sequence = "".join(chunks)
        if not sequence or any(c not in "ACGTacgt" for c in sequence):
            raise ContractError("Sequence must be nonempty A/C/G/T (case preserved); whitespace/ambiguity/modifications unsupported")
        records.append(SourceRecord(len(records), header, sequence, target, fields['candidate'], parts[-1], tuple(fields.items())))

    for line in text.splitlines():
        if not line.strip():
            continue
        if line.startswith(">"):
            flush()
            header, chunks = line, []
        else:
            if header is None:
                raise ContractError("Sequence before first FASTA header")
            chunks.append(line)
    flush()
    if not records:
        raise ContractError("No FASTA records")
    return tuple(records)


def reconstruct_pairs(records):
    buckets = {}
    for record in records:
        sides = buckets.setdefault(record.candidate, {})
        if record.side in sides:
            raise ContractError(f"Duplicate {record.side} for candidate {record.candidate}")
        sides[record.side] = record
    pairs = []
    for candidate, sides in buckets.items():
        if set(sides) != {"P1", "P2"}:
            raise ContractError(f"Incomplete pair {candidate}: require exactly P1 and P2")
        if sides['P1'].target != sides['P2'].target:
            raise ContractError(f"Contradictory target labels for {candidate}")
        for key in FIELDS:
            if dict(sides['P1'].fields).get(key) != dict(sides['P2'].fields).get(key):
                raise ContractError(f"Contradictory {key} metadata for {candidate}")
        pairs.append(ProbePair(candidate, sides['P1'].target, sides['P1'], sides['P2']))
    return tuple(pairs)


def target_runs(pairs):
    runs = []
    for pair in pairs:
        if runs and runs[-1].target == pair.target:
            previous = runs[-1]
            runs[-1] = TargetRun(pair.target, previous.pairs + (pair,))
        else:
            runs.append(TargetRun(pair.target, (pair,)))
    return tuple(runs)


def load_source(path, instance_id=None):
    path = Path(path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ContractError("Input must be a file")
    stat = path.stat()
    data = path.read_bytes()
    sidecar = path.with_suffix(path.suffix + '.provenance.json')
    sidecar_bytes = sidecar.read_bytes() if sidecar.exists() else None
    contract = None
    if sidecar_bytes is not None:
        try:
            payload = json.loads(sidecar_bytes)
            if not isinstance(payload, dict) or payload.get('export_sha256') != sha256(data):
                raise ContractError("Source sidecar checksum mismatch")
            contract = payload.get('header_contract')
        except (ValueError, UnicodeError) as exc:
            raise ContractError("Invalid source sidecar") from exc
        if contract not in {None, HEADER_CONTRACT}:
            raise ContractError("Unsupported source header contract")
    records = parse_records(data, contract)
    pairs = reconstruct_pairs(records)
    result = SourceInstance(instance_id or uuid.uuid4().hex, str(path), sha256(data), (stat.st_dev, stat.st_ino), (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size),
                            data, sidecar_bytes, contract, records, pairs, target_runs(pairs))
    assert_fresh(result)
    return result


def assert_fresh(source):
    try:
        path = Path(source.path)
        stat = path.stat()
        sidecar = path.with_suffix(path.suffix + '.provenance.json')
        if (stat.st_dev, stat.st_ino) != source.physical_key or (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size) != source.disk_signature or sha256(path.read_bytes()) != source.sha256:
            raise ContractError("Stale input: " + source.path + "; remove and explicitly re-import")
        if (sidecar.read_bytes() if sidecar.exists() else None) != source.sidecar_bytes:
            raise ContractError("Stale source provenance; explicitly re-import " + source.path)
    except OSError as exc:
        raise ContractError("Source unavailable; explicitly re-import " + source.path) from exc
