"""SQLite-backed immutable export snapshots and crash recovery.

The database stores integrity evidence, not a cryptographic trust anchor. An
attacker who can rewrite the database and all hashes can create a self-consistent
forgery; external backups/manifests are needed to detect that class of attack.
"""
from __future__ import annotations

from base64 import b64decode, b64encode
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid

from . import __version__
from .snapshot_validation import validate_snapshot
from .exporting import (OWNERSHIP_FILE, OWNERSHIP_SCHEMA, canonical_json,
                        export_bundle, export_snapshot_bundle,
                        verify_snapshot_bundle)
from .fasta import parse_records, reconstruct_pairs, sha256, target_runs
from .models import (ContractError, ExportPlan, LayoutPlan, NamingPolicy,
                     PlacementPolicy, SourceInstance, SourceOptions,
                     WellAssignment, LEGACY_PLACEMENT_ALGORITHM,
                     INPUT_ORDER_PLACEMENT_ALGORITHM)

SCHEMA_VERSION = 2
SNAPSHOT_SCHEMA = "PPLD_HISTORY_SNAPSHOT_V2"
LEGACY_SNAPSHOT_SCHEMA = "PPLD_HISTORY_SNAPSHOT_V1"
ALGORITHM_VERSION = INPUT_ORDER_PLACEMENT_ALGORITHM
STATES = {"PREPARING", "PUBLISHED_PENDING_VERIFICATION", "COMPLETED", "FAILED", "RECOVERY_REQUIRED"}
PLATE_RE = re.compile(r"Plate_(\d{2,})$")
WELL_RE = re.compile(r"([A-H])(1[0-2]|[1-9])$")
PREPARATION_SCHEMA = "PPLD_EXPORT_EVENT_PREPARATION_V1"
EVENT_RECORD_SCHEMA = "PPLD_EXPORT_EVENT_RECORD_V1"
RESERVATION_SCHEMA = "PPLD_EXPORT_DESTINATION_RESERVATION_V1"
REQUIRED_V1_TABLES = ("layouts", "exports", "history_sources", "history_targets", "history_assignments")
REQUIRED_V2_TABLES = REQUIRED_V1_TABLES + ("history_audit",)


class HistorySchemaError(ContractError):
    """Structured fail-closed rejection of an existing history database."""

    def __init__(self, code, object_name, expected, actual):
        self.code = str(code)
        self.object_name = str(object_name)
        self.expected = _bounded_diagnostic(expected)
        self.actual = _bounded_diagnostic(actual)
        super().__init__(
            f"History database rejected [{self.code}] {self.object_name}: "
            f"expected {self.expected}; observed {self.actual}")


def _bounded_diagnostic(value):
    text = str(value).replace("\n", " ").replace("\r", " ")
    return text if len(text) <= 240 else text[:237] + "..."


def _file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _quote_identifier(value):
    return '"' + str(value).replace('"', '""') + '"'


def _execute_script_transactional(con, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            if statement.strip():
                con.execute(statement)
            statement = ""
    if statement.strip():
        raise ContractError("Incomplete internal schema migration statement")


def _sql_tokens(value):
    value = re.sub(r"/\*.*?\*/|--[^\n]*", " ", value or "", flags=re.DOTALL)
    pattern = re.compile(
        r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`|\[[^]]*\]|"
        r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|<=|>=|<>|!=|==|[-+*/%<>=(),.]"
    )
    tokens = []
    for token in pattern.findall(value):
        if token.startswith("'"):
            tokens.append(token)
        elif token[:1] in {'"', "`", "["}:
            tokens.append(token[1:-1].lower())
        else:
            tokens.append(token.lower())
    return tuple(tokens)


def _check_expressions(sql):
    expressions = []
    for match in re.finditer(r"\bCHECK\s*\(", sql or "", re.IGNORECASE):
        start = match.end()
        depth, quote, index = 1, None, start
        while index < len(sql) and depth:
            char = sql[index]
            if quote:
                if char == quote:
                    if index + 1 < len(sql) and sql[index + 1] == quote:
                        index += 1
                    else:
                        quote = None
            elif char in {"'", '"', "`"}:
                quote = char
            elif char == "[":
                quote = "]"
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            index += 1
        if depth:
            raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CHECK", "balanced expression", "unbalanced expression")
        expressions.append(_sql_tokens(sql[start:index - 1]))
    return tuple(sorted(expressions))


def _ddl_tokens(value):
    """Tokenize the limited CREATE TABLE grammar used by schema v1."""
    value = value or ""
    tokens = []
    index = 0
    while index < len(value):
        if value[index].isspace():
            index += 1
            continue
        if value.startswith("--", index):
            newline = value.find("\n", index + 2)
            index = len(value) if newline < 0 else newline + 1
            continue
        if value.startswith("/*", index):
            end = value.find("*/", index + 2)
            if end < 0:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "closed comment", "unclosed comment")
            index = end + 2
            continue
        char = value[index]
        if char in {'"', "`", "'"}:
            end = index + 1
            content = []
            while end < len(value):
                if value[end] == char:
                    if end + 1 < len(value) and value[end + 1] == char:
                        content.append(char)
                        end += 2
                        continue
                    break
                content.append(value[end])
                end += 1
            if end >= len(value):
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "closed quote", "unclosed quote")
            tokens.append("'" + "".join(content) + "'" if char == "'" else "".join(content).lower())
            index = end + 1
            continue
        if char == "[":
            end = value.find("]", index + 1)
            if end < 0:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "closed identifier", "unclosed identifier")
            tokens.append(value[index + 1:end].lower())
            index = end + 1
            continue
        match = re.match(r"[A-Za-z_][A-Za-z0-9_$]*|\d+(?:\.\d+)?|<=|>=|<>|!=|==|[-+*/%<>=(),.]", value[index:])
        if not match:
            raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "recognized SQLite token", value[index:index + 16])
        token = match.group(0)
        tokens.append(token.lower())
        index += len(token)
    return tuple(tokens)


def _parenthesized(tokens, start):
    if start >= len(tokens) or tokens[start] != "(":
        raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "parenthesized column list", tokens[start:start + 4])
    values, index = [], start + 1
    expect_identifier = True
    while index < len(tokens):
        token = tokens[index]
        if token == ")":
            if expect_identifier or not values:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "non-empty column list", values)
            return tuple(values), index + 1
        if expect_identifier:
            if token in {"(", ",", "."} or token.startswith("'"):
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "column identifier", token)
            values.append(token)
        elif token != ",":
            raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "comma or closing parenthesis", token)
        expect_identifier = not expect_identifier
        index += 1
    raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "closed column list", "unclosed list")


def _foreign_key_options(tokens):
    on_update, on_delete, match = "no action", "no action", "none"
    deferrable, initially = "not deferrable", "immediate"
    seen = set()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "on":
            if index + 2 >= len(tokens) or tokens[index + 1] not in {"update", "delete"}:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "ON UPDATE or ON DELETE", tokens[index:index + 4])
            kind = tokens[index + 1]
            if kind in seen:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "single ON clause", kind)
            seen.add(kind)
            action = tokens[index + 2]
            consumed = 3
            if action in {"set", "no"}:
                if index + 3 >= len(tokens):
                    raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "complete action", tokens[index:])
                action += " " + tokens[index + 3]
                consumed = 4
            if action not in {"set null", "set default", "cascade", "restrict", "no action"}:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "valid referential action", action)
            if kind == "update":
                on_update = action
            else:
                on_delete = action
            index += consumed
            continue
        if token == "match":
            if "match" in seen or index + 1 >= len(tokens):
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "single MATCH name", tokens[index:])
            seen.add("match")
            match = tokens[index + 1]
            index += 2
            continue
        if token == "not" and index + 1 < len(tokens) and tokens[index + 1] == "deferrable":
            if "deferrable" in seen:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "single deferrability clause", tokens[index:])
            seen.add("deferrable")
            deferrable = "not deferrable"
            index += 2
            continue
        if token == "deferrable":
            if "deferrable" in seen:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "single deferrability clause", tokens[index:])
            seen.add("deferrable")
            deferrable = "deferrable"
            index += 1
            continue
        if token == "initially":
            if "initially" in seen or index + 1 >= len(tokens) or tokens[index + 1] not in {"deferred", "immediate"}:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "INITIALLY DEFERRED or IMMEDIATE", tokens[index:])
            seen.add("initially")
            initially = tokens[index + 1]
            index += 2
            continue
        raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "recognized FK option", token)
    return on_update, on_delete, match, deferrable, initially


def _foreign_key_ddl_signature(sql):
    tokens = _ddl_tokens(sql)
    try:
        outer = tokens.index("(")
    except ValueError as exc:
        raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "column definitions", "missing") from exc
    definitions, current, depth = [], [], 0
    for token in tokens[outer + 1:]:
        if token == "(":
            depth += 1
        elif token == ")":
            if depth == 0:
                if current:
                    definitions.append(tuple(current))
                break
            depth -= 1
        if token == "," and depth == 0:
            definitions.append(tuple(current))
            current = []
        else:
            current.append(token)
    else:
        raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "balanced definitions", "unclosed table")

    result = []
    for definition in definitions:
        if not definition:
            raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "CREATE TABLE", "non-empty definition", "empty definition")
        start = 2 if len(definition) >= 2 and definition[0] == "constraint" else 0
        if definition[start:start + 2] == ("foreign", "key"):
            local, cursor = _parenthesized(definition, start + 2)
            if cursor >= len(definition) or definition[cursor] != "references":
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "REFERENCES clause", definition[cursor:])
        else:
            positions = [i for i, token in enumerate(definition) if token == "references"]
            if not positions:
                continue
            if len(positions) != 1 or start != 0:
                raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "one unambiguous REFERENCES clause", definition)
            local, cursor = (definition[0],), positions[0]
        if cursor + 1 >= len(definition):
            raise HistorySchemaError("MALFORMED_SCHEMA_SQL", "FOREIGN KEY", "referenced table", definition[cursor:])
        referenced_table = definition[cursor + 1]
        cursor += 2
        referenced_columns = ()
        if cursor < len(definition) and definition[cursor] == "(":
            referenced_columns, cursor = _parenthesized(definition, cursor)
        options = _foreign_key_options(definition[cursor:])
        result.append((local, referenced_table, referenced_columns) + options)
    return tuple(sorted(result))


