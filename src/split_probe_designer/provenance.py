"""Final-byte integrity independent of scientific eligibility and SQLite itself."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import subprocess
import sqlite3
from contextvars import ContextVar
from split_probe_designer.primer3_diagnostics import verify_database
from split_probe_designer.process_ownership import run_owned

SCHEMA = "F6_FINAL_BYTES_V1"
MANIFEST = "provenance_manifest.json"
MAX_ARTIFACT_BYTES = 8 * 1024**3
MAX_ARTIFACTS = 4096
TOOL_CAPTURE_ROOT = ContextVar("tool_capture_root", default=None)


def run_recorded(command: list[str], **kwargs):
    """Record actual non-search tool calls without changing their arguments/results."""
    root = TOOL_CAPTURE_ROOT.get()
    if root is None:
        return run_owned(command, **kwargs)
    journal = root / "tool_invocations.json"
    payload = json.loads(journal.read_text()) if journal.exists() else {"tools": {}, "calls": []}
    executable = str(command[0])
    if executable not in payload["tools"]:
        args = ["--about"] if "primer3" in Path(executable).name else ["--version"]
        try:
            version = run_owned([executable, *args], capture_output=True, text=True, timeout=10, check=False)
            text = (version.stdout or "") + (version.stderr or "")
            identity = {"status": "CAPTURED" if version.returncode == 0 and text else "PARTIAL",
                        "command": [executable, *args], "version_text": text, "returncode": version.returncode}
        except (OSError, subprocess.TimeoutExpired) as exc:
            identity = {"status": "UNAVAILABLE", "reason": str(exc)}
        payload["tools"][executable] = identity
    entry = {"command": list(command), "cwd": str(kwargs.get("cwd", Path.cwd())), "status": "STARTED",
             "stdout_retention_status": "NOT_COLLECTED_BY_POLICY", "stderr_retention_status": "NOT_COLLECTED_BY_POLICY"}
    stdin = kwargs.get("input")
    if stdin is not None:
        raw = stdin.encode() if isinstance(stdin, str) else stdin
        name = f"tool_input_{len(payload['calls']):06d}.txt.gz"
        (root / name).write_bytes(gzip.compress(raw, mtime=0))
        entry["stdin"] = {"path": name, "retention_status": "PERSISTED", **file_identity(root / name),
                          "uncompressed_sha256": hashlib.sha256(raw).hexdigest(), "uncompressed_size": len(raw)}
    entry["existing_file_arguments"] = [{"path": str(path), **file_identity(path)} for arg in command[1:]
                            for path in [Path(arg)] if path.is_absolute() and path.is_file()]
    payload["calls"].append(entry)
    atomic_json(journal, payload)
    try:
        result = run_owned(command, **kwargs)
        entry.update(status="COMPLETED" if result.returncode == 0 else "FAILED", returncode=result.returncode)
        for name in ("stdout", "stderr"):
            value = getattr(result, name, None) or ""
            data = value.encode() if isinstance(value, str) else value
            entry[name + "_sha256"] = hashlib.sha256(data).hexdigest()
        return result
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        entry.update(status="FAILED", reason=str(exc))
        raise
    finally:
        atomic_json(journal, payload)


class ProvenanceError(ValueError):
    pass


def contained_path(root: Path, relative: str) -> Path:
    root = root.resolve()
    path = Path(relative)
    if not relative or not path.parts or path.is_absolute() or ".." in path.parts:
        raise ProvenanceError(f"Unsafe provenance path: {relative}")
    candidate = root / path
    if not candidate.resolve().is_relative_to(root):
        raise ProvenanceError(f"Provenance path escapes root: {relative}")
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ProvenanceError(f"Symlink is not an immutable artifact: {relative}")
    return candidate


def atomic_json(path: Path, payload: object, *, immutable: bool = False) -> None:
    if path.is_symlink():
        raise ProvenanceError(f"Refusing symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix=".provenance-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if immutable:
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != content:
                    raise ProvenanceError(f"Immutable manifest already differs: {path}")
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def file_identity(path: Path) -> dict:
    before = path.stat()
    if not path.is_file() or before.st_size > MAX_ARTIFACT_BYTES:
        raise ProvenanceError(f"Artifact exceeds file contract: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ProvenanceError(f"Artifact changed while hashing: {path}")
    return {"sha256": digest.hexdigest(), "size_bytes": after.st_size}


def record_export(sidecar: Path, payload: dict) -> None:
    """Retain prior export identities without changing exported file formats."""
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    revision_reference = Path(".provenance-exports") / f"{sidecar.name}-{digest}.json"
    revision = contained_path(sidecar.parent, str(revision_reference))
    atomic_json(revision, payload, immutable=True)
    atomic_json(sidecar, {**payload, "revision": str(revision_reference)})


def _export_source_identity_core(path: Path) -> dict:
    """Propagate recorded run linkage only when it matches the actual FASTA bytes."""
    result = {"path": str(path), **file_identity(path), "linkage_status": "LEGACY_NOT_RECORDED"}
    sidecar = path.with_suffix(path.suffix + ".provenance.json")
    if not sidecar.exists():
        return result
    payload = json.loads(sidecar.read_text())
    if not isinstance(payload, dict):
        raise ProvenanceError(f'Export provenance sidecar must be a JSON object: {sidecar}')
    digest = payload.get('export_sha256')
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdefABCDEF' for c in digest):
        raise ProvenanceError(f'Export sidecar requires a valid export_sha256: {sidecar}')
    if ('run_id' in payload and not isinstance(payload['run_id'], str)) or (
            'source_candidate_ids' in payload and (not isinstance(payload['source_candidate_ids'], list)
            or not all(isinstance(value, str) for value in payload['source_candidate_ids']))):
        raise ProvenanceError(f'Invalid run_id/source_candidate_ids in export sidecar: {sidecar}')
    if payload.get("export_sha256") != result["sha256"]:
        raise ProvenanceError(f"Export source checksum mismatch: {path}")
    revision = payload.get("revision")
    if 'revision' in payload and (not isinstance(revision, str) or not revision):
        raise ProvenanceError(f'Invalid revision path in export sidecar: {sidecar}')
    if revision:
        recorded = json.loads(contained_path(sidecar.parent, revision).read_text())
        if recorded != {k: v for k, v in payload.items() if k != "revision"}:
            raise ProvenanceError(f"Export source revision mismatch: {path}")
    result.update(linkage_status="CAPTURED", run_id=payload.get("run_id", ""),
                  source_candidate_ids=payload.get("source_candidate_ids", []),
                  sidecar={"path": str(sidecar), **file_identity(sidecar)})
    return result


def export_source_identity(path: Path) -> dict:
    from split_probe_designer.export._publication import _check_external
    try:
        _check_external(path)
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        raise ProvenanceError(f"Export publication verification failed: {exc}") from exc
    return _export_source_identity_core(path)


def _check_gzip(path: Path) -> None:
    if path.suffix != ".gz":
        return
    total = 0
    try:
        with gzip.open(path, "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                total += len(block)
                if total > MAX_ARTIFACT_BYTES:
                    raise ProvenanceError(f"Expanded gzip exceeds limit: {path}")
    except (EOFError, OSError) as exc:
        raise ProvenanceError(f"Invalid or truncated gzip: {path}: {exc}") from exc


def verify_retained_search_evidence(
    root: Path,
    *,
    run_id: str,
    artifacts: set[str],
    run_status: str,
) -> str:
    identity_path = root / "run_identity.json"
    if not identity_path.is_file():
        return "LEGACY_ORIGIN_UNKNOWN"
    identity = json.loads(identity_path.read_text())
    marker = identity.get("f5_raw_evidence_contract")
    if marker is None:
        return "LEGACY_ORIGIN_UNKNOWN"
    if marker != "F5_HYBRID_COMPRESSED_RAW_V1" or identity.get("run_id") != run_id:
        raise ProvenanceError("Invalid retained search evidence run linkage")
    sidecar_name = "raw_search_evidence.json"
    sidecar_path = root / sidecar_name
    if not sidecar_path.is_file():
        if run_status != "completed":
            return "NOT_REACHED_OR_PARTIAL_FAILED_RUN"
        raise ProvenanceError("Required completed-run raw search evidence is missing")
    if sidecar_name not in artifacts:
        raise ProvenanceError("Raw search evidence sidecar is not manifest-bound")
    payload = json.loads(sidecar_path.read_text())
    if (payload.get("schema") != marker or payload.get("run_id") != run_id
            or payload.get("capture_status") != "PERSISTED_COMPRESSED"
            or not isinstance(payload.get("entries"), list) or not payload["entries"]):
        raise ProvenanceError("Invalid raw search evidence sidecar")

    from split_probe_designer.jobs.blast_loci import assess as assess_blast_loci

    def _parse_blast_row(fields: list[str], line_number: int) -> dict[str, object]:
        if len(fields) != 13:
            raise ProvenanceError(f"Malformed retained BLAST row {line_number}")
        try:
            return {
                "target_id": fields[0], "reference_name": fields[1],
                "start_1based": int(fields[2]), "end_1based": int(fields[3]),
                "strand": fields[4], "alignment_length": int(fields[5]),
                "percent_identity": float(fields[6]), "mismatch_count": int(fields[7]),
                "gapopen_count": int(fields[8]), "query_start_1based": int(fields[9]),
                "query_end_1based": int(fields[10]), "evalue": fields[11],
                "bitscore": float(fields[12]),
            }
        except ValueError as exc:
            raise ProvenanceError(f"Malformed retained BLAST value {line_number}") from exc

    def _read_blast_tsv(path: Path) -> list[dict[str, object]]:
        rows = []
        with path.open("r", encoding="utf-8", newline="") as stream:
            for line_number, text in enumerate(stream, start=1):
                text = text.rstrip("\n")
                if not text:
                    continue
                rows.append(_parse_blast_row(text.split("\t"), line_number))
        return rows

    for entry in payload["entries"]:
        if not isinstance(entry, dict):
            raise ProvenanceError("Invalid raw search evidence entry")
        compressed_name = entry.get("compressed_artifact")
        if not isinstance(compressed_name, str) or compressed_name not in artifacts:
            raise ProvenanceError("Compressed raw evidence is not manifest-bound")
        compressed_path = contained_path(root, compressed_name)
        expected_compressed = {
            "sha256": entry.get("compressed_sha256"),
            "size_bytes": entry.get("compressed_size_bytes"),
        }
        if file_identity(compressed_path) != expected_compressed:
            raise ProvenanceError("Compressed raw evidence identity mismatch")
        digest = hashlib.sha256()
        uncompressed_size = 0
        record_count = 0
        hit_query_ids: set[str] = set()
        blast_hits: list[dict[str, object]] = []
        bowtie_counts: dict[str, int] = {}
        try:
            with gzip.open(compressed_path, "rb") as stream:
                for line_number, raw_line in enumerate(stream, start=1):
                    digest.update(raw_line)
                    uncompressed_size += len(raw_line)
                    text = raw_line.decode("utf-8").rstrip("\n")
                    if not text or (entry.get("tool_name") == "bowtie2" and text.startswith("@")):
                        continue
                    fields = text.split("\t")
                    if entry.get("tool_name") == "bowtie2":
                        if len(fields) < 11:
                            raise ProvenanceError(f"Malformed retained SAM row {line_number}")
                        try:
                            if int(fields[1]) & 4:
                                continue
                        except ValueError as exc:
                            raise ProvenanceError(f"Malformed retained SAM flag {line_number}") from exc
                        record_count += 1
                        hit_query_ids.add(fields[0])
                        bowtie_counts[fields[0]] = bowtie_counts.get(fields[0], 0) + 1
                    elif entry.get("tool_name") == "blastn":
                        hit = _parse_blast_row(fields, line_number)
                        record_count += 1
                        hit_query_ids.add(fields[0])
                        blast_hits.append(hit)
                    else:
                        raise ProvenanceError("Unsupported retained evidence tool")
        except (EOFError, OSError, UnicodeDecodeError) as exc:
            raise ProvenanceError(f"Cannot replay compressed raw evidence: {compressed_name}") from exc
        if (digest.hexdigest() != entry.get("original_sha256")
                or uncompressed_size != entry.get("original_size_bytes")
                or record_count != entry.get("record_count")
                or sorted(hit_query_ids) != entry.get("hit_query_ids")):
            raise ProvenanceError("Uncompressed raw evidence identity/count mismatch")
        linkage = entry.get("query_linkage")
        if not isinstance(linkage, list) or not all(isinstance(item, dict) for item in linkage):
            raise ProvenanceError("Invalid raw evidence query linkage")
        query_lengths = {
            item["query_id"]: item["query_length"] for item in linkage
            if isinstance(item.get("query_id"), str) and type(item.get("query_length")) is int
        }
        decisions = entry.get("decisions")
        if not isinstance(decisions, dict) or set(query_lengths) != set(decisions):
            raise ProvenanceError("Raw evidence decisions/linkage mismatch")
        if entry["tool_name"] == "blastn":
            dedup = entry.get("query_deduplication")
            if isinstance(dedup, dict) and dedup.get("deduplicated"):
                representative_by_query = dedup.get("representative_by_query")
                if not isinstance(representative_by_query, dict):
                    raise ProvenanceError("Deduplicated BLAST evidence is missing representative mapping")
                sequence_by_query = dedup.get("sequence_by_query")
                if not isinstance(sequence_by_query, dict):
                    raise ProvenanceError("Deduplicated BLAST evidence is missing query sequences")
                aliases_by_representative: dict[str, list[str]] = {}
                for query_id, representative in representative_by_query.items():
                    if not isinstance(query_id, str) or not isinstance(representative, str):
                        raise ProvenanceError("Invalid deduplicated BLAST representative mapping")
                    if query_id not in query_lengths:
                        raise ProvenanceError("Deduplicated BLAST mapping references an unknown query")
                    if representative not in query_lengths:
                        raise ProvenanceError("Deduplicated BLAST representative is not an original query")
                    query_seq = sequence_by_query.get(query_id)
                    representative_seq = sequence_by_query.get(representative)
                    if not isinstance(query_seq, str) or not isinstance(representative_seq, str):
                        raise ProvenanceError("Deduplicated BLAST mapping lacks query sequence identity")
                    if query_seq != representative_seq:
                        raise ProvenanceError("Deduplicated BLAST alias sequence mismatch")
                    aliases_by_representative.setdefault(representative, []).append(query_id)
                if set(representative_by_query) != set(query_lengths):
                    raise ProvenanceError("Deduplicated BLAST mapping does not cover every query")
                expanded_hits = []
                for hit in blast_hits:
                    representative = str(hit["target_id"])
                    aliases = aliases_by_representative.get(representative)
                    if aliases is None:
                        raise ProvenanceError("Raw BLAST representative has no query mapping")
                    for query_id in aliases:
                        clone = dict(hit)
                        clone["target_id"] = query_id
                        expanded_hits.append(clone)
                derived_name = entry.get("derived_expanded_artifact")
                derived_identity = entry.get("derived_expanded_identity")
                if derived_name is not None:
                    if not isinstance(derived_name, str) or derived_name not in artifacts:
                        raise ProvenanceError("Derived expanded BLAST artifact is not manifest-bound")
                    if not isinstance(derived_identity, dict):
                        raise ProvenanceError("Derived expanded BLAST artifact identity is missing")
                    if file_identity(contained_path(root, derived_name)) != {
                        "sha256": derived_identity.get("sha256"),
                        "size_bytes": derived_identity.get("size_bytes"),
                    }:
                        raise ProvenanceError("Derived expanded BLAST artifact identity mismatch")
                    if _read_blast_tsv(contained_path(root, derived_name)) != expanded_hits:
                        raise ProvenanceError("Derived expanded BLAST artifact does not reconstruct from raw mapping")
                observed = assess_blast_loci(expanded_hits, query_lengths, entry.get("parameters") or {})
            else:
                observed = assess_blast_loci(blast_hits, query_lengths, entry.get("parameters") or {})
            if observed != decisions:
                raise ProvenanceError("Retained BLAST evidence does not replay saved F5 decisions")
        else:
            observed = {
                query_id: {
                    "tile_hit_count": bowtie_counts.get(query_id, 0),
                    "tile_pass": int(bowtie_counts.get(query_id, 0) <= 1),
                    "screening_status": (
                        "accept_tile" if bowtie_counts.get(query_id, 0) <= 1 else "reject_tile"
                    ),
                }
                for query_id in query_lengths
            }
            if observed != decisions:
                raise ProvenanceError("Retained Bowtie2 evidence does not replay saved tile decisions")
    return "VERIFIED"


def begin_finalization(root: Path) -> None:
    atomic_json(contained_path(root, ".provenance/finalization_pending.json"), {"schema": SCHEMA, "status": "INCOMPLETE"})


def _finite_domain(value: object, *, minimum: float, maximum: float) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and minimum <= value <= maximum)


def verify_scientific_database(
    root: Path,
    *,
    run_id: str,
    artifacts: set[str],
    run_status: str,
) -> str:
    """Verify persisted score/selection semantics for completed F6-era runs."""
    if run_status != "completed":
        return "NOT_APPLICABLE_FAILED_RUN"
    db_name = "run_db.sqlite3"
    db_path = root / db_name
    if db_name not in artifacts or not db_path.is_file():
        return "LEGACY_PARENT_UNKNOWN"
    with sqlite3.connect(db_path.as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        tables = {
            str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        required = {
            "provenance_run_identity", "child_candidate", "candidate_score",
            "display_candidate_subset",
        }
        if not required <= tables:
            return "LEGACY_PARENT_UNKNOWN"
        identities = conn.execute(
            "SELECT run_id,provenance_schema_version FROM provenance_run_identity"
        ).fetchall()
        if not identities:
            return "LEGACY_PARENT_UNKNOWN"
        if len(identities) != 1 or identities[0]["run_id"] != run_id:
            raise ProvenanceError("Scientific database run identity mismatch")
        if identities[0]["provenance_schema_version"] != "F6_PROVENANCE_V1":
            return "LEGACY_PARENT_UNKNOWN"
        if "candidate_eval" in tables:
            state_columns = {row[1] for row in conn.execute("PRAGMA table_info(candidate_eval)")}
            required_state_columns = {
                "stage_a_tm_eligible", "blast_required", "blast_executed", "screening_state",
            }
            if required_state_columns <= state_columns:
                allowed_states = {
                    "NOT_SCREENED_TM_INELIGIBLE",
                    "SCREENED_PASS",
                    "SCREENED_REJECT",
                    "NOT_SCREENED_OTHER",
                    "UNKNOWN_LEGACY",
                }
                for row in conn.execute(
                    "SELECT candidate_id,screening_state,stage_a_tm_eligible,blast_required,"
                    "blast_executed,blast_screen_pass,off_target_risk_flag FROM candidate_eval"
                ):
                    state = row["screening_state"]
                    if state not in allowed_states:
                        raise ProvenanceError("Invalid persisted candidate screening state")
                    if state == "NOT_SCREENED_TM_INELIGIBLE":
                        if (row["stage_a_tm_eligible"], row["blast_required"], row["blast_executed"],
                                row["off_target_risk_flag"]) != (0, 0, 0, 0):
                            raise ProvenanceError("Tm-ineligible candidate state contradicts screening fields")
                    elif state == "SCREENED_PASS" and row["blast_screen_pass"] != 1:
                        raise ProvenanceError("SCREENED_PASS candidate has failing BLAST pass flag")
                    elif state == "SCREENED_REJECT" and row["blast_screen_pass"] != 0:
                        raise ProvenanceError("SCREENED_REJECT candidate has passing BLAST pass flag")
            else:
                pass

        parents = {
            row["candidate_id"]: (row["target_id"], row["anchor_id"])
            for row in conn.execute(
                "SELECT candidate_id,target_id,anchor_id FROM child_candidate"
            )
        }
        scores: dict[str, sqlite3.Row] = {}
        for row in conn.execute("SELECT * FROM candidate_score"):
            candidate_id = row["candidate_id"]
            parent = parents.get(candidate_id)
            if parent is None or row["target_id"] != parent[0]:
                raise ProvenanceError("Candidate score parent/target linkage mismatch")
            eligible = row["eligible_for_ranking"]
            if type(eligible) is not int or eligible not in (0, 1):
                raise ProvenanceError("Invalid candidate score eligibility")
            if eligible:
                for key, maximum in (
                    ("selection_score", 100.0), ("tm_component_score", 1.0),
                    ("primer3_component_score", 1.0), ("repeat_component_score", 1.0),
                ):
                    if not _finite_domain(row[key], minimum=0.0, maximum=maximum):
                        raise ProvenanceError(f"Invalid eligible candidate score field: {key}")
            elif row["selection_score"] is not None:
                raise ProvenanceError("Ineligible candidate must not have a selection score")
            status = row["structure_status"]
            if status not in {"not_requested", "completed", "engine_failed"}:
                raise ProvenanceError("Invalid structure score status")
            structure_values = (row["structure_component_score"], row["structure_adjusted_score"])
            if status == "completed":
                if (not _finite_domain(structure_values[0], minimum=0.0, maximum=1.0)
                        or not _finite_domain(structure_values[1], minimum=0.0, maximum=100.0)):
                    raise ProvenanceError("Invalid completed structure score")
            elif any(value is not None for value in structure_values):
                raise ProvenanceError("Unexecuted/failed structure score must remain NULL")
            if row["score_contract_version"] != "weighted_score_v1":
                raise ProvenanceError("Unsupported persisted score contract")
            scores[candidate_id] = row

        ranks: set[int] = set()
        intervals: dict[str, list[tuple[int, int, str]]] = {}
        for row in conn.execute("SELECT * FROM display_candidate_subset"):
            candidate_id = row["candidate_id"]
            parent = parents.get(candidate_id)
            score = scores.get(candidate_id)
            if (parent is None or score is None or row["target_id"] != parent[0]
                    or score["target_id"] != row["target_id"]
                    or score["eligible_for_ranking"] != 1):
                raise ProvenanceError("Display subset parent/score linkage mismatch")
            if (not _finite_domain(row["selection_score"], minimum=0.0, maximum=100.0)
                    or row["selection_score"] != score["selection_score"]):
                raise ProvenanceError("Display subset score mismatch")
            rank = row["rank_index"]
            if type(rank) is not int or rank < 1 or rank in ranks:
                raise ProvenanceError("Invalid or duplicate display rank")
            ranks.add(rank)
            start, end = row["tile_start_1based"], row["tile_end_1based"]
            if type(start) is not int or type(end) is not int or start < 1 or end < start:
                raise ProvenanceError("Invalid display closed interval")
            intervals.setdefault(row["target_id"], []).append((start, end, candidate_id))
        for target_id, rows in intervals.items():
            ordered = sorted(rows)
            for previous, current in zip(ordered, ordered[1:]):
                if previous[1] >= current[0]:
                    raise ProvenanceError(
                        f"Overlapping display closed intervals for target_id={target_id!r}"
                    )
        from split_probe_designer.jobs.structure_selection import verify_persisted
        context = json.loads((root / "run_context.json").read_text()) if (root / "run_context.json").is_file() else {}
        r5 = verify_persisted(root, conn, context, run_id)
        return r5 if r5 != "LEGACY_RC2_UNCHANGED" else "VERIFIED"


def verify_execution_contract(root: Path, *, run_id: str, artifacts: set[str], run_status: str) -> str:
    if run_status != "completed":
        return "NOT_APPLICABLE_FAILED_RUN"
    name = "execution_contract.json"
    if name not in artifacts or not (root / name).is_file():
        identity_path = root / "run_identity.json"
        if identity_path.is_file():
            identity = json.loads(identity_path.read_text())
            flags = identity.get("optimization_flags")
            if isinstance(flags, dict) and flags.get("schema") == "SPD_OPTIMIZATION_CONTRACT_V2":
                raise ProvenanceError("Completed optimized run is missing execution contract")
        return "LEGACY_OR_NOT_RECORDED"
    payload = json.loads((root / name).read_text())
    if payload.get("schema") != "SPD_EXECUTION_CONTRACT_V2" or payload.get("run_id") != run_id:
        raise ProvenanceError("Invalid execution contract identity")
    optimization = payload.get("optimization_contract")
    if not isinstance(optimization, dict):
        raise ProvenanceError("Execution contract lacks optimization contract")
    if (optimization.get("schema") != "SPD_OPTIMIZATION_CONTRACT_V2"
            or optimization.get("contract") != "PRODUCT_ALWAYS_ON_V1"
            or optimization.get("tm_first_preblast") is not True
            or optimization.get("blast_query_dedup") is not True):
        raise ProvenanceError("Execution contract is not product always-on")
    identities = {
        "request_identity": "run_context.json",
        "stage_a_input": "split_probe_children.tsv",
    }
    for key, artifact in identities.items():
        recorded = payload.get(key)
        if not isinstance(recorded, dict) or file_identity(contained_path(root, artifact)) != {
            "sha256": recorded.get("sha256"), "size_bytes": recorded.get("size_bytes")
        }:
            raise ProvenanceError(f"Execution contract {key} identity mismatch")
    stage_a = payload.get("stage_a_output")
    if not isinstance(stage_a, dict):
        raise ProvenanceError("Execution contract lacks Stage A output identity")
    for key, artifact in (("tsv", "preblast_tm_first.tsv"), ("summary", "preblast_tm_first_summary.json")):
        recorded = stage_a.get(key)
        if not isinstance(recorded, dict) or file_identity(contained_path(root, artifact)) != {
            "sha256": recorded.get("sha256"), "size_bytes": recorded.get("size_bytes")
        }:
            raise ProvenanceError(f"Execution contract Stage A {key} identity mismatch")
    ownership = payload.get("blast_query_ownership")
    if not isinstance(ownership, dict):
        raise ProvenanceError("Execution contract lacks BLAST query ownership")
    for key, artifact in (
        ("query_fasta", "blast_short_shortest_screen.fasta"),
        ("decisions", "blast_locus_decisions.json"),
        ("raw_search_evidence", "raw_search_evidence.json"),
    ):
        recorded = ownership.get(key)
        if not isinstance(recorded, dict) or file_identity(contained_path(root, artifact)) != {
            "sha256": recorded.get("sha256"), "size_bytes": recorded.get("size_bytes")
        }:
            raise ProvenanceError(f"Execution contract BLAST ownership {key} mismatch")
    return "VERIFIED"


def finalize_run(root: Path, *, run_id: str, status: str) -> Path:
    """Call after stopping writers and closing SQLite. Old digests are immutable.

    Only the current revision describes current paths. Legitimate regeneration
    produces a new revision instead of modifying the historical digest.
    """
    root = root.resolve()
    begin_finalization(root)
    entries = []
    for path in sorted(root.iterdir()):
        if path.name == MANIFEST or path.name.startswith(".provenance"):
            continue
        if path.name.endswith(("-wal", "-shm")):
            if path.name.endswith("-wal") and path.stat().st_size:
                raise ProvenanceError("SQLite WAL not checkpointed before finalization")
            continue
        contained_path(root, path.name)
        if not path.is_file():
            continue
        _check_gzip(path)
        entries.append({"path": path.name, "capture_status": "VERIFIED", **file_identity(path)})
        if len(entries) > MAX_ARTIFACTS:
            raise ProvenanceError("Too many provenance artifacts")
    if not entries:
        raise ProvenanceError("Cannot finalize an empty run")
    payload = {"schema": SCHEMA, "run_id": run_id, "run_status": status, "artifacts": entries}
    version = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    revision = contained_path(root, f".provenance/manifest-{version}.json")
    atomic_json(revision, payload, immutable=True)
    atomic_json(contained_path(root, MANIFEST), {"schema": SCHEMA, "revision": str(revision.relative_to(root)), **file_identity(revision)})
    contained_path(root, ".provenance/finalization_pending.json").unlink()
    from split_probe_designer.export._publication import _verification_for_registration
    _verification_for_registration(root)
    return revision


def _verify_run_science(root: Path) -> dict:
    root = root.resolve()
    if contained_path(root, ".provenance/finalization_pending.json").exists():
        raise ProvenanceError("Run finalization is incomplete; explicit recovery required")
    manifest = contained_path(root, MANIFEST)
    if not manifest.exists():
        if (root / ".provenance").exists():
            raise ProvenanceError("Current manifest is missing")
        return {"status": "LEGACY_NOT_RECORDED", "artifacts": [],
                "primer3_diagnostics": "LEGACY_ORIGIN_UNKNOWN"}
    try:
        pointer = json.loads(manifest.read_text())
        if pointer["schema"] != SCHEMA:
            raise ProvenanceError("Unsupported manifest schema")
        revision = contained_path(root, pointer["revision"])
        if file_identity(revision) != {k: pointer[k] for k in ("sha256", "size_bytes")}:
            raise ProvenanceError("Manifest revision checksum mismatch")
        payload = json.loads(revision.read_text())
        if payload["schema"] != SCHEMA or not payload["artifacts"] or len(payload["artifacts"]) > MAX_ARTIFACTS:
            raise ProvenanceError("Invalid artifact manifest")
        names = set()
        for entry in payload["artifacts"]:
            name = entry["path"]
            path = contained_path(root, name)
            if name in names or name == MANIFEST or Path(name).parts[0] == ".provenance":
                raise ProvenanceError("Duplicate or circular manifest entry")
            names.add(name)
            if path.suffix in {".sqlite3", ".sqlite", ".db"}:
                wal = contained_path(root, name + "-wal")
                if wal.exists() and wal.stat().st_size:
                    raise ProvenanceError(f"SQLite WAL not checkpointed: {name}-wal")
            if file_identity(path) != {k: entry[k] for k in ("sha256", "size_bytes")}:
                raise ProvenanceError(f"Artifact checksum mismatch: {name}")
            _check_gzip(path)
        diagnostic_status = verify_database(root, payload['run_id'], names)
        retained_search_status = verify_retained_search_evidence(
            root,
            run_id=payload['run_id'],
            artifacts=names,
            run_status=payload['run_status'],
        )
        scientific_status = verify_scientific_database(
            root,
            run_id=payload['run_id'],
            artifacts=names,
            run_status=payload['run_status'],
        )
        execution_contract_status = verify_execution_contract(
            root,
            run_id=payload['run_id'],
            artifacts=names,
            run_status=payload['run_status'],
        )
        # Completed R5 evidence must never fall through weaker legacy/unknown
        # assurance when ancestry tables, declarations or schema tags disappear.
        if payload['run_status']=='completed':
            context_path=root/'run_context.json'
            context=json.loads(context_path.read_text()) if context_path.is_file() else {}
            snapshot=context.get('design_defaults_snapshot',{}) if isinstance(context,dict) else {}
            r5_requested=(isinstance(context,dict) and context.get('scientific_selection_mode')=='structure_aware_uncapped_v1'
                or isinstance(snapshot,dict) and snapshot.get('scientific_selection_mode')=='structure_aware_uncapped_v1'
                or (root/'r5_selection_summary.json').exists() or (root/'r5_scientific_identity.json').exists())
            db=root/'run_db.sqlite3'
            if db.is_file():
                with sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True) as check_conn:
                    tables={row[0] for row in check_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    r5_requested=r5_requested or any(name.startswith('r5_') for name in tables)
                    if 'display_candidate_subset' in tables and 'selection_reason' in {row[1] for row in check_conn.execute('PRAGMA table_info(display_candidate_subset)')}:
                        r5_requested=r5_requested or bool(check_conn.execute("SELECT 1 FROM display_candidate_subset WHERE selection_reason='structure_aware_uncapped_v1' LIMIT 1").fetchone())
            if r5_requested:
                required={'run_context.json','run_identity.json','run_db.sqlite3','result_stub.json',
                          'tool_invocations.json','r5_selection_summary.json'}
                if not required<=names or scientific_status!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
                    raise ProvenanceError('R5 completed evidence cannot downgrade to legacy/unknown verification')
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        raise ProvenanceError(f"Provenance verification failed: {exc}") from exc
    untracked = sorted(path.name for path in root.iterdir()
                       if path.is_file() and path.name not in names and path.name != MANIFEST
                       and not path.name.startswith(".provenance")
                       and not path.name.endswith(("-wal", "-shm")))
    annotation_scope='NOT_APPLICABLE_LEGACY_OR_FAILED'
    if scientific_status=='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
        capture=root/'r5_scientific_identity.json'
        captured=json.loads(capture.read_text()) if capture.is_file() else {}
        annotation_scope=('FIX2_CAPTURED_TARGET_MAPPING_AND_RECOMPUTED_ANNOTATIONS'
            if captured.get('schema')=='R5_FIX2_SCIENTIFIC_IDENTITY_V2'
            else 'HISTORICAL_TARGET_NAMES_DB_ONLY_NOT_INDEPENDENTLY_CAPTURED')
    return {"status": "VERIFIED", **payload, "untracked_artifacts": untracked,
            "annotation_integrity_scope": annotation_scope,
            "primer3_diagnostics": diagnostic_status,
            "retained_search_evidence": retained_search_status,
            "scientific_database": scientific_status,
            "execution_contract": execution_contract_status,
            "verification_scope": "manifest-listed bytes; not authenticity"}


def verify_run(root: Path) -> dict:
    from split_probe_designer.export._publication import _check_run, _metadata_classification
    try:
        publication = _check_run(root)
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        raise ProvenanceError(f"Export publication verification failed: {exc}") from exc
    proof = _verify_run_science(root)
    return proof if publication == "HISTORICAL_NOT_RECORDED" else {**proof, "export_publication": publication, "export_publication_metadata_contract": _metadata_classification(root)}
