"""SPD header contract v1, isolated from its database/publication services.

Derived from audited SPD native_export._build_export_header and
annotation_integrity.escape at 5fc16e46. See docs/REUSE.md and LICENSE.
One formatter is shared by core, GUI preview and export verification.
"""
from urllib.parse import unquote
import unicodedata
from .models import ContractError, NamingPolicy, SourceRecord

HEADER_CONTRACT = "R5_FIX2_PERCENT_HEADER_V1"
FIELDS = ("rank", "candidate", "tile", "penalty", "adapter")


def has_controls(value):
    return any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in value)


def escape(value):
    return str(value).replace("%", "%25").replace("|", "%7C").replace("\r", "%0D").replace("\n", "%0A")


def decode(value, contract):
    if contract is None:
        return value
    if contract != HEADER_CONTRACT:
        raise ContractError("Unsupported header contract")
    try:
        result = unquote(value, errors="strict")
    except UnicodeError as exc:
        raise ContractError("Invalid escaped UTF-8 identity") from exc
    if escape(result) != value or has_controls(result):
        raise ContractError("Noncanonical or control-containing escaped identity")
    return result


def output_name(record: SourceRecord, policy: NamingPolicy, contract: str | None):
    if policy.preserve_original:
        name = record.original_name
    else:
        encode = escape if contract == HEADER_CONTRACT else str
        values = dict(record.fields)
        parts = []
        if policy.include_target:
            target = record.target
            if policy.use_normalized_target_name and policy.normalized_target_name.strip():
                target = policy.normalized_target_name.strip()
            target = policy.prefix.strip() + target
            if contract is None and "|" in target:
                raise ContractError("Legacy target/prefix contains '|'; use an explicitly escaped source contract")
            parts.append(encode(target))
        for field, enabled in (("rank", policy.include_rank), ("candidate", policy.include_candidate_id),
                               ("tile", policy.include_tile), ("penalty", policy.include_penalty),
                               ("adapter", policy.include_adapter)):
            if enabled and values.get(field):
                value = record.candidate if field == "candidate" else values[field]
                parts.append(field + "=" + (encode(value) if field in {"candidate", "adapter"} else value))
        parts.append(record.side)
        name = "|".join(parts)
    if not name.strip() or has_controls(name):
        raise ContractError("Output name is empty or contains unsupported control characters")
    return name
