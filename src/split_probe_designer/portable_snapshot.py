"""Explicit portable evidence core. Production Tier B is not configured.

TEST trust is opt-in, external to the archive and cannot confer production or
strict-original verification. No existing verifier calls this module.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from types import MappingProxyType
from typing import Callable, Mapping

VERSION = "1.0.0"
MAX_JSON = 16 * 1024 * 1024
MAX_FILES = 4096
MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_SCALARS = 200000
MAX_STRING = 65536
MAX_DIRECTORIES = 4096
MAX_ENTRIES = 12288
MAX_DIRECTORY_DEPTH = 32
DOMAIN = "SPD_PORTABLE_SNAPSHOT_PAYLOAD_V1"


class SnapshotError(ValueError):
    def __init__(self, reason: str, verdict: str = "INVALID"):
        self.reason = reason
        self.verdict = verdict
        super().__init__(reason)


def require(condition: bool, reason: str, verdict: str = "INVALID") -> None:
    if not condition:
        raise SnapshotError(reason, verdict)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: object) -> bytes:
    """RFC8785 subset used by these integer-only envelope schemas."""
    nodes = 0
    def encode(v: object, depth: int = 0) -> str:
        nonlocal nodes
        nodes += 1
        require(nodes <= MAX_SCALARS and depth <= MAX_JSON_DEPTH, "JSON_COMPLEXITY_BUDGET")
        if v is None:
            return "null"
        if type(v) is bool:
            return "true" if v else "false"
        if type(v) is int:
            require(abs(v) <= 9007199254740991, "INTEGER_RANGE")
            return str(v)
        if isinstance(v, str):
            require(len(v) <= MAX_STRING, "JSON_STRING_BUDGET")
            require(not any(0xD800 <= ord(c) <= 0xDFFF for c in v), "UNICODE_SURROGATE")
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if isinstance(v, list):
            return "[" + ",".join(encode(x, depth + 1) for x in v) + "]"
        if isinstance(v, dict):
            require(all(isinstance(k, str) for k in v), "JSON_KEY")
            for k in v:
                encode(k)
            keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
            return "{" + ",".join(encode(k, depth + 1) + ":" + encode(v[k], depth + 1) for k in keys) + "}"
        raise SnapshotError("NON_INTEGER_JSON_NUMBER_OR_TYPE")
    return encode(value).encode("utf-8")


def domain_hash(domain: str, value: object) -> str:
    return sha(domain.encode("ascii") + b"\0" + canonical(value))


def parse(data: bytes) -> object:
    require(type(data) is bytes and len(data) <= MAX_JSON, "JSON_BUDGET")
    # Bound nesting and scalar work before json.loads allocates containers.
    depth = scalars = string_length = 0
    quoted = escaped = False
    for ch in data:
        if quoted:
            string_length += 1
            require(string_length <= MAX_STRING * 6 + 2, "JSON_STRING_BUDGET")
            if escaped:
                escaped = False
            elif ch == 92:
                escaped = True
            elif ch == 34:
                quoted = False
        elif ch == 34:
            quoted = True
            string_length = 0
            scalars += 1
        elif ch in (91, 123):
            depth += 1
            scalars += 1
            require(depth <= MAX_JSON_DEPTH, "JSON_DEPTH_BUDGET")
        elif ch in (93, 125):
            depth -= 1
            require(depth >= 0, "MALFORMED_JSON")
        elif ch in (44, 58):
            scalars += 1
        require(scalars <= MAX_SCALARS, "JSON_SCALAR_BUDGET")
    def pairs(items: list) -> dict:
        out = {}
        for k, v in items:
            require(k not in out, "DUPLICATE_JSON_KEY")
            out[k] = v
        return out
    def noninteger(value: str):
        raise SnapshotError("NON_INTEGER_JSON_NUMBER")
    def integer(value: str) -> int:
        digits = value[1:] if value.startswith("-") else value
        require(len(digits) <= 16, "INTEGER_RANGE")
        result = int(value)
        require(abs(result) <= 9007199254740991, "INTEGER_RANGE")
        return result
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs,
                           parse_int=integer, parse_float=noninteger, parse_constant=noninteger)
        canonical(value)
        return value
    except SnapshotError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise SnapshotError("MALFORMED_JSON") from exc


def validate(value: object, schema: dict, root: dict | None = None) -> None:
    """Validate the closed set of keywords present in shipped schemas."""
    root = schema if root is None else root
    if "$ref" in schema:
        ref = schema["$ref"]
        require(ref.startswith("#/$defs/") and ref.count("/") == 2, "SCHEMA_REF")
        validate(value, root["$defs"][ref.rsplit("/", 1)[1]], root)
    if "const" in schema:
        require(type(value) is type(schema["const"]) and value == schema["const"], "SCHEMA_CONST")
    if "enum" in schema:
        require(any(type(value) is type(x) and value == x for x in schema["enum"]), "SCHEMA_ENUM")
    if "type" in schema:
        types = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
        require(type(value) is types[schema["type"]], "SCHEMA_TYPE")
    if "anyOf" in schema:
        for branch in schema["anyOf"]:
            try:
                validate(value, branch, root)
                break
            except SnapshotError:
                continue
        else:
            raise SnapshotError("SCHEMA_ANYOF")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        require(set(schema.get("required", [])) <= value.keys(), "SCHEMA_REQUIRED")
        if schema.get("additionalProperties") is False:
            require(value.keys() <= properties.keys(), "SCHEMA_EXTRA")
        for k in properties.keys() & value.keys():
            validate(value[k], properties[k], root)
    if isinstance(value, list):
        require(len(value) >= schema.get("minItems", 0) and len(value) <= schema.get("maxItems", MAX_FILES), "SCHEMA_ARRAY_SIZE")
        if schema.get("uniqueItems"):
            require(len({canonical(x) for x in value}) == len(value), "SCHEMA_DUPLICATE")
        if "items" in schema:
            for item in value:
                validate(item, schema["items"], root)
    if isinstance(value, str):
        require(len(value) >= schema.get("minLength", 0) and len(value) <= schema.get("maxLength", MAX_JSON), "SCHEMA_STRING_SIZE")
        if "pattern" in schema:
            require(re.fullmatch(schema["pattern"], value) is not None, "SCHEMA_PATTERN")
    if type(value) is int:
        require(value >= schema.get("minimum", -9007199254740991) and value <= schema.get("maximum", 9007199254740991), "SCHEMA_INTEGER_RANGE")
    for branch in schema.get("allOf", []):
        validate(value, branch, root)
    if "if" in schema:
        try:
            validate(value, schema["if"], root)
            match = True
        except SnapshotError:
            match = False
        if ("then" if match else "else") in schema:
            validate(value, schema["then" if match else "else"], root)


def _schema(name: str) -> dict:
    return json.loads(Path(__file__).with_name("portable_schemas").joinpath(name + ".json").read_text())


def logical_path(value: str) -> str:
    require(isinstance(value, str) and len(value) <= 240 and
            re.fullmatch(r"objects/[A-Za-z0-9][A-Za-z0-9._/-]*", value) is not None,
            "LOGICAL_PATH")
    require(all(p not in ("", ".", "..") for p in value.split("/")), "PATH_TRAVERSAL")
    require(not value.lower().endswith(("-wal", "-shm", "-journal")), "TRANSPORT_SIDECAR")
    return value


@contextmanager
def directory(path: Path):
    """Walk absolute ancestors with O_NOFOLLOW, never Path.resolve aliases."""
    path = Path(os.path.abspath(path))
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def _identity(s: os.stat_result) -> tuple:
    return (s.st_dev, s.st_ino, s.st_mode, s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _read(fd: int, parts: list[str], limit: int, *, _sync: bool = False) -> tuple[bytes, tuple]:
    parent = os.dup(fd)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = nxt
        filefd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(filefd)
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "REGULAR_SINGLE_LINK_REQUIRED")
            require(before.st_size <= limit, "FILE_BUDGET")
            chunks = []
            remaining = before.st_size
            while remaining:
                chunk = os.read(filefd, min(remaining, 1024 * 1024))
                require(bool(chunk), "FILE_TRUNCATED")
                chunks.append(chunk)
                remaining -= len(chunk)
            require(not os.read(filefd, 1), "FILE_GREW")
            require(_identity(before) == _identity(os.fstat(filefd)), "FILE_RACED")
            if _sync:
                os.fsync(filefd)
            return b"".join(chunks), _identity(before)
        finally:
            os.close(filefd)
    finally:
        os.close(parent)


def _inventory(fd: int, *, _recovery_marker_identity: tuple | None = None) -> set[str]:
    """Streaming, global budgets include empty directories before descent."""
    out = set()
    entries = directories = total = payload_total = 0
    def walk(current: int, prefix: str, depth: int) -> None:
        nonlocal entries, directories, total, payload_total
        with os.scandir(current) as iterator:
            for entry in iterator:
                entries += 1
                require(entries <= MAX_ENTRIES, "ENTRY_BUDGET")
                name = entry.name
                require(name not in ("", ".", "..") and "/" not in name, "DIRECTORY_NAME")
                path = prefix + name
                s = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(s.st_mode):
                    directories += 1
                    require(directories <= MAX_DIRECTORIES, "DIRECTORY_BUDGET")
                    require(depth < MAX_DIRECTORY_DEPTH, "DIRECTORY_DEPTH_BUDGET")
                    require(path == "objects" or path.startswith("objects/"), "EXTRA_DIRECTORY")
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                    try:
                        walk(child, path + "/", depth + 1)
                    finally:
                        os.close(child)
                else:
                    recovery_marker = (_recovery_marker_identity is not None and
                                       path in (".complete.pending", "COMPLETE.json") and
                                       (s.st_dev, s.st_ino) == _recovery_marker_identity)
                    require(stat.S_ISREG(s.st_mode) and
                            (s.st_nlink == 1 or (recovery_marker and s.st_nlink == 2)), "UNSAFE_MEMBER")
                    envelope = path in ("manifest.json", "COMPLETE.json") or recovery_marker
                    require(s.st_size <= (MAX_JSON if envelope else MAX_FILE), "FILE_BUDGET")
                    total += s.st_size
                    require(total <= MAX_TOTAL + (3 if _recovery_marker_identity else 2) * MAX_JSON, "TOTAL_BUDGET")
                    if not envelope:
                        payload_total += s.st_size
                        require(payload_total <= MAX_TOTAL, "TOTAL_BUDGET")
                    out.add(path)
                    require(len(out) <= MAX_FILES + (3 if _recovery_marker_identity else 2), "INVENTORY_BUDGET")
    walk(fd, "", 0)
    return out


@dataclass(frozen=True)
class TestPolicy:
    """Only synthetic fixtures; not an owner production configuration."""
    authority: str
    operator: str
    host: str
    authorization: str
    policy_id: str
    expected_run: str
    expected_sequence: str
    expected_nonce: str
    expected_source: str
    registry_sha256: str
    pin_sha256: str
    catalog_bytes: bytes
    catalog_pin: str
    expected_snapshot: str
    domain_validator: Callable[[dict, Mapping[str, bytes]], None]
    require_latest: bool = False


def _test_policy(policy: TestPolicy | None) -> TestPolicy:
    require(type(policy) is TestPolicy, "BLOCKED_OWNER_CONFIGURATION", "BLOCKED_OWNER_CONFIGURATION")
    require(all(isinstance(x, str) and x.startswith("TEST_") for x in
                (policy.authority, policy.operator, policy.host, policy.authorization, policy.policy_id)), "TEST_IDENTITIES_REQUIRED")
    require(callable(policy.domain_validator), "DOMAIN_ADAPTER_REQUIRED")
    require(not policy.require_latest, "OFFLINE_LATEST_UNPROVABLE")
    return policy


def _utc(value: str) -> datetime:
    try:
        require(value.endswith("Z"), "UTC_REQUIRED")
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except (ValueError, TypeError, AttributeError) as exc:
        raise SnapshotError("INVALID_UTC") from exc


def _core(manifest: dict, images: Mapping[str, bytes], policy: TestPolicy) -> dict:
    validate(manifest, _schema("manifest"))
    p, a = manifest["payload"], manifest["authentication"]
    o, c, d, s = (p[k] for k in ("original", "capture", "database", "source"))
    require(p["requested_assurance"] == "AUTHENTICATED_CAPTURE" and p["scope"] == "FROZEN_RUN_BUNDLE", "EXPLICIT_B_REQUIRED")
    require(a["profile"] == c["authentication_profile"] == "OWNER_PINNED_CATALOG_V1", "PROFILE", "UNSUPPORTED_VERSION")
    require(all(a[k] is None for k in ("key_id", "key_fingerprint_sha256", "signature_base64url")), "SIGNING_DEFERRED")
    require(a["payload_sha256"] == domain_hash(DOMAIN, p), "PAYLOAD_HASH")
    require(p["snapshot_id"] == policy.expected_snapshot and o["run_id"] == policy.expected_run and
            c["capture_sequence"] == policy.expected_sequence and c["nonce_hex"] == policy.expected_nonce, "REPLAY_BINDING")
    require((c["authority_id"], c["operator_id"], c["host_platform"], c["capture_authorization_id"], c["trust_policy_id"]) ==
            (policy.authority, policy.operator, policy.host, policy.authorization, policy.policy_id), "AUTHORIZATION_BINDING")
    require(_utc(c["started_utc"]) <= _utc(c["completed_utc"]), "TIME_ORDER")
    if c["expires_utc"] is not None:
        require(_utc(c["completed_utc"]) <= _utc(c["expires_utc"]), "EXPIRY_ORDER")
        require(datetime.now().astimezone() <= _utc(c["expires_utc"]), "CAPTURE_EXPIRED")
    require(c["application_epoch"] and c["writer_state"] == "QUIESCENT_LOCKED" and c["bundle_coherence"] == "PROVEN_SINGLE_EPOCH", "FREEZE_REQUIRED")
    require(d["source_wal_state"] in ("EMPTY", "ABSENT") and d["consistency_strategy"] == "QUIESCENT_CHECKPOINTED_BYTE_COPY", "WAL_OR_STRATEGY")
    require(d["source_wal_sha256"] == (sha(b"") if d["source_wal_state"] == "EMPTY" else None), "WAL_HASH")
    require(d["original_db_logical_path"] == d["logical_path"] and d["transformation_report_path"] is None, "ORIGINAL_DB_BYTE_COPY_REQUIRED")
    require(o["strict_result_at_capture"] == "STRICT_ORIGINAL_VERIFIED" and
            o["original_identity_attestation"] == "TRUSTED_CAPTURE_OBSERVATION" and
            o["historical_preservation_claim"] == "NO_HISTORICAL_EXCEPTION_CLAIM", "NO_RETROACTIVE_TRUST")
    rows = p["logical_files"]
    paths = [logical_path(r["logical_path"]) for r in rows]
    roles = [r["role"] for r in rows]
    require(len(set(x.casefold() for x in paths)) == len(paths) and len(set(roles)) == len(roles), "DUPLICATE_PATH_OR_ROLE")
    require(set(paths) == set(images), "EXACT_IMAGES")
    required = {"ORIGINAL_RUN_DB", "RUN_CONTEXT", "EXECUTION_CONTRACT", "RUN_IDENTITY", "RECEIPT", "PUBLICATION_JOURNAL", "PUBLICATION_MARKER", "NATIVE_FASTA", "PLATE_CSV", "EXPORT_MANIFEST", "EXPORT_PROVENANCE", "SOURCE_MANIFEST", "QUALIFIED_REGISTRY", "SOURCE_PIN_BYTES", "CAPTURE_REPORT", "SCIENTIFIC_REPORT", "HISTORY_BINDING_REPORT"}
    require(required <= set(roles), "REQUIRED_ROLES", "INCOMPLETE")
    index = dict(zip(paths, rows))
    require(sum(len(x) for x in images.values()) <= MAX_TOTAL, "TOTAL_BUDGET")
    for path, row in index.items():
        data = images[path]
        require(type(data) is bytes and len(data) <= MAX_FILE, "IMMUTABLE_IMAGE_REQUIRED")
        require(row["size_bytes"] == len(data) and row["sha256"] == sha(data), "CONTENT_HASH")
        require(row["transformation"] == "BYTE_COPY" and row["original_sha256"] == row["sha256"] and row["original_path"], "BYTE_PROVENANCE")
    def bound(path: str, role: str) -> bytes:
        require(path in index and index[path]["role"] == role, "ROLE_REFERENCE")
        return images[path]
    registry = bound(s["registry_logical_path"], "QUALIFIED_REGISTRY")
    pin = bound(s["pin_logical_path"], "SOURCE_PIN_BYTES")
    require(sha(registry) == s["qualified_registry_sha256"] == policy.registry_sha256 and
            sha(pin) == s["qualified_pin_sha256"] == policy.pin_sha256, "EXTERNAL_SOURCE_PIN")
    source_rows = parse(bound(s["source_manifest_path"], "SOURCE_MANIFEST"))
    require(isinstance(source_rows, list) and len(source_rows) == s["digest_file_count"] and
            all(type(x) is list and len(x) == 2 and all(type(v) is str for v in x) for x in source_rows), "SOURCE_MANIFEST")
    require(sha(json.dumps(source_rows, sort_keys=True, separators=(",", ":")).encode()) == s["sha256"], "SOURCE_DIGEST")
    require(s["sha256"] == policy.expected_source, "SOURCE_NOT_ALLOWED", "UNKNOWN_SOURCE")
    reg = parse(registry)
    require(reg["generation"] == s["qualified_registry_generation"], "SOURCE_GENERATION")
    matches = [e for e in reg["entries"] if e.get("source_digest_sha256") == s["sha256"] and e.get("identity_scheme") == s["identity_scheme"] and e.get("package_version") == s["package_version"]]
    require(len(matches) == 1 and matches[0]["qualification_status"] == "QUALIFIED" and
            matches[0]["assurance"] == s["qualification_assurance"] and
            matches[0]["source_digest_schema"] == s["digest_schema"] and
            all(matches[0][k] == s[k] for k in ("execution_contract_schema", "evidence_schema", "verification_contract")), "SOURCE_REGISTRY_ENTRY")
    require(c["creation_tool_source_sha256"] == s["sha256"], "TOOL_SOURCE")
    for role, key in [("RUN_CONTEXT", "run_context_sha256"), ("EXECUTION_CONTRACT", "execution_contract_sha256")]:
        require(sha(images[paths[roles.index(role)]]) == o[key], "CONTEXT_BINDING")
    strict = parse(bound(o["strict_capture_report_path"], "CAPTURE_REPORT"))
    freeze = parse(bound(c["freeze_report_path"], "CAPTURE_REPORT"))
    require(strict == freeze and strict["run_id"] == o["run_id"] and strict["epoch"] == c["application_epoch"] and strict["authorization"] == policy.authorization and strict["result"] == "TEST_STRICT_CAPTURE_OBSERVED", "CAPTURE_REPORT")
    require(o["receipt_logical_paths"] and all(index.get(x, {}).get("role") == "RECEIPT" for x in o["receipt_logical_paths"]), "RECEIPT_REFERENCE")
    require(o["bound_destinations"] and {x["receipt_logical_path"] for x in o["bound_destinations"]} == set(o["receipt_logical_paths"]), "DESTINATION_BINDING")
    h = o["history_binding"]
    require(isinstance(h, dict) and h["history_run_id"] == o["run_id"] and h["history_record_output_dir"] == o["observed_root"]["absolute_path"], "HISTORY_BINDING")
    row = {"run_id": h["history_run_id"], "output_dir": h["history_record_output_dir"], "history_database_path": h["history_database_original_path"]}
    require(domain_hash("SPD_CAPTURED_HISTORY_ROW_V1", row) == h["history_row_domain_sha256"], "HISTORY_ROW")
    report = parse(bound(h["capture_binding_report_path"], "HISTORY_BINDING_REPORT"))
    require(report == dict(row, epoch=c["application_epoch"], history_database_sha256=h["history_database_sha256"], row_sha256=h["history_row_domain_sha256"]), "HISTORY_REPORT")
    db = bound(d["logical_path"], "ORIGINAL_RUN_DB")
    require(len(db) >= 100 and db[:16] == b"SQLite format 3\0" and db[18:20] == b"\1\1", "STANDALONE_MEMORY_DB_REQUIRED")
    require(d["source_journal_mode"] == "DELETE", "TEST_DB_ADAPTER_DELETE_ONLY")
    require(hasattr(sqlite3.Connection, "deserialize"), "SQLITE_MEMORY_IMAGE_UNAVAILABLE", "BLOCKED_OWNER_CONFIGURATION")
    conn = sqlite3.connect(":memory:")
    try:
        conn.deserialize(db)
        conn.execute("PRAGMA query_only=ON")
        steps = 0
        def progress():
            nonlocal steps
            steps += 1
            return int(steps > 10000)
        conn.set_progress_handler(progress, 1000)
        require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "DATABASE_INTEGRITY")
        require(conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0, "EMPTY_DOMAIN")
    finally:
        conn.close()
    integrity = parse(bound(d["integrity_check_report_path"], "SCIENTIFIC_REPORT"))
    require(d["domain_validation_report_path"] == d["integrity_check_report_path"] and integrity["db_sha256"] == sha(db) and integrity["run_id"] == o["run_id"] and integrity["epoch"] == c["application_epoch"], "DOMAIN_REPORT")
    policy.domain_validator(p, MappingProxyType(dict(images)))
    return p


def _anchor(manifest: dict, policy: TestPolicy) -> None:
    p, a = manifest["payload"], manifest["authentication"]
    require(type(policy.catalog_bytes) is bytes and sha(policy.catalog_bytes) == policy.catalog_pin == a["catalog_entry_sha256"], "EXTERNAL_CATALOG_PIN")
    e = parse(policy.catalog_bytes)
    validate(e, _schema("catalog"))
    c, o = p["capture"], p["original"]
    require(e["entry_id"] == a["catalog_entry_id"] and e["snapshot_id"] == p["snapshot_id"] and e["payload_domain_sha256"] == a["payload_sha256"], "CATALOG_CAPTURE")
    require(e["original_binding_domain_sha256"] == domain_hash("SPD_ORIGINAL_BINDING_V1", o) and e["source_sha256"] == p["source"]["sha256"], "CATALOG_ORIGINAL_SOURCE")
    require(e["authority_id"] == policy.authority and e["policy_id"] == policy.policy_id and e["capture_sequence"] == policy.expected_sequence and e["status"] == "ACTIVE" and e["revocation_epoch"] == "0" and e["key_id"] is None, "CATALOG_AUTHORIZATION_REVOCATION")
    require(e["strict_capture_report_sha256"] == next(x["sha256"] for x in p["logical_files"] if x["logical_path"] == o["strict_capture_report_path"]), "CATALOG_STRICT_REPORT")
    require(_utc(e["received_utc"]) >= _utc(c["completed_utc"]), "CATALOG_TIME")


def verify_portable_snapshot(root: Path, *, test_policy: TestPolicy | None = None) -> dict:
    """Read-only, no fallback, no anchor/catalog enrollment or original I/O."""
    try:
        policy = _test_policy(test_policy)
        with directory(root) as fd:
            names = _inventory(fd)
            require("COMPLETE.json" in names and "manifest.json" in names, "MISSING_COMPLETION", "INCOMPLETE")
            manifest_bytes, _ = _read(fd, ["manifest.json"], MAX_JSON)
            manifest = parse(manifest_bytes)
            require(isinstance(manifest, dict) and manifest.get("version") == VERSION and manifest.get("format") == "SPD_PORTABLE_SNAPSHOT", "WIRE_VERSION", "UNSUPPORTED_VERSION")
            validate(manifest, _schema("manifest"))
            marker = parse(_read(fd, ["COMPLETE.json"], MAX_JSON)[0])
            validate(marker, _schema("complete"))
            p = manifest["payload"]
            require(marker == dict(format="SPD_SNAPSHOT_COMPLETE", version=VERSION, snapshot_id=p["snapshot_id"], payload_domain_sha256=manifest["authentication"]["payload_sha256"], manifest_bytes_sha256=sha(manifest_bytes), logical_file_count=len(p["logical_files"])), "COMPLETION_MISMATCH")
            paths = [logical_path(r["logical_path"]) for r in p["logical_files"]]
            expected = set(paths) | {"manifest.json", "COMPLETE.json"}
            require(not (names - expected), "EXACT_INVENTORY")
            require(not (expected - names), "MISSING_DECLARED_MEMBER", "INCOMPLETE")
            require(sum(r["size_bytes"] for r in p["logical_files"]) <= MAX_TOTAL, "TOTAL_BUDGET")
            images = {}
            for row, path in zip(p["logical_files"], paths):
                images[path] = _read(fd, path.split("/"), min(MAX_FILE, row["size_bytes"]))[0]
            _core(manifest, images, policy)
            _anchor(manifest, policy)
            return dict(verdict="TEST_PORTABLE_AUTHENTICATED_VERIFIED", reason="SYNTHETIC_TEST_ONLY", snapshot_id=p["snapshot_id"], freshness="HISTORICAL_AUTHENTICITY_ONLY_OFFLINE_LATEST_UNKNOWN", original_path_io=False, production_authenticated=False)
    except SnapshotError as exc:
        return dict(verdict=exc.verdict, reason=exc.reason, production_authenticated=False)
    except (OSError, sqlite3.Error, KeyError, TypeError, RecursionError) as exc:
        return dict(verdict="INVALID", reason="MALFORMED_OR_UNSAFE_INPUT:" + type(exc).__name__, production_authenticated=False)


@dataclass(frozen=True)
class PreparedCapture:
    manifest_bytes: bytes
    images: tuple[tuple[str, bytes], ...]


def finalize_test_capture(prepared: PreparedCapture, *, test_policy: TestPolicy | None = None) -> PreparedCapture:
    """Bind later external admission without changing payload/captured bytes.

    Admission remains a separate operator action. This function never writes
    or enrolls a catalog and never accepts an archive-supplied trust anchor.
    """
    policy = _test_policy(test_policy)
    manifest = parse(prepared.manifest_bytes)
    original_payload = canonical(manifest["payload"])
    _core(manifest, dict(prepared.images), policy)
    require(sha(policy.catalog_bytes) == policy.catalog_pin, "EXTERNAL_CATALOG_PIN")
    entry = parse(policy.catalog_bytes)
    validate(entry, _schema("catalog"))
    auth = manifest["authentication"]
    require(auth["catalog_entry_sha256"] in ("0" * 64, policy.catalog_pin), "CATALOG_REBIND_REFUSED")
    require(auth["catalog_entry_id"] == entry["entry_id"], "CATALOG_ENTRY_REBIND_REFUSED")
    auth["catalog_entry_sha256"] = policy.catalog_pin
    _anchor(manifest, policy)
    require(canonical(manifest["payload"]) == original_payload, "PAYLOAD_REBIND_REFUSED")
    return PreparedCapture(canonical(manifest), prepared.images)


def prepare_test_capture(manifest: dict, fixture_root: Path, *, test_policy: TestPolicy | None = None,
                         held_freeze=None) -> PreparedCapture:
    """Caller supplies a genuine held TEST writer-control context, not a flag.

    It is a trusted adapter boundary, never loaded from the archive. Production
    adapter is absent. Preparation does not write files or admit a catalog.
    """
    policy = _test_policy(test_policy)
    require(callable(held_freeze), "HELD_EXTERNAL_FREEZE_REQUIRED")
    # Copy the caller-owned object now, before hashing/validation.
    mbytes = canonical(manifest)
    m = parse(mbytes)
    with held_freeze() as proof:
        require(proof == (policy.authorization, m["payload"]["capture"]["application_epoch"]), "FREEZE_ADAPTER_PROOF")
        with directory(fixture_root) as fd:
            paths = [logical_path(r["logical_path"]) for r in m["payload"]["logical_files"]]
            require(_inventory(fd) == set(paths), "CAPTURE_EXACT_INVENTORY")
            validate(m, _schema("manifest"))
            require(sum(r["size_bytes"] for r in m["payload"]["logical_files"]) <= MAX_TOTAL, "TOTAL_BUDGET")
            # Detect any physical sidecar, including unlisted/nonempty WAL.
            before = {path: _read(fd, path.split("/"), min(MAX_FILE, row["size_bytes"])) for path, row in zip(paths, m["payload"]["logical_files"])}
            images = {path: pair[0] for path, pair in before.items()}
            _core(m, images, policy)
            for path in paths:
                require(_read(fd, path.split("/"), MAX_FILE) == before[path], "CAPTURE_CHANGED_DURING_FREEZE")
            require(_inventory(fd) == set(paths), "CAPTURE_INVENTORY_CHANGED")
    return PreparedCapture(mbytes, tuple(sorted(images.items())))


def _capture_publication_fault(stage: str) -> None:
    """Private fault-test hook; no action in normal publication."""


def _write_capture_file(directory_fd: int, name: str, data: bytes) -> tuple[int, int]:
    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                  0o600, dir_fd=directory_fd)
    try:
        view = memoryview(data)
        while view:
            written = os.write(out, view)
            require(written > 0, "SHORT_WRITE")
            view = view[written:]
        os.fsync(out)
        identity = os.fstat(out)
        return identity.st_dev, identity.st_ino
    finally:
        os.close(out)


class CapturePublicationOutcome(OSError):
    """Explicit committed outcome, never a claim that publication did not occur.

    A single-link final marker means visibility committed. Durability is separately
    OS_SYNC_CONFIRMED only after directory fsync acknowledgements, never a physical
    power-loss guarantee. Call recover_test_capture with the same prepared bytes
    and pinned TEST policy to validate and synchronize idempotently.
    """
    def __init__(self, root: Path, *, durability: str, committed: bool | None = True):
        self.snapshot_root = Path(root)
        self.committed = committed
        self.durability = durability
        self.status = ("COMMIT_STATE_UNVERIFIED" if committed is None else
                       "COMMITTED_DURABLE" if durability == "OS_SYNC_CONFIRMED"
                       else "COMMITTED_DURABILITY_UNCONFIRMED")
        super().__init__(self.status + ":" + str(root))


def _capture_envelope(prepared, policy):
    m = parse(prepared.manifest_bytes)
    images = dict(prepared.images)
    _core(m, images, policy)
    _anchor(m, policy)
    marker = canonical(dict(format="SPD_SNAPSHOT_COMPLETE", version=VERSION,
                            snapshot_id=m["payload"]["snapshot_id"],
                            payload_domain_sha256=m["authentication"]["payload_sha256"],
                            manifest_bytes_sha256=sha(prepared.manifest_bytes),
                            logical_file_count=len(images)))
    return m, images, marker


def _finish_capture_commit(child, parent, root, *, linked, marker_identity):
    """Linearization is pending-name unlink: final becomes the sole marker link.

    Before that point failure may roll back this invocation's link. Afterwards
    it MUST NOT delete committed evidence or return an unqualified failure.
    """
    committed = False
    durable = False
    try:
        if not linked:
            _capture_publication_fault("before_marker_link")
            os.link(".complete.pending", "COMPLETE.json", src_dir_fd=child,
                    dst_dir_fd=child, follow_symlinks=False)
            linked = True
        _capture_publication_fault("after_marker_link")
        os.fsync(child)
        _capture_publication_fault("after_marker_directory_sync")
        os.unlink(".complete.pending", dir_fd=child)
        committed = True
        _capture_publication_fault("after_marker_temp_unlink")
        os.fsync(child)
        os.fsync(parent)
        durable = True
        _capture_publication_fault("after_final_directory_sync")
    except BaseException as exc:
        # The unlink syscall may succeed before an asynchronous exception is
        # delivered or an observer raises. Inspect owned on-disk state rather
        # than treating the Python assignment as the linearization point.
        if linked and not committed:
            try:
                pending_state = os.stat(".complete.pending", dir_fd=child, follow_symlinks=False)
                if (pending_state.st_dev, pending_state.st_ino) != marker_identity:
                    raise CapturePublicationOutcome(root, durability="UNCONFIRMED", committed=None) from exc
            except FileNotFoundError:
                try:
                    final_state = os.stat("COMPLETE.json", dir_fd=child, follow_symlinks=False)
                    require((final_state.st_dev, final_state.st_ino) == marker_identity and
                            final_state.st_nlink == 1, "PUBLICATION_MARKER_OWNERSHIP_CHANGED")
                except BaseException:
                    raise CapturePublicationOutcome(root, durability="UNCONFIRMED", committed=None) from exc
                committed = True
            except OSError as observation:
                if isinstance(observation, CapturePublicationOutcome):
                    raise
                raise CapturePublicationOutcome(root, durability="UNCONFIRMED", committed=None) from exc
        if committed:
            raise CapturePublicationOutcome(root, durability=(
                "OS_SYNC_CONFIRMED" if durable else "UNCONFIRMED")) from exc
        if linked:
            try:
                current = os.stat("COMPLETE.json", dir_fd=child, follow_symlinks=False)
                require((current.st_dev, current.st_ino) == marker_identity,
                        "PUBLICATION_MARKER_OWNERSHIP_CHANGED")
                os.unlink("COMPLETE.json", dir_fd=child)
                os.fsync(child)
            except BaseException as cleanup:
                raise SnapshotError("PUBLICATION_CLEANUP_FAILED:" + str(cleanup)) from exc
        raise


def publish_test_capture(prepared: PreparedCapture, destination_parent: Path, *, test_policy: TestPolicy | None = None) -> Path:
    """Exclusive new TEST capture. Visibility commit and durability are distinct.

    No-replace link follows all file syncs. Pending unlink linearizes completion;
    successful return follows child/parent directory sync. Postcommit exceptions
    raise CapturePublicationOutcome(committed=True), preserving final evidence.
    An existing snapshot is never adopted here; use explicit validated recovery.
    """
    policy = _test_policy(test_policy)
    m, images, marker = _capture_envelope(prepared, policy)
    snapshot_id = m["payload"]["snapshot_id"]
    root = Path(destination_parent) / snapshot_id
    with directory(destination_parent) as parent:
        # Cooperative publishers/recovery serialize on the owning parent inode.
        # Crash releases flock; no stale lock file or new catalog authority.
        fcntl.flock(parent, fcntl.LOCK_EX)
        os.mkdir(snapshot_id, mode=0o700, dir_fd=parent)
        child = os.open(snapshot_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            for name, data in [*images.items(), ("manifest.json", prepared.manifest_bytes)]:
                current = os.dup(child)
                try:
                    for part in name.split("/")[:-1]:
                        try:
                            os.mkdir(part, mode=0o700, dir_fd=current)
                        except FileExistsError:
                            require(stat.S_ISDIR(os.stat(part, dir_fd=current, follow_symlinks=False).st_mode), "PUBLICATION_PATH")
                        nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                        os.fsync(current)
                        os.close(current)
                        current = nxt
                    _write_capture_file(current, name.split("/")[-1], data)
                    os.fsync(current)
                finally:
                    os.close(current)
            _capture_publication_fault("after_payload")
            marker_identity = _write_capture_file(child, ".complete.pending", marker)
            _capture_publication_fault("after_marker_file_sync")
            os.fsync(child)
            os.fsync(parent)
            _finish_capture_commit(child, parent, root, linked=False,
                                   marker_identity=marker_identity)
        finally:
            os.close(child)
    return root


def _recovery_marker(child, name, expected, *, sync_identity=None):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=child)
    try:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink in (1, 2) and
                before.st_size == len(expected), "RECOVERY_MARKER_SHAPE")
        chunks = []
        remaining = len(expected)
        while remaining:
            chunk = os.read(fd, remaining)
            require(bool(chunk), "RECOVERY_MARKER_TRUNCATED")
            chunks.append(chunk)
            remaining -= len(chunk)
        require(not os.read(fd, 1) and b"".join(chunks) == expected and
                _identity(before) == _identity(os.fstat(fd)), "RECOVERY_MARKER_CHANGED")
        if sync_identity is not None:
            require((before.st_dev, before.st_ino) == sync_identity,
                    "RECOVERY_MARKER_OWNERSHIP_CHANGED")
            os.fsync(fd)
            current = os.stat(name, dir_fd=child, follow_symlinks=False)
            require(_identity(before) == _identity(os.fstat(fd)) and
                    _identity(before) == _identity(current),
                    "RECOVERY_MARKER_OWNERSHIP_CHANGED")
        return before
    finally:
        os.close(fd)


def recover_test_capture(prepared: PreparedCapture, destination_parent: Path, *, test_policy: TestPolicy | None = None) -> Path:
    """Idempotent recovery of exact prepared TEST bytes, never a trust upgrade.

    Only a fully prepared marker or committed capture can recover. Missing/partial
    data, extra files, foreign links, altered manifest/catalog/bytes refuse before
    mutation. No catalog writes, payload repair, existing-identity rebinding or
    production authority. Same parent directory flock serializes with publisher.
    """
    policy = _test_policy(test_policy)
    m, images, marker = _capture_envelope(prepared, policy)
    root = Path(destination_parent) / m["payload"]["snapshot_id"]
    with directory(destination_parent) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        child = os.open(m["payload"]["snapshot_id"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            def present(name):
                try: return os.stat(name, dir_fd=child, follow_symlinks=False)
                except FileNotFoundError: return None
            pending, final = present(".complete.pending"), present("COMPLETE.json")
            require(pending is not None or final is not None, "RECOVERY_NO_COMPLETE_MARKER")
            marker_id = None
            if pending is not None:
                pending = _recovery_marker(child, ".complete.pending", marker)
                marker_id = (pending.st_dev, pending.st_ino)
                require(pending.st_nlink == (2 if final is not None else 1), "RECOVERY_MARKER_LINK_COUNT")
                if final is not None:
                    final = _recovery_marker(child, "COMPLETE.json", marker)
                    require((final.st_dev, final.st_ino) == marker_id and final.st_nlink == 2,
                            "RECOVERY_FOREIGN_FINAL_MARKER")
            else:
                final = _recovery_marker(child, "COMPLETE.json", marker)
                require(final.st_nlink == 1, "RECOVERY_MARKER_LINK_COUNT")
            expected = set(images) | {"manifest.json"}
            if pending is not None: expected.add(".complete.pending")
            if final is not None: expected.add("COMPLETE.json")
            require(_inventory(child, _recovery_marker_identity=marker_id) == expected,
                    "RECOVERY_EXACT_INVENTORY")
            for name, data in [*images.items(), ("manifest.json", prepared.manifest_bytes)]:
                require(_read(child, name.split("/"), len(data))[0] == data,
                        "RECOVERY_PREPARED_BYTES_DIFFER")
            try:
                # Re-sync validated images as well as directory entries. A
                # recovered visible commit must never lose its explicit state
                # merely because a payload fsync fails during re-acknowledgement.
                for name, data in [*images.items(), ("manifest.json", prepared.manifest_bytes)]:
                    require(_read(child, name.split("/"), len(data), _sync=True)[0] == data,
                            "RECOVERY_PREPARED_BYTES_DIFFER")
                # Directory sync cannot acknowledge the marker's file bytes.
                # Reopen and validate the exact previously observed inode, then
                # sync that descriptor before committing or acknowledging it.
                marker_state = pending if pending is not None else final
                _recovery_marker(child, ".complete.pending" if pending is not None
                                 else "COMPLETE.json", marker,
                                 sync_identity=(marker_state.st_dev, marker_state.st_ino))
            except BaseException as exc:
                if pending is None:
                    raise CapturePublicationOutcome(root, durability="UNCONFIRMED") from exc
                raise
            if pending is not None:
                _finish_capture_commit(child, parent, root, linked=final is not None,
                                       marker_identity=marker_id)
            else:
                # Visibility already committed: failure reports committed state,
                # never attempts to roll back or overwrite surviving evidence.
                try:
                    os.fsync(child)
                    os.fsync(parent)
                except BaseException as exc:
                    raise CapturePublicationOutcome(root, durability="UNCONFIRMED") from exc
        finally:
            os.close(child)
    return root


def diagnose_copy(root: Path) -> dict:
    """Explicit Tier C byte observations, no original-authenticity claim."""
    try:
        with directory(root) as fd:
            names = sorted(_inventory(fd))
            require(len(names) <= MAX_FILES, "INVENTORY_BUDGET")
            rows = []
            total = 0
            for name in names:
                data = _read(fd, name.split("/"), MAX_FILE)[0]
                total += len(data)
                require(total <= MAX_TOTAL, "TOTAL_BUDGET")
                rows.append(dict(path=name, size=len(data), sha256=sha(data)))
        return dict(verdict="COPY_DIAGNOSTIC_ONLY", observations=rows, original_authenticity="UNKNOWN", scientific_completeness="NOT_VERIFIED", original_path_io=False)
    except (SnapshotError, OSError) as exc:
        return dict(verdict="INVALID", reason=str(exc))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Explicit portable copy diagnostics; production Tier B is blocked pending owner configuration.")
    parser.add_argument("operation", choices=("diagnose", "verify"))
    parser.add_argument("root", type=Path)
    args = parser.parse_args(argv)
    result = diagnose_copy(args.root) if args.operation == "diagnose" else verify_portable_snapshot(args.root)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["verdict"] == "COPY_DIAGNOSTIC_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())