def _table_signature(con, table):
    quoted = _quote_identifier(table)
    columns = tuple(
        (row[1], (row[2] or "").upper(), row[3], row[4], row[5], row[6])
        for row in con.execute(f"PRAGMA table_xinfo({quoted})"))
    foreign_keys = tuple(sorted(
        (row[2], row[3], row[4], row[5], row[6], row[7], row[1])
        for row in con.execute(f"PRAGMA foreign_key_list({quoted})")))
    constraints = []
    named_indexes = {}
    for row in con.execute(f"PRAGMA index_list({quoted})"):
        name, unique, origin, partial = row[1], row[2], row[3], row[4]
        index_columns = tuple((item[1], item[2], bool(item[3]), (item[4] or "").upper())
                              for item in con.execute(
            f"PRAGMA index_xinfo({_quote_identifier(name)})") if item[5])
        value = (bool(unique), bool(partial), index_columns)
        if origin in {"pk", "u"}:
            constraints.append((origin, value))
        elif origin == "c":
            named_indexes[name] = value
    sql_row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    table_sql = sql_row[0] if sql_row else ""
    return {
        "columns": columns,
        "foreign_keys": foreign_keys,
        "constraints": tuple(sorted(constraints)),
        "foreign_key_ddl": _foreign_key_ddl_signature(table_sql),
        "checks": _check_expressions(table_sql),
        "indexes": named_indexes,
    }


