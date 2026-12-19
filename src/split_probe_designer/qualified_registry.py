"""Pinned, versioned source qualification registry.

This module and the JSON registry are excluded from the executable source
digest.  Qualification therefore follows a non-circular freeze sequence:
freeze source bytes, calculate the source digest, append an explicit qualified
entry, then pin the complete registry bytes here.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


REGISTRY_SCHEMA = "SPD_QUALIFIED_SOURCE_REGISTRY_V1"
REGISTRY_FILENAME = "qualified_source_registry.json"
MINIMUM_REGISTRY_GENERATION = 20
TRUSTED_REGISTRY_SHA256 = "9acc1156677fcad7356d3465ded42e12228086f27160ba3b0fc87b8200b441d0"


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class RegistrySnapshot:
    payload: dict
    sha256: str
    path: Path


def load_registry(path: Path | None = None) -> RegistrySnapshot:
    registry_path = path or Path(__file__).with_name(REGISTRY_FILENAME)
    if not registry_path.is_file():
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_MISSING")
    raw = registry_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != TRUSTED_REGISTRY_SHA256:
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_DIGEST_MISMATCH")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_INVALID") from exc
    if payload.get("schema") != REGISTRY_SCHEMA:
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_SCHEMA_MISMATCH")
    generation = payload.get("generation")
    if type(generation) is not int or generation < MINIMUM_REGISTRY_GENERATION:
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_ROLLBACK")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_EMPTY")
    release_ids = [entry.get("release_id") for entry in entries if isinstance(entry, dict)]
    if len(release_ids) != len(entries) or len(set(release_ids)) != len(release_ids):
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_DUPLICATE_RELEASE")
    if any(entry.get("qualification_status") != "QUALIFIED" for entry in entries):
        raise RegistryError("QUALIFIED_SOURCE_REGISTRY_UNQUALIFIED_ENTRY")
    return RegistrySnapshot(payload=payload, sha256=digest, path=registry_path)


def qualified_digest_present(digest_schema: str, digest_sha256: str) -> bool:
    return any(
        entry.get("source_digest_schema") == digest_schema
        and entry.get("source_digest_sha256") == digest_sha256
        for entry in load_registry().payload["entries"]
    )