def _schema_signature(con, required_tables=REQUIRED_V1_TABLES):
    objects = {(row[0], row[1]): row[2] for row in con.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    tables = {name: _table_signature(con, name) for name in required_tables
              if ("table", name) in objects}
    triggers = {name: _sql_tokens(sql) for (kind, name), sql in objects.items() if kind == "trigger"}
    return objects, tables, triggers


_EXPECTED_V1_SIGNATURE = None
_EXPECTED_V2_SIGNATURE = None


def _expected_v1_signature():
    global _EXPECTED_V1_SIGNATURE
    if _EXPECTED_V1_SIGNATURE is None:
        reference = sqlite3.connect(":memory:")
        try:
            reference.execute("PRAGMA foreign_keys=ON")
            reference.executescript(_SCHEMA_V1)
            _EXPECTED_V1_SIGNATURE = _schema_signature(reference)
        finally:
            reference.close()
    return _EXPECTED_V1_SIGNATURE


def _expected_v2_signature():
    global _EXPECTED_V2_SIGNATURE
    if _EXPECTED_V2_SIGNATURE is None:
        reference = sqlite3.connect(":memory:")
        try:
            reference.execute("PRAGMA foreign_keys=ON")
            reference.executescript(_SCHEMA_V2)
            _EXPECTED_V2_SIGNATURE = _schema_signature(reference, REQUIRED_V2_TABLES)
        finally:
            reference.close()
    return _EXPECTED_V2_SIGNATURE


def _canonical_destination(value):
    path = Path(value).expanduser().absolute()
    if path.name in {"", ".", ".."}:
        raise ContractError("Export destination must name a new directory")
    try:
        parent = path.parent.resolve(strict=True)
    except OSError as exc:
        raise ContractError("Output parent directory does not exist") from exc
    if not parent.is_dir():
        raise ContractError("Output parent directory does not exist")
    return parent / path.name


def _reservation_path(destination):
    return destination.parent / ("." + destination.name + ".ppld-lock")


def _read_json_object(path, label):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise ContractError(f"{label} must be a plain file")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ContractError(f"{label} must contain a JSON object")
        return value
    except (OSError, ValueError, TypeError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError(f"{label} is invalid: {exc}") from exc


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def default_history_path():
    override = os.environ.get("PPLD_HISTORY_DB")
    if override:
        return Path(override).expanduser().absolute()
    return Path.home() / "Library/Application Support/Probe Plate Layout Designer/history.sqlite3"


def _record_payload(record):
    return {"ordinal": record.ordinal, "original_header": record.original_header,
            "sequence": record.sequence, "target": record.target,
            "candidate": record.candidate, "side": record.side,
            "fields": [list(item) for item in record.fields]}


def snapshot_payload(layout: LayoutPlan):
    return {
        "schema": SNAPSHOT_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "application_version": __version__,
        "algorithm_version": layout.algorithm_version,
        "policy": asdict(layout.policy),
        "naming": asdict(layout.naming),
        "overrides": [asdict(item) for item in layout.overrides],
        "sources": [{
            "instance_id": source.instance_id,
            "path": source.path,
            "filename": Path(source.path).name,
            "sha256": source.sha256,
            "raw_base64": b64encode(source.raw_bytes).decode("ascii"),
            "sidecar_base64": b64encode(source.sidecar_bytes).decode("ascii") if source.sidecar_bytes is not None else None,
            "header_contract": source.header_contract,
            "records": [_record_payload(record) for record in source.records],
        } for source in layout.sources],
        "assignments": [asdict(item) for item in layout.assignments],
    }


def snapshot_hash(payload):
    return sha256(canonical_json(payload).encode("utf-8"))


def _layout_from_payload(payload):
    if (not isinstance(payload, dict) or
            (payload.get("schema"), payload.get("schema_version")) not in {
                (LEGACY_SNAPSHOT_SCHEMA, 1), (SNAPSHOT_SCHEMA, 2)}):
        raise ContractError("Unsupported history snapshot schema")
    sources = []
    for source_index, item in enumerate(payload.get("sources", [])):
        try:
            raw = b64decode(item["raw_base64"], validate=True)
            sidecar = b64decode(item["sidecar_base64"], validate=True) if item.get("sidecar_base64") is not None else None
            if sha256(raw) != item["sha256"]:
                raise ContractError("Stored source bytes differ from source SHA256")
            parsed = parse_records(raw, item.get("header_contract"))
            if [_record_payload(record) for record in parsed] != item["records"]:
                raise ContractError("Stored source records differ from immutable FASTA bytes")
            pairs = reconstruct_pairs(parsed)
            sources.append(SourceInstance(item["instance_id"], item["path"], item["sha256"],
                                          (-1, source_index + 1), (-1, source_index + 1, len(raw)),
                                          raw, sidecar, item.get("header_contract"), parsed, pairs, target_runs(pairs)))
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, ContractError):
                raise
            raise ContractError("Malformed history source snapshot") from exc
    try:
        overrides = tuple(SourceOptions(x["source_id"], x.get("spanning"), NamingPolicy(**x["naming"]) if x.get("naming") else None)
                          for x in payload.get("overrides", []))
        assignments = tuple(WellAssignment(**item) for item in payload.get("assignments", []))
        algorithm = payload.get("algorithm_version")
        if algorithm not in {LEGACY_PLACEMENT_ALGORITHM, INPUT_ORDER_PLACEMENT_ALGORITHM}:
            raise ContractError("Unsupported history placement algorithm")
        layout = LayoutPlan(tuple(sources), PlacementPolicy(**payload["policy"]), NamingPolicy(**payload["naming"]), overrides, assignments, algorithm)
    except (KeyError, TypeError, ValueError) as exc:
        raise ContractError("Malformed history layout snapshot") from exc
    _validate_layout_snapshot(layout)
    return layout


def _validate_layout_snapshot(layout):
    validate_snapshot(layout)
    if not layout.sources or not layout.assignments:
        raise ContractError("Completed history requires sources and assignments")
    records = {(s.instance_id, r.ordinal): r for s in layout.sources for r in s.records}
    if len(records) != sum(len(s.records) for s in layout.sources):
        raise ContractError("Duplicate source/record identity in history")
    wells, arms = set(), set()
    for assignment in layout.assignments:
        if not PLATE_RE.fullmatch(assignment.plate) or not WELL_RE.fullmatch(assignment.well):
            raise ContractError("Invalid historical plate/well geometry")
        if (assignment.plate, assignment.well) in wells:
            raise ContractError("Duplicate historical plate/well")
        wells.add((assignment.plate, assignment.well))
        if (assignment.source_id, assignment.candidate, assignment.side) in arms:
            raise ContractError("Duplicate historical pair arm")
        arms.add((assignment.source_id, assignment.candidate, assignment.side))
        record = records.get((assignment.source_id, assignment.record_ordinal))
        if record is None or (record.target, record.candidate, record.side, record.original_name, record.sequence) != (
                assignment.target, assignment.candidate, assignment.side, assignment.original_name, assignment.sequence):
            raise ContractError("Historical assignment differs from complete source record identity")
    if set(records) != {(a.source_id, a.record_ordinal) for a in layout.assignments}:
        raise ContractError("Historical assignment count differs from source records")
    sides = {}
    for a in layout.assignments:
        sides.setdefault((a.source_id, a.candidate), set()).add(a.side)
    if any(value != {"P1", "P2"} for value in sides.values()):
        raise ContractError("Incomplete historical probe pair")


class HistoryStore:
    def __init__(self, path=None):
        self.path = Path(path or default_history_path()).expanduser().absolute()
        self._admitted_database_identity = None
        self.migration_backup = None
        try:
            self._migrate()
        except (HistorySchemaError, ContractError):
            raise
        except (OSError, sqlite3.Error) as exc:
            raise ContractError(f"History database unavailable: {self.path}: {exc}") from exc

    def _open_connection(self, *, readonly=False):
        try:
            mode = "ro" if readonly else "rw"
            connection = sqlite3.connect(f"file:{self.path}?mode={mode}", uri=True, timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
                connection.close()
                raise ContractError("History database foreign-key enforcement is unavailable")
            return connection
        except sqlite3.Error as exc:
            raise ContractError(f"History database open failed: {exc}") from exc

    def _database_file_identity(self):
        try:
            info = self.path.lstat()
            if self.path.is_symlink() or not stat.S_ISREG(info.st_mode):
                raise HistorySchemaError("UNSAFE_DATABASE_PATH", self.path.name, "plain regular file", "symlink or non-regular file")
            return info.st_dev, info.st_ino
        except HistorySchemaError:
            raise
        except OSError as exc:
            raise HistorySchemaError("DATABASE_MISSING", "database", "admitted regular file", type(exc).__name__) from exc

    def _assert_admitted_database(self):
        actual = self._database_file_identity()
        if self._admitted_database_identity is None or actual != self._admitted_database_identity:
            raise HistorySchemaError("DATABASE_REPLACED", "database identity",
                                     self._admitted_database_identity, actual)
        return actual

    def _connect(self, *, readonly=False):
        connection = None
        try:
            self._assert_admitted_database()
            connection = self._open_connection(readonly=readonly)
            self._assert_admitted_database()
            self._validate_v2_connection(connection)
            self._assert_admitted_database()
            if not readonly:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")
            return connection
        except (HistorySchemaError, ContractError):
            if connection is not None:
                connection.close()
            raise
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise HistorySchemaError("LIVE_DATABASE_INVALID", "database", "validated schema v1 connection",
                                     f"{type(exc).__name__}: {exc}") from exc

    def _migrate(self):
        if self.path.exists() or self.path.is_symlink():
            version, identity = self._validate_existing_database()
            admitted_identity = identity[self.path.name][:2]
            if self._database_file_identity() != admitted_identity:
                raise HistorySchemaError("DATABASE_REPLACED", "database identity",
                                         admitted_identity, self._database_file_identity())
            if version == 1:
                self._migrate_v1_to_v2()
                version, identity = self._validate_existing_database()
            if version != SCHEMA_VERSION:
                raise HistorySchemaError("UNSUPPORTED_SCHEMA_VERSION", "user_version", SCHEMA_VERSION, version)
            self._admitted_database_identity = identity[self.path.name][:2]
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError as exc:
            raise HistorySchemaError("DATABASE_RACE", "database", "absent path", "path appeared during initialization") from exc
        os.close(descriptor)
        con = self._open_connection()
        try:
            con.executescript(_SCHEMA_V2)
            con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            con.commit()
        finally:
            con.close()
        version, identity = self._validate_existing_database()
        if version != SCHEMA_VERSION:
            raise HistorySchemaError("UNSUPPORTED_SCHEMA_VERSION", "user_version", SCHEMA_VERSION, version)
        self._admitted_database_identity = identity[self.path.name][:2]

    def _migrate_v1_to_v2(self):
        backup = self.path.with_name(
            self.path.name + ".pre-v2-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") +
            "-" + uuid.uuid4().hex[:8] + ".sqlite3")
        source = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)
        source.row_factory = sqlite3.Row
        source.execute("PRAGMA foreign_keys=ON")
        temporary = backup.with_name("." + backup.name + ".tmp")
        try:
            self._validate_v1_connection(source)
            for row in source.execute("SELECT layout_id FROM layouts ORDER BY rowid"):
                self._verified_layout(source, row[0])
            target = sqlite3.connect(temporary)
            try:
                source.backup(target)
                target.commit()
                self._validate_v1_connection(target)
            finally:
                target.close()
            os.replace(temporary, backup)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        finally:
            source.close()
        self.migration_backup = backup
        con = sqlite3.connect(f"file:{self.path}?mode=rw", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            self._validate_v1_connection(con)
            con.execute("BEGIN IMMEDIATE")
            try:
                for name in (
                    "immutable_completed_export_update", "immutable_completed_export_delete",
                    "immutable_layout_update", "immutable_layout_delete",
                    "immutable_source_update", "immutable_source_delete",
                    "immutable_target_update", "immutable_target_delete",
                    "immutable_assignment_update", "immutable_assignment_delete"):
                    con.execute("DROP TRIGGER " + _quote_identifier(name))
                con.execute("ALTER TABLE layouts ADD COLUMN parent_layout_id TEXT REFERENCES layouts(layout_id) DEFERRABLE INITIALLY DEFERRED")
                con.execute("ALTER TABLE layouts ADD COLUMN saved_at TEXT")
                con.execute("ALTER TABLE layouts ADD COLUMN visible INTEGER NOT NULL DEFAULT 0 CHECK(visible IN (0,1))")
                con.execute("ALTER TABLE layouts ADD COLUMN origin TEXT NOT NULL DEFAULT 'EXPORT' CHECK(origin IN ('EXPLICIT','EXPORT','MIGRATED'))")
                con.execute("ALTER TABLE layouts ADD COLUMN deleted_at TEXT")
                con.execute("ALTER TABLE layouts ADD COLUMN deleted_reason TEXT")
                con.execute("ALTER TABLE layouts ADD COLUMN restored_at TEXT")
                con.execute("UPDATE layouts SET saved_at=created_at, origin='MIGRATED', visible=CASE WHEN EXISTS(SELECT 1 FROM exports e WHERE e.layout_id=layouts.layout_id AND e.state='COMPLETED') THEN 1 ELSE 0 END")
                con.execute("ALTER TABLE exports ADD COLUMN deleted_at TEXT")
                con.execute("ALTER TABLE exports ADD COLUMN deleted_reason TEXT")
                con.execute("ALTER TABLE exports ADD COLUMN restored_at TEXT")
                _execute_script_transactional(con, _SCHEMA_V2_ADDITIONS)
                con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                self._audit(con, "DATABASE", str(self.path), "MIGRATE",
                            {"from_version": 1, "to_version": 2, "backup": str(backup)})
                self._validate_v2_connection(con)
                con.commit()
            except Exception:
                con.rollback()
                raise
        finally:
            con.close()

    def _source_identity(self):
        identity = {}
        for candidate in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")):
            if not candidate.exists() and not candidate.is_symlink():
                continue
            try:
                info = candidate.lstat()
                if candidate.is_symlink() or not stat.S_ISREG(info.st_mode):
                    raise HistorySchemaError("UNSAFE_DATABASE_PATH", candidate.name, "plain regular file", "symlink or non-regular file")
                digest = _file_sha256(candidate)
            except HistorySchemaError:
                raise
            except OSError as exc:
                raise HistorySchemaError("DATABASE_UNREADABLE", candidate.name, "readable file", type(exc).__name__) from exc
            identity[candidate.name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, digest)
        if self.path.name not in identity:
            raise HistorySchemaError("DATABASE_MISSING", "database", "existing regular file", "missing")
        return identity

    def _validate_existing_database(self):
        before = self._source_identity()
        try:
            with tempfile.TemporaryDirectory(prefix="ppld-history-admission-") as temporary:
                copy = Path(temporary) / self.path.name
                for suffix in ("", "-wal", "-shm"):
                    source = Path(str(self.path) + suffix)
                    if source.exists():
                        shutil.copyfile(source, Path(str(copy) + suffix))
                after_copy = self._source_identity()
                if after_copy != before:
                    raise HistorySchemaError("DATABASE_CHANGED", "database files", "stable during admission", "changed while copied")
                con = sqlite3.connect(f"file:{copy}?mode=rw", uri=True, timeout=5)
                try:
                    version = con.execute("PRAGMA user_version").fetchone()[0]
                finally:
                    con.close()
                if version == 1:
                    self._validate_v1_copy(copy)
                elif version == SCHEMA_VERSION:
                    self._validate_v2_copy(copy)
                else:
                    code = "EXISTING_UNINITIALIZED" if version == 0 else "UNSUPPORTED_SCHEMA_VERSION"
                    raise HistorySchemaError(code, "user_version", f"1 or {SCHEMA_VERSION}", version)
                after_validation = self._source_identity()
                if after_validation != before:
                    raise HistorySchemaError("DATABASE_CHANGED", "database files", "unchanged during admission", "changed while validated")
                return version, before
        except HistorySchemaError:
            raise
        except (OSError, sqlite3.Error) as exc:
            raise HistorySchemaError("MALFORMED_SQLITE", "database", "readable SQLite schema v1", f"{type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _validate_v1_copy(path):
        try:
            con = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA foreign_keys=ON")
            try:
                HistoryStore._validate_v1_connection(con)
            finally:
                con.close()
        except HistorySchemaError:
            raise
        except sqlite3.Error as exc:
            raise HistorySchemaError("MALFORMED_SQLITE", "database", "valid SQLite schema v1", f"{type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _validate_v2_copy(path):
        try:
            con = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA foreign_keys=ON")
            try:
                HistoryStore._validate_v2_connection(con)
            finally:
                con.close()
        except HistorySchemaError:
            raise
        except sqlite3.Error as exc:
            raise HistorySchemaError("MALFORMED_SQLITE", "database", "valid SQLite schema v2", f"{type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _validate_v1_connection(con):
        try:
            quick = tuple(row[0] for row in con.execute("PRAGMA quick_check"))
            if quick != ("ok",):
                raise HistorySchemaError("QUICK_CHECK_FAILED", "database", "ok", quick[:3])
            integrity = tuple(row[0] for row in con.execute("PRAGMA integrity_check"))
            if integrity != ("ok",):
                raise HistorySchemaError("INTEGRITY_CHECK_FAILED", "database", "ok", integrity[:3])
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version != 1:
                code = "EXISTING_UNINITIALIZED" if version == 0 else "UNSUPPORTED_SCHEMA_VERSION"
                raise HistorySchemaError(code, "user_version", 1, version)
            actual_objects, actual_tables, actual_triggers = _schema_signature(con)
            expected_objects, expected_tables, expected_triggers = _expected_v1_signature()
            for table in REQUIRED_V1_TABLES:
                if ("table", table) not in actual_objects:
                    raise HistorySchemaError("MISSING_TABLE", table, "required table", "missing")
                expected, actual = expected_tables[table], actual_tables[table]
                for key, code in (("columns", "COLUMN_MISMATCH"),
                                  ("foreign_keys", "FOREIGN_KEY_MISMATCH"),
                                  ("foreign_key_ddl", "FOREIGN_KEY_MISMATCH"),
                                  ("constraints", "CONSTRAINT_MISMATCH"),
                                  ("checks", "CHECK_MISMATCH")):
                    if actual[key] != expected[key]:
                        raise HistorySchemaError(code, table, expected[key], actual[key])
                for name, signature in expected["indexes"].items():
                    if actual["indexes"].get(name) != signature:
                        raise HistorySchemaError(
                            "INDEX_MISMATCH", name, signature,
                            actual["indexes"].get(name, "missing"))
            for name, signature in expected_triggers.items():
                if actual_triggers.get(name) != signature:
                    raise HistorySchemaError(
                        "TRIGGER_MISMATCH", name, "authoritative v1 trigger",
                        "missing" if name not in actual_triggers else "altered")
            violations = tuple(tuple(row) for row in con.execute("PRAGMA foreign_key_check"))
            if violations:
                raise HistorySchemaError("FOREIGN_KEY_VIOLATION", violations[0][0], "no violations", violations[:3])
        except HistorySchemaError:
            raise
        except sqlite3.Error as exc:
            raise HistorySchemaError("MALFORMED_SQLITE", "database", "valid SQLite schema v1", f"{type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _validate_v2_connection(con):
        try:
            quick = tuple(row[0] for row in con.execute("PRAGMA quick_check"))
            if quick != ("ok",):
                raise HistorySchemaError("QUICK_CHECK_FAILED", "database", "ok", quick[:3])
            integrity = tuple(row[0] for row in con.execute("PRAGMA integrity_check"))
            if integrity != ("ok",):
                raise HistorySchemaError("INTEGRITY_CHECK_FAILED", "database", "ok", integrity[:3])
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                code = "EXISTING_UNINITIALIZED" if version == 0 else "UNSUPPORTED_SCHEMA_VERSION"
                raise HistorySchemaError(code, "user_version", SCHEMA_VERSION, version)
            actual_objects, actual_tables, actual_triggers = _schema_signature(con, REQUIRED_V2_TABLES)
            expected_objects, expected_tables, expected_triggers = _expected_v2_signature()
            for table in REQUIRED_V2_TABLES:
                if ("table", table) not in actual_objects:
                    raise HistorySchemaError("MISSING_TABLE", table, "required table", "missing")
                expected, actual = expected_tables[table], actual_tables[table]
                for key, code in (("columns", "COLUMN_MISMATCH"),
                                  ("foreign_keys", "FOREIGN_KEY_MISMATCH"),
                                  ("foreign_key_ddl", "FOREIGN_KEY_MISMATCH"),
                                  ("constraints", "CONSTRAINT_MISMATCH"),
                                  ("checks", "CHECK_MISMATCH")):
                    if actual[key] != expected[key]:
                        raise HistorySchemaError(code, table, expected[key], actual[key])
                for name, signature in expected["indexes"].items():
                    if actual["indexes"].get(name) != signature:
                        raise HistorySchemaError("INDEX_MISMATCH", name, signature,
                                                 actual["indexes"].get(name, "missing"))
            for name, signature in expected_triggers.items():
                if actual_triggers.get(name) != signature:
                    raise HistorySchemaError("TRIGGER_MISMATCH", name, "authoritative v2 trigger",
                                             "missing" if name not in actual_triggers else "altered")
            violations = tuple(tuple(row) for row in con.execute("PRAGMA foreign_key_check"))
            if violations:
                raise HistorySchemaError("FOREIGN_KEY_VIOLATION", violations[0][0], "no violations", violations[:3])
        except HistorySchemaError:
            raise
        except sqlite3.Error as exc:
            raise HistorySchemaError("MALFORMED_SQLITE", "database", "valid SQLite schema v2", f"{type(exc).__name__}: {exc}") from exc

    @property
    def schema_version(self):
        con = self._connect(readonly=True)
        try:
            return con.execute("PRAGMA user_version").fetchone()[0]
        finally:
            con.close()

    def _insert_layout(self, con, layout, *, parent_layout_id=None, visible=False, origin="EXPORT"):
        if layout.algorithm_version != INPUT_ORDER_PLACEMENT_ALGORITHM:
            raise ContractError("Historical layouts are read-only; use Edit as New for input-order placement")
        verify_history_layout(layout)
        payload = snapshot_payload(layout)
        digest = snapshot_hash(payload)
        layout_id = uuid.uuid4().hex
        created = utc_now()
        if parent_layout_id is not None:
            parent = con.execute(
                "SELECT layout_id FROM layouts WHERE layout_id=? AND visible=1", (parent_layout_id,)).fetchone()
            if parent is None:
                raise ContractError("Parent layout is not available")
        con.execute(
            "INSERT INTO layouts(layout_id,created_at,snapshot_json,snapshot_sha256,application_version,algorithm_version,schema_version,parent_layout_id,saved_at,visible,origin) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (layout_id, created, canonical_json(payload), digest, payload["application_version"],
             payload["algorithm_version"], payload["schema_version"], parent_layout_id,
             created if visible else None, 1 if visible else 0, origin))
        for order, source in enumerate(payload["sources"]):
            con.execute("INSERT INTO history_sources VALUES (?,?,?,?,?,?)",
                        (layout_id, order, source["instance_id"], source["filename"], source["path"], source["sha256"]))
            for record in source["records"]:
                con.execute("INSERT OR IGNORE INTO history_targets VALUES (?,?)", (layout_id, record["target"]))
        for order, assignment in enumerate(payload["assignments"]):
            con.execute("INSERT INTO history_assignments VALUES (?,?,?,?,?,?,?,?)",
                        (layout_id, order, assignment["source_id"], assignment["candidate"], assignment["side"],
                         assignment["plate"], assignment["well"], sha256(canonical_json(assignment).encode())))
        return layout_id

    @staticmethod
    def _audit(con, entity_type, entity_id, action, details=None):
        con.execute(
            "INSERT INTO history_audit(entity_type,entity_id,action,occurred_at,details_json) VALUES (?,?,?,?,?)",
            (entity_type, entity_id, action, utc_now(), canonical_json(details or {})))

    def save_layout(self, layout, *, parent_layout_id=None):
        if layout.algorithm_version != INPUT_ORDER_PLACEMENT_ALGORITHM:
            raise ContractError("Historical layouts are read-only; use Edit as New for input-order placement")
        verify_history_layout(layout)
        payload = snapshot_payload(layout)
        digest = snapshot_hash(payload)
        encoded = canonical_json(payload)
        con = self._connect()
        try:
            with con:
                existing = con.execute(
                    "SELECT layout_id FROM layouts WHERE visible=1 AND deleted_at IS NULL AND snapshot_sha256=? AND snapshot_json=? ORDER BY saved_at LIMIT 1",
                    (digest, encoded)).fetchone()
                if existing is not None:
                    return existing[0], False
                layout_id = self._insert_layout(
                    con, layout, parent_layout_id=parent_layout_id, visible=True, origin="EXPLICIT")
                self._audit(con, "LAYOUT", layout_id, "SAVE",
                            {"parent_layout_id": parent_layout_id, "deduplicated": False})
                return layout_id, True
        except sqlite3.IntegrityError as exc:
            raise ContractError("Layout save failed a database constraint") from exc
        finally:
            con.close()

    def find_saved_layout(self, layout):
        verify_history_layout(layout)
        payload = snapshot_payload(layout)
        con = self._connect(readonly=True)
        try:
            row = con.execute(
                "SELECT layout_id FROM layouts WHERE visible=1 AND deleted_at IS NULL AND snapshot_sha256=? AND snapshot_json=? ORDER BY saved_at LIMIT 1",
                (snapshot_hash(payload), canonical_json(payload))).fetchone()
            return row[0] if row is not None else None
        finally:
            con.close()

    def export_current(self, destination, plan: ExportPlan, *, fault=None, parent_layout_id=None,
                       stored_working_copy=False):
        return self._export(destination, plan, layout_id=None, parent_export_id=None,
                            current=not stored_working_copy, fault=fault,
                            parent_layout_id=parent_layout_id)

    def export_saved_layout(self, layout_id, destination, formats=("csv", "tsv", "xlsx"), *, fault=None):
        entry = self.get_layout(layout_id)
        return self._export(destination, ExportPlan(entry["layout"], tuple(formats)),
                            layout_id=layout_id, parent_export_id=None, current=False,
                            fault=fault, parent_layout_id=None)

    def reexport(self, export_id, destination, formats=None, *, fault=None):
        entry = self.get(export_id)
        chosen = tuple(formats or entry["formats"])
        return self._export(destination, ExportPlan(entry["layout"], chosen), layout_id=entry["layout_id"],
                            parent_export_id=export_id, current=False, fault=fault, parent_layout_id=None)

    def _export(self, destination, plan, *, layout_id, parent_export_id, current, fault,
                parent_layout_id):
        destination = _canonical_destination(destination)
        event_id = uuid.uuid4().hex
        reservation_nonce = uuid.uuid4().hex
        created = utc_now()
        reservation_fd, reservation = self._reserve_destination(
            destination, event_id, reservation_nonce)
        try:
            con = self._connect()
            try:
                try:
                    with con:
                        conflict = con.execute(
                            "SELECT export_id FROM exports WHERE destination=? AND state IN ('PREPARING','PUBLISHED_PENDING_VERIFICATION','RECOVERY_REQUIRED','COMPLETED')",
                            (str(destination),)).fetchone()
                        if conflict is not None:
                            raise ContractError("Destination is already owned by export event " + conflict[0])
                        if layout_id is None:
                            layout_id = self._insert_layout(
                                con, plan.layout, parent_layout_id=parent_layout_id,
                                visible=False, origin="EXPORT")
                        else:
                            self._verified_layout(con, layout_id)
                        layout_digest = con.execute(
                            "SELECT snapshot_sha256 FROM layouts WHERE layout_id=?", (layout_id,)).fetchone()[0]
                        preparation = {
                            "schema": PREPARATION_SCHEMA,
                            "event_id": event_id,
                            "layout_sha256": layout_digest,
                            "destination": str(destination),
                            "reservation_nonce": reservation_nonce,
                        }
                        con.execute("INSERT INTO exports(export_id,layout_id,parent_export_id,created_at,state,destination,formats_json,artifacts_json) VALUES (?,?,?,?,?,?,?,?)",
                                    (event_id, layout_id, parent_export_id, created, "PREPARING",
                                     str(destination), canonical_json(list(plan.formats)), canonical_json(preparation)))
                except sqlite3.IntegrityError as exc:
                    raise ContractError("Export event identity or database constraint collision") from exc
            finally:
                con.close()
            self._fault(fault, "after_preparing")
            ownership = dict(preparation)

            def publication_ready(marker, marker_hash):
                self._record_expected_publication(event_id, preparation, marker, marker_hash)

            try:
                kwargs = {"ownership": ownership, "publication_ready": publication_ready,
                          "reserved_lock": reservation}
                if current:
                    export_bundle(destination, plan, **kwargs)
                else:
                    verify_history_layout(plan.layout)
                    export_snapshot_bundle(destination, plan, **kwargs)
                self._fault(fault, "after_publication")
                self._set_state(event_id, "PUBLISHED_PENDING_VERIFICATION")
                self._fault(fault, "after_pending")
                row, owned_plan = self._event_and_plan(event_id)
                record = self._validate_owned_publication(row, owned_plan)
                self._fault(fault, "before_completed")
                self._complete(event_id, record["manifest_sha256"], record)
                return event_id, destination
            except Exception as exc:
                try:
                    self._record_failure(event_id, exc)
                except Exception as state_exc:
                    raise ContractError(f"Export failed and history state update also failed: {state_exc}") from exc
                raise
        finally:
            self._release_reservation(reservation_fd, reservation)

    def _reserve_destination(self, destination, event_id, nonce):
        if destination.exists() or destination.is_symlink():
            raise ContractError("Output already exists; choose a new export directory")
        lock = _reservation_path(destination)
        if lock.exists() or lock.is_symlink():
            raise ContractError("Another export is already preparing this destination")
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise ContractError("Another export is already preparing this destination") from exc
        payload = canonical_json({"schema": RESERVATION_SCHEMA, "event_id": event_id,
                                  "destination": str(destination), "reservation_nonce": nonce}) + "\n"
        try:
            os.write(descriptor, payload.encode("utf-8"))
            os.fsync(descriptor)
            return descriptor, lock
        except Exception:
            os.close(descriptor)
            lock.unlink(missing_ok=True)
            raise

    @staticmethod
    def _release_reservation(descriptor, lock):
        try:
            opened = os.fstat(descriptor)
            try:
                current = lock.lstat()
            except FileNotFoundError:
                current = None
            if current is not None and (opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino):
                lock.unlink()
        finally:
            os.close(descriptor)

    def _record_expected_publication(self, event_id, preparation, marker, marker_hash):
        for key in ("event_id", "layout_sha256", "destination", "reservation_nonce"):
            if marker.get(key) != preparation[key]:
                raise ContractError("Prepared publication ownership differs from event: " + key)
        record = dict(marker)
        record["schema"] = EVENT_RECORD_SCHEMA
        record["marker_sha256"] = marker_hash
        con = self._connect()
        try:
            with con:
                row = con.execute("SELECT state,artifacts_json FROM exports WHERE export_id=?", (event_id,)).fetchone()
                if row is None or row["state"] != "PREPARING" or json.loads(row["artifacts_json"]) != preparation:
                    raise ContractError("Export event preparation evidence changed before publication")
                updated = con.execute(
                    "UPDATE exports SET manifest_sha256=?,artifacts_json=? WHERE export_id=? AND state='PREPARING'",
                    (record["manifest_sha256"], canonical_json(record), event_id)).rowcount
                if updated != 1:
                    raise ContractError("Expected publication was not bound to exactly one event")
        finally:
            con.close()

    @staticmethod
    def _fault(callback, boundary):
        if callback:
            callback(boundary)

    def _set_state(self, export_id, state, error=None):
        if state not in STATES:
            raise ContractError("Invalid history operation state")
        transitions = {
            "PREPARING": {"PUBLISHED_PENDING_VERIFICATION", "FAILED", "RECOVERY_REQUIRED"},
            "PUBLISHED_PENDING_VERIFICATION": {"COMPLETED", "FAILED", "RECOVERY_REQUIRED"},
            "RECOVERY_REQUIRED": {"PUBLISHED_PENDING_VERIFICATION", "FAILED", "RECOVERY_REQUIRED"},
            "FAILED": {"FAILED"},
            "COMPLETED": set(),
        }
        con = self._connect()
        try:
            with con:
                row = con.execute("SELECT state FROM exports WHERE export_id=?", (export_id,)).fetchone()
                if row is None or state not in transitions[row["state"]]:
                    raise ContractError(f"Illegal export state transition to {state}")
                updated = con.execute("UPDATE exports SET state=?, error=? WHERE export_id=? AND state=?",
                                      (state, error, export_id, row["state"])).rowcount
                if updated != 1:
                    raise ContractError("History state transition did not update exactly one event")
        finally:
            con.close()

    def _complete(self, export_id, manifest_hash, artifacts):
        con = self._connect()
        try:
            with con:
                row = con.execute("SELECT destination,layout_id FROM exports WHERE export_id=? AND state='PUBLISHED_PENDING_VERIFICATION'", (export_id,)).fetchone()
                if row is None:
                    raise ContractError("Only a verified pending publication may complete")
                conflict = con.execute("SELECT export_id FROM exports WHERE destination=? AND state='COMPLETED' AND export_id!=?",
                                       (row["destination"], export_id)).fetchone()
                if conflict is not None:
                    raise ContractError("A different completed event already owns this destination")
                updated = con.execute("UPDATE exports SET state='COMPLETED', completed_at=?, manifest_sha256=?, artifacts_json=?, verification_status='VERIFIED', error=NULL WHERE export_id=? AND state='PUBLISHED_PENDING_VERIFICATION'",
                                      (utc_now(), manifest_hash, canonical_json(artifacts), export_id)).rowcount
                if updated != 1:
                    raise ContractError("History completion transaction did not update exactly one event")
                layout = con.execute("SELECT visible FROM layouts WHERE layout_id=?", (row["layout_id"],)).fetchone()
                if layout is None:
                    raise ContractError("Export layout disappeared during completion")
                if layout["visible"] == 0:
                    saved = utc_now()
                    con.execute("UPDATE layouts SET visible=1,saved_at=? WHERE layout_id=? AND visible=0",
                                (saved, row["layout_id"]))
                    self._audit(con, "LAYOUT", row["layout_id"], "SAVE",
                                {"created_by_export_id": export_id})
        finally:
            con.close()

    def _record_failure(self, export_id, exc):
        con = self._connect(readonly=True)
        try:
            row = con.execute("SELECT state,artifacts_json FROM exports WHERE export_id=?", (export_id,)).fetchone()
        finally:
            con.close()
        if row is None or row["state"] in {"FAILED", "COMPLETED"}:
            return
        try:
            evidence = json.loads(row["artifacts_json"] or "null")
        except (ValueError, TypeError):
            evidence = None
        published_path_exists = False
        if isinstance(evidence, dict) and evidence.get("schema") == EVENT_RECORD_SCHEMA:
            try:
                destination = _canonical_destination(evidence.get("destination", ""))
                published_path_exists = destination.exists() or destination.is_symlink()
            except ContractError:
                pass
        state = "RECOVERY_REQUIRED" if published_path_exists else "FAILED"
        self._set_state(export_id, state, str(exc))

    def _event_and_plan(self, export_id):
        con = self._connect(readonly=True)
        try:
            row = con.execute("SELECT * FROM exports WHERE export_id=?", (export_id,)).fetchone()
            if row is None:
                raise ContractError("Export event not found")
            result = dict(row)
            layout = self._verified_layout(con, row["layout_id"])
            layout_hash = con.execute("SELECT snapshot_sha256 FROM layouts WHERE layout_id=?",
                                      (row["layout_id"],)).fetchone()[0]
            result["layout_sha256"] = layout_hash
            return result, ExportPlan(layout, tuple(json.loads(row["formats_json"])))
        finally:
            con.close()

    def _validate_owned_publication(self, row, plan):
        try:
            record = json.loads(row.get("artifacts_json") or "null")
        except (ValueError, TypeError) as exc:
            raise ContractError("Event ownership record is invalid") from exc
        if not isinstance(record, dict) or record.get("schema") != EVENT_RECORD_SCHEMA:
            raise ContractError("Event has no independently stored publication ownership record")
        destination = _canonical_destination(row["destination"])
        if str(destination) != row["destination"] or destination.is_symlink():
            raise ContractError("Event destination identity is not canonical")
        try:
            info = destination.lstat()
        except FileNotFoundError as exc:
            raise ContractError("Published directory is absent") from exc
        if not stat.S_ISDIR(info.st_mode):
            raise ContractError("Published destination must be a plain directory")
        independent = {
            "event_id": row["export_id"],
            "layout_sha256": row["layout_sha256"],
            "destination": row["destination"],
        }
        for key, value in independent.items():
            if record.get(key) != value:
                raise ContractError("Event ownership record differs from SQLite: " + key)
        identity = record.get("destination_identity")
        if identity != {"device": info.st_dev, "inode": info.st_ino}:
            raise ContractError("Published destination filesystem identity changed")
        marker_path = destination / OWNERSHIP_FILE
        marker = _read_json_object(marker_path, "Export ownership marker")
        marker_bytes = marker_path.read_bytes()
        if sha256(marker_bytes) != record.get("marker_sha256"):
            raise ContractError("Export ownership marker SHA256 mismatch")
        expected_marker = {key: value for key, value in record.items() if key != "marker_sha256"}
        expected_marker["schema"] = OWNERSHIP_SCHEMA
        if marker != expected_marker:
            raise ContractError("Export ownership marker differs from SQLite event evidence")
        expected_names = set(record.get("artifacts", {})) | {OWNERSHIP_FILE}
        entries = {p.name: p for p in destination.iterdir()}
        if set(entries) != expected_names:
            raise ContractError("Published artifact population differs from event ownership")
        actual = {}
        for name in record["artifacts"]:
            path = entries[name]
            file_info = path.lstat()
            if not stat.S_ISREG(file_info.st_mode) or path.is_symlink():
                raise ContractError("Owned export artifact must be a plain file: " + name)
            actual[name] = sha256(path.read_bytes())
        if actual != record.get("artifacts"):
            raise ContractError("Published artifact inventory differs from event ownership")
        if actual.get("manifest.json") != record.get("manifest_sha256") or record.get("manifest_sha256") != row["manifest_sha256"]:
            raise ContractError("Published manifest differs from event ownership")
        con = self._connect(readonly=True)
        try:
            conflict = con.execute("SELECT export_id FROM exports WHERE destination=? AND state='COMPLETED' AND export_id!=?",
                                   (row["destination"], row["export_id"])).fetchone()
        finally:
            con.close()
        if conflict is not None:
            raise ContractError("A different completed event already owns this destination")
        verify_snapshot_bundle(destination, plan)
        return record

    def _verified_layout(self, con, layout_id):
        row = con.execute("SELECT * FROM layouts WHERE layout_id=?", (layout_id,)).fetchone()
        if row is None:
            raise ContractError("History layout not found")
        try:
            payload = json.loads(row["snapshot_json"])
        except (ValueError, TypeError) as exc:
            raise ContractError("History snapshot JSON is invalid") from exc
        if snapshot_hash(payload) != row["snapshot_sha256"]:
            raise ContractError("History snapshot SHA256 mismatch")
        if row["algorithm_version"] != payload.get("algorithm_version"):
            raise ContractError("Indexed history placement algorithm differs from snapshot")
        layout = _layout_from_payload(payload)
        expected_sources = [(i, x["instance_id"], x["filename"], x["path"], x["sha256"]) for i, x in enumerate(payload["sources"])]
        actual_sources = [tuple(r) for r in con.execute("SELECT source_order,source_id,filename,original_path,source_sha256 FROM history_sources WHERE layout_id=? ORDER BY source_order", (layout_id,))]
        if actual_sources != expected_sources:
            raise ContractError("Indexed history source rows differ from snapshot")
        expected_targets = sorted({record["target"] for source in payload["sources"] for record in source["records"]})
        actual_targets = [r[0] for r in con.execute("SELECT target FROM history_targets WHERE layout_id=? ORDER BY target", (layout_id,))]
        if actual_targets != expected_targets:
            raise ContractError("Indexed history target rows differ from snapshot")
        expected_assignments = [(i, x["source_id"], x["candidate"], x["side"], x["plate"], x["well"], sha256(canonical_json(x).encode())) for i, x in enumerate(payload["assignments"])]
        actual_assignments = [tuple(r) for r in con.execute("SELECT assignment_order,source_id,candidate,side,plate,well,assignment_sha256 FROM history_assignments WHERE layout_id=? ORDER BY assignment_order", (layout_id,))]
        if actual_assignments != expected_assignments:
            raise ContractError("Indexed history assignment rows differ from snapshot")
        return layout

    def get(self, export_id):
        con = self._connect(readonly=True)
        try:
            row = con.execute("SELECT * FROM exports WHERE export_id=? AND state='COMPLETED'", (export_id,)).fetchone()
            if row is None:
                raise ContractError("Completed history entry not found")
            layout = self._verified_layout(con, row["layout_id"])
            result = dict(row)
            result["layout"] = layout
            result["formats"] = tuple(json.loads(row["formats_json"]))
            return result
        finally:
            con.close()

    def get_layout(self, layout_id, *, include_deleted=False):
        con = self._connect(readonly=True)
        try:
            clause = "" if include_deleted else " AND deleted_at IS NULL"
            row = con.execute(
                "SELECT * FROM layouts WHERE layout_id=? AND visible=1" + clause,
                (layout_id,)).fetchone()
            if row is None:
                raise ContractError("Saved layout not found")
            result = dict(row)
            result["layout"] = self._verified_layout(con, layout_id)
            return result
        finally:
            con.close()

    def search_layouts(self, *, date_text="", target="", filename="", include_deleted=False):
        clauses = ["l.visible=1"]
        values = []
        if not include_deleted:
            clauses.append("l.deleted_at IS NULL")
        if date_text:
            clauses.append("l.saved_at LIKE ?")
            values.append(f"%{date_text}%")
        if target:
            clauses.append("EXISTS (SELECT 1 FROM history_targets t WHERE t.layout_id=l.layout_id AND t.target LIKE ? ESCAPE '\\')")
            values.append("%" + _like(target) + "%")
        if filename:
            clauses.append("EXISTS (SELECT 1 FROM history_sources s WHERE s.layout_id=l.layout_id AND s.filename LIKE ? ESCAPE '\\')")
            values.append("%" + _like(filename) + "%")
        sql = "SELECT l.*, (SELECT COUNT(DISTINCT plate) FROM history_assignments a WHERE a.layout_id=l.layout_id) AS plate_count, (SELECT COUNT(*)/2 FROM history_assignments a WHERE a.layout_id=l.layout_id) AS pair_count, (SELECT group_concat(target, ', ') FROM history_targets t WHERE t.layout_id=l.layout_id) AS targets, (SELECT group_concat(filename, ', ') FROM history_sources s WHERE s.layout_id=l.layout_id ORDER BY source_order) AS filenames, (SELECT COUNT(*) FROM exports e WHERE e.layout_id=l.layout_id AND e.state='COMPLETED') AS export_count FROM layouts l WHERE " + " AND ".join(clauses) + " ORDER BY l.saved_at DESC"
        con = self._connect(readonly=True)
        try:
            return [dict(row) for row in con.execute(sql, values)]
        finally:
            con.close()

    def search(self, *, date_text="", target="", filename=""):
        clauses = ["e.state='COMPLETED'", "e.deleted_at IS NULL", "l.deleted_at IS NULL"]
        values = []
        if date_text:
            clauses.append("e.completed_at LIKE ?")
            values.append(f"%{date_text}%")
        if target:
            clauses.append("EXISTS (SELECT 1 FROM history_targets t WHERE t.layout_id=e.layout_id AND t.target LIKE ? ESCAPE '\\')")
            values.append("%" + _like(target) + "%")
        if filename:
            clauses.append("EXISTS (SELECT 1 FROM history_sources s WHERE s.layout_id=e.layout_id AND s.filename LIKE ? ESCAPE '\\')")
            values.append("%" + _like(filename) + "%")
        sql = "SELECT e.*, (SELECT COUNT(DISTINCT plate) FROM history_assignments a WHERE a.layout_id=e.layout_id) AS plate_count, (SELECT COUNT(*)/2 FROM history_assignments a WHERE a.layout_id=e.layout_id) AS pair_count, (SELECT group_concat(target, ', ') FROM history_targets t WHERE t.layout_id=e.layout_id) AS targets, (SELECT group_concat(filename, ', ') FROM history_sources s WHERE s.layout_id=e.layout_id ORDER BY source_order) AS filenames FROM exports e JOIN layouts l ON l.layout_id=e.layout_id WHERE " + " AND ".join(clauses) + " ORDER BY e.completed_at DESC"
        con = self._connect(readonly=True)
        try:
            return [dict(row) for row in con.execute(sql, values)]
        finally:
            con.close()

    def soft_delete(self, entity_type, entity_id, *, reason=""):
        table, key = self._entity_table(entity_type)
        con = self._connect()
        try:
            with con:
                if table == "layouts":
                    row = con.execute("SELECT deleted_at FROM layouts WHERE layout_id=? AND visible=1", (entity_id,)).fetchone()
                else:
                    row = con.execute("SELECT deleted_at FROM exports WHERE export_id=? AND state='COMPLETED'", (entity_id,)).fetchone()
                if row is None:
                    raise ContractError("History item not found")
                if row["deleted_at"] is not None:
                    raise ContractError("History item is already deleted")
                con.execute(f"UPDATE {table} SET deleted_at=?,deleted_reason=?,restored_at=NULL WHERE {key}=?",
                            (utc_now(), str(reason), entity_id))
                self._audit(con, str(entity_type).upper(), entity_id, "SOFT_DELETE", {"reason": str(reason)})
        finally:
            con.close()

    def restore(self, entity_type, entity_id):
        table, key = self._entity_table(entity_type)
        con = self._connect()
        try:
            with con:
                row = con.execute(f"SELECT deleted_at FROM {table} WHERE {key}=?", (entity_id,)).fetchone()
                if row is None or row["deleted_at"] is None:
                    raise ContractError("Deleted history item not found")
                con.execute(f"UPDATE {table} SET deleted_at=NULL,deleted_reason=NULL,restored_at=? WHERE {key}=?",
                            (utc_now(), entity_id))
                self._audit(con, str(entity_type).upper(), entity_id, "RESTORE")
        finally:
            con.close()

    @staticmethod
    def _entity_table(entity_type):
        value = str(entity_type).upper()
        if value == "LAYOUT":
            return "layouts", "layout_id"
        if value == "EXPORT":
            return "exports", "export_id"
        raise ContractError("History item type must be LAYOUT or EXPORT")

    def permanent_delete(self, entity_type, entity_id):
        table, key = self._entity_table(entity_type)
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(f"SELECT deleted_at FROM {table} WHERE {key}=?", (entity_id,)).fetchone()
            if row is None or row["deleted_at"] is None:
                raise ContractError("Permanent deletion requires an already soft-deleted item")
            if table == "layouts":
                if con.execute("SELECT 1 FROM layouts WHERE parent_layout_id=? LIMIT 1", (entity_id,)).fetchone():
                    raise ContractError("Layout has child snapshots and cannot be permanently deleted")
                if con.execute("SELECT 1 FROM exports WHERE layout_id=? LIMIT 1", (entity_id,)).fetchone():
                    raise ContractError("Layout has dependent export events and cannot be permanently deleted")
            elif con.execute("SELECT 1 FROM exports WHERE parent_export_id=? LIMIT 1", (entity_id,)).fetchone():
                raise ContractError("Export has dependent re-export events and cannot be permanently deleted")
            self._audit(con, entity_type.upper(), entity_id, "PERMANENT_DELETE")
            trigger_names = (["immutable_assignment_delete", "immutable_target_delete",
                              "immutable_source_delete", "immutable_layout_delete"]
                             if table == "layouts" else ["immutable_completed_export_delete"])
            trigger_sql = {}
            for name in trigger_names:
                found = con.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone()
                if found is None:
                    raise ContractError("Permanent-delete protection trigger is unavailable: " + name)
                trigger_sql[name] = found[0]
                con.execute("DROP TRIGGER " + _quote_identifier(name))
            if table == "layouts":
                for child in ("history_assignments", "history_targets", "history_sources"):
                    con.execute(f"DELETE FROM {child} WHERE layout_id=?", (entity_id,))
            deleted = con.execute(f"DELETE FROM {table} WHERE {key}=?", (entity_id,)).rowcount
            for name in trigger_names:
                con.execute(trigger_sql[name])
            if deleted != 1:
                raise ContractError("Permanent deletion did not remove exactly one item")
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def storage_metrics(self):
        con = self._connect(readonly=True)
        try:
            page_size = con.execute("PRAGMA page_size").fetchone()[0]
            page_count = con.execute("PRAGMA page_count").fetchone()[0]
            freelist = con.execute("PRAGMA freelist_count").fetchone()[0]
            counts = dict(con.execute(
                "SELECT 'active_layouts',COUNT(*) FROM layouts WHERE visible=1 AND deleted_at IS NULL UNION ALL "
                "SELECT 'deleted_layouts',COUNT(*) FROM layouts WHERE visible=1 AND deleted_at IS NOT NULL UNION ALL "
                "SELECT 'active_exports',COUNT(*) FROM exports WHERE state='COMPLETED' AND deleted_at IS NULL UNION ALL "
                "SELECT 'deleted_exports',COUNT(*) FROM exports WHERE state='COMPLETED' AND deleted_at IS NOT NULL"))
            return {**counts, "database_bytes": self.path.stat().st_size,
                    "page_size": page_size, "page_count": page_count,
                    "freelist_pages": freelist, "estimated_reclaimable_bytes": page_size * freelist}
        finally:
            con.close()

    def compact(self, backup_destination):
        metrics = self.storage_metrics()
        needed = max(metrics["database_bytes"] * 2, 1024 * 1024)
        if shutil.disk_usage(self.path.parent).free < needed:
            raise ContractError("Insufficient free space for verified backup and compaction")
        backup = self.backup(backup_destination)
        con = self._connect()
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.execute("VACUUM")
            self._validate_v2_connection(con)
            with con:
                self._audit(con, "DATABASE", str(self.path), "COMPACT",
                            {"backup": str(backup), "estimated_reclaimable_bytes": metrics["estimated_reclaimable_bytes"]})
        except sqlite3.Error as exc:
            raise ContractError("Database compaction failed: " + str(exc)) from exc
        finally:
            con.close()
        return backup, self.storage_metrics()

    def recover(self):
        con = self._connect(readonly=True)
        try:
            try:
                rows = [dict(r) for r in con.execute(
                    "SELECT * FROM exports WHERE state IN ('PREPARING','PUBLISHED_PENDING_VERIFICATION','RECOVERY_REQUIRED')")]
            except sqlite3.Error as exc:
                raise ContractError("History recovery query failed: " + str(exc)) from exc
        finally:
            con.close()
        results = []
        for row in rows:
            try:
                destination = _canonical_destination(row["destination"])
                if not destination.is_dir():
                    self._set_state(row["export_id"], "FAILED", "Published directory is absent")
                    results.append((row["export_id"], "FAILED"))
                    self._clear_reservation(row)
                    continue
                row, plan = self._event_and_plan(row["export_id"])
                record = self._validate_owned_publication(row, plan)
                if row["state"] != "PUBLISHED_PENDING_VERIFICATION":
                    self._set_state(row["export_id"], "PUBLISHED_PENDING_VERIFICATION")
                self._complete(row["export_id"], record["manifest_sha256"], record)
                results.append((row["export_id"], "COMPLETED"))
                self._clear_reservation(row)
            except Exception as exc:
                try:
                    self._set_state(row["export_id"], "RECOVERY_REQUIRED", str(exc))
                except ContractError:
                    pass
                results.append((row["export_id"], "RECOVERY_REQUIRED"))
        return results

    @staticmethod
    def _clear_reservation(row):
        try:
            evidence = json.loads(row.get("artifacts_json") or "null")
            if not isinstance(evidence, dict):
                return
            nonce = evidence.get("reservation_nonce")
            destination = _canonical_destination(row["destination"])
            lock = _reservation_path(destination)
            payload = _read_json_object(lock, "Export reservation")
            if payload == {"schema": RESERVATION_SCHEMA, "event_id": row["export_id"],
                           "destination": row["destination"], "reservation_nonce": nonce}:
                lock.unlink()
        except (ContractError, FileNotFoundError, OSError, ValueError, TypeError):
            return

    def verify_export(self, export_id):
        entry = self.get(export_id)
        plan = ExportPlan(entry["layout"], entry["formats"])
        stored = json.loads(entry["artifacts_json"])
        if isinstance(stored, dict) and stored.get("schema") == EVENT_RECORD_SCHEMA:
            con = self._connect(readonly=True)
            try:
                entry["layout_sha256"] = con.execute(
                    "SELECT snapshot_sha256 FROM layouts WHERE layout_id=?", (entry["layout_id"],)).fetchone()[0]
            finally:
                con.close()
            self._validate_owned_publication(entry, plan)
            return True
        verify_snapshot_bundle(entry["destination"], plan)
        actual = {p.name: sha256(p.read_bytes()) for p in Path(entry["destination"]).iterdir() if p.is_file()}
        if actual != stored:
            raise ContractError("Published export bytes differ from recorded provenance")
        if actual.get("manifest.json") != entry["manifest_sha256"]:
            raise ContractError("Published manifest differs from recorded provenance")
        return True

    def backup(self, destination):
        destination = Path(destination).expanduser().absolute()
        if destination in {self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")}:
            raise ContractError("Backup destination is a protected history database path")
        if destination.exists() or destination.is_symlink():
            raise ContractError("Backup destination already exists")
        if not destination.parent.is_dir():
            raise ContractError("Backup parent directory does not exist")
        try:
            fd, temporary = tempfile.mkstemp(prefix=".ppld-history-backup-", dir=destination.parent)
        except OSError as exc:
            raise ContractError("History backup staging failed: " + str(exc)) from exc
        owned = os.fstat(fd)
        os.close(fd)
        temp_path = Path(temporary)
        try:
            source = self._connect(readonly=True)
            try:
                target = sqlite3.connect(temp_path)
                try:
                    target.row_factory = sqlite3.Row
                    source.backup(target)
                    target.commit()
                    self._validate_v2_connection(target)
                finally:
                    target.close()
            finally:
                source.close()
            # Staging is on the destination filesystem. A hard link is an
            # atomic no-replace publication; never fall back to os.replace.
            with temp_path.open("rb") as handle:
                os.fsync(handle.fileno())
            parent_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                # Check directory durability support before publishing.
                os.fsync(parent_fd)
                os.link(temp_path, destination, follow_symlinks=False)
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
            return destination
        except (OSError, sqlite3.Error) as exc:
            raise ContractError("History backup failed: " + str(exc)) from exc
        finally:
            try:
                current = temp_path.lstat()
            except FileNotFoundError:
                current = None
            if current is not None and (current.st_dev, current.st_ino) == (owned.st_dev, owned.st_ino):
                temp_path.unlink()


def verify_history_layout(layout):
    _validate_layout_snapshot(layout)
    payload = snapshot_payload(layout)
    return _layout_from_payload(payload)


def _like(value):
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_SCHEMA_V1 = """
CREATE TABLE layouts(
 layout_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, snapshot_json TEXT NOT NULL,
 snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64), application_version TEXT NOT NULL,
 algorithm_version TEXT NOT NULL, schema_version INTEGER NOT NULL
);
CREATE TABLE exports(
 export_id TEXT PRIMARY KEY, layout_id TEXT NOT NULL REFERENCES layouts(layout_id), parent_export_id TEXT REFERENCES exports(export_id),
 created_at TEXT NOT NULL, completed_at TEXT, state TEXT NOT NULL CHECK(state IN ('PREPARING','PUBLISHED_PENDING_VERIFICATION','COMPLETED','FAILED','RECOVERY_REQUIRED')),
 destination TEXT NOT NULL, formats_json TEXT NOT NULL, manifest_sha256 TEXT, artifacts_json TEXT,
 verification_status TEXT, error TEXT
);
CREATE TABLE history_sources(
 layout_id TEXT NOT NULL REFERENCES layouts(layout_id), source_order INTEGER NOT NULL CHECK(source_order>=0),
 source_id TEXT NOT NULL, filename TEXT NOT NULL, original_path TEXT NOT NULL,
 source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64), PRIMARY KEY(layout_id,source_order), UNIQUE(layout_id,source_id)
);
CREATE TABLE history_targets(layout_id TEXT NOT NULL REFERENCES layouts(layout_id), target TEXT NOT NULL, PRIMARY KEY(layout_id,target));
CREATE TABLE history_assignments(
 layout_id TEXT NOT NULL REFERENCES layouts(layout_id), assignment_order INTEGER NOT NULL CHECK(assignment_order>=0),
 source_id TEXT NOT NULL, candidate TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('P1','P2')),
 plate TEXT NOT NULL CHECK(plate GLOB 'Plate_[0-9][0-9]*'), well TEXT NOT NULL,
 assignment_sha256 TEXT NOT NULL CHECK(length(assignment_sha256)=64), PRIMARY KEY(layout_id,assignment_order),
 UNIQUE(layout_id,plate,well), UNIQUE(layout_id,source_id,candidate,side)
);
CREATE INDEX idx_exports_completed ON exports(state,completed_at);
CREATE INDEX idx_sources_filename ON history_sources(filename);
CREATE INDEX idx_targets_target ON history_targets(target);
CREATE TRIGGER immutable_completed_export_update BEFORE UPDATE ON exports WHEN OLD.state='COMPLETED' BEGIN SELECT RAISE(ABORT,'completed export is immutable'); END;
CREATE TRIGGER immutable_completed_export_delete BEFORE DELETE ON exports WHEN OLD.state='COMPLETED' BEGIN SELECT RAISE(ABORT,'completed export is immutable'); END;
CREATE TRIGGER immutable_layout_update BEFORE UPDATE ON layouts WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_layout_delete BEFORE DELETE ON layouts WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_source_update BEFORE UPDATE ON history_sources WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_source_delete BEFORE DELETE ON history_sources WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_target_update BEFORE UPDATE ON history_targets WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_target_delete BEFORE DELETE ON history_targets WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_assignment_update BEFORE UPDATE ON history_assignments WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
CREATE TRIGGER immutable_assignment_delete BEFORE DELETE ON history_assignments WHEN EXISTS(SELECT 1 FROM exports WHERE layout_id=OLD.layout_id AND state='COMPLETED') BEGIN SELECT RAISE(ABORT,'completed layout is immutable'); END;
"""

_SCHEMA_V2_ADDITIONS = """
CREATE TABLE history_audit(
 audit_id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('LAYOUT','EXPORT','DATABASE')),
 entity_id TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('SAVE','MIGRATE','SOFT_DELETE','RESTORE','PERMANENT_DELETE','COMPACT')),
 occurred_at TEXT NOT NULL, details_json TEXT NOT NULL
);
CREATE INDEX idx_layouts_active_saved ON layouts(visible,deleted_at,saved_at);
CREATE INDEX idx_layouts_parent ON layouts(parent_layout_id);
CREATE INDEX idx_exports_active_completed ON exports(deleted_at,state,completed_at);
CREATE INDEX idx_exports_layout ON exports(layout_id);
CREATE INDEX idx_audit_entity ON history_audit(entity_type,entity_id,occurred_at);
CREATE TRIGGER immutable_layout_update BEFORE UPDATE OF created_at,snapshot_json,snapshot_sha256,application_version,algorithm_version,schema_version,parent_layout_id,origin ON layouts BEGIN SELECT RAISE(ABORT,'layout snapshot payload is immutable'); END;
CREATE TRIGGER immutable_layout_saved_at BEFORE UPDATE OF saved_at ON layouts WHEN OLD.saved_at IS NOT NULL OR OLD.visible=1 BEGIN SELECT RAISE(ABORT,'layout save timestamp is immutable'); END;
CREATE TRIGGER immutable_layout_visibility BEFORE UPDATE OF visible ON layouts WHEN OLD.visible=1 AND NEW.visible!=1 BEGIN SELECT RAISE(ABORT,'visible layout cannot become provisional'); END;
CREATE TRIGGER immutable_layout_delete BEFORE DELETE ON layouts BEGIN SELECT RAISE(ABORT,'layout permanent delete requires privileged pathway'); END;
CREATE TRIGGER immutable_source_update BEFORE UPDATE ON history_sources BEGIN SELECT RAISE(ABORT,'layout source payload is immutable'); END;
CREATE TRIGGER immutable_source_delete BEFORE DELETE ON history_sources BEGIN SELECT RAISE(ABORT,'layout source permanent delete requires privileged pathway'); END;
CREATE TRIGGER immutable_target_update BEFORE UPDATE ON history_targets BEGIN SELECT RAISE(ABORT,'layout target payload is immutable'); END;
CREATE TRIGGER immutable_target_delete BEFORE DELETE ON history_targets BEGIN SELECT RAISE(ABORT,'layout target permanent delete requires privileged pathway'); END;
CREATE TRIGGER immutable_assignment_update BEFORE UPDATE ON history_assignments BEGIN SELECT RAISE(ABORT,'layout assignment payload is immutable'); END;
CREATE TRIGGER immutable_assignment_delete BEFORE DELETE ON history_assignments BEGIN SELECT RAISE(ABORT,'layout assignment permanent delete requires privileged pathway'); END;
CREATE TRIGGER immutable_completed_export_update BEFORE UPDATE OF export_id,layout_id,parent_export_id,created_at,completed_at,state,destination,formats_json,manifest_sha256,artifacts_json,verification_status,error ON exports WHEN OLD.state='COMPLETED' BEGIN SELECT RAISE(ABORT,'completed export is immutable'); END;
CREATE TRIGGER immutable_completed_export_delete BEFORE DELETE ON exports BEGIN SELECT RAISE(ABORT,'export permanent delete requires privileged pathway'); END;
CREATE TRIGGER immutable_audit_update BEFORE UPDATE ON history_audit BEGIN SELECT RAISE(ABORT,'history audit is immutable'); END;
CREATE TRIGGER immutable_audit_delete BEFORE DELETE ON history_audit BEGIN SELECT RAISE(ABORT,'history audit is immutable'); END;
"""

_SCHEMA_V2 = """
CREATE TABLE layouts(
 layout_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, snapshot_json TEXT NOT NULL,
 snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64), application_version TEXT NOT NULL,
 algorithm_version TEXT NOT NULL, schema_version INTEGER NOT NULL,
 parent_layout_id TEXT REFERENCES layouts(layout_id) DEFERRABLE INITIALLY DEFERRED,
 saved_at TEXT, visible INTEGER NOT NULL DEFAULT 0 CHECK(visible IN (0,1)),
 origin TEXT NOT NULL DEFAULT 'EXPORT' CHECK(origin IN ('EXPLICIT','EXPORT','MIGRATED')),
 deleted_at TEXT, deleted_reason TEXT, restored_at TEXT
);
CREATE TABLE exports(
 export_id TEXT PRIMARY KEY, layout_id TEXT NOT NULL REFERENCES layouts(layout_id), parent_export_id TEXT REFERENCES exports(export_id),
 created_at TEXT NOT NULL, completed_at TEXT, state TEXT NOT NULL CHECK(state IN ('PREPARING','PUBLISHED_PENDING_VERIFICATION','COMPLETED','FAILED','RECOVERY_REQUIRED')),
 destination TEXT NOT NULL, formats_json TEXT NOT NULL, manifest_sha256 TEXT, artifacts_json TEXT,
 verification_status TEXT, error TEXT, deleted_at TEXT, deleted_reason TEXT, restored_at TEXT
);
CREATE TABLE history_sources(
 layout_id TEXT NOT NULL REFERENCES layouts(layout_id), source_order INTEGER NOT NULL CHECK(source_order>=0),
 source_id TEXT NOT NULL, filename TEXT NOT NULL, original_path TEXT NOT NULL,
 source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64), PRIMARY KEY(layout_id,source_order), UNIQUE(layout_id,source_id)
);
CREATE TABLE history_targets(layout_id TEXT NOT NULL REFERENCES layouts(layout_id), target TEXT NOT NULL, PRIMARY KEY(layout_id,target));
CREATE TABLE history_assignments(
 layout_id TEXT NOT NULL REFERENCES layouts(layout_id), assignment_order INTEGER NOT NULL CHECK(assignment_order>=0),
 source_id TEXT NOT NULL, candidate TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('P1','P2')),
 plate TEXT NOT NULL CHECK(plate GLOB 'Plate_[0-9][0-9]*'), well TEXT NOT NULL,
 assignment_sha256 TEXT NOT NULL CHECK(length(assignment_sha256)=64), PRIMARY KEY(layout_id,assignment_order),
 UNIQUE(layout_id,plate,well), UNIQUE(layout_id,source_id,candidate,side)
);
CREATE INDEX idx_exports_completed ON exports(state,completed_at);
CREATE INDEX idx_sources_filename ON history_sources(filename);
CREATE INDEX idx_targets_target ON history_targets(target);
""" + _SCHEMA_V2_ADDITIONS
