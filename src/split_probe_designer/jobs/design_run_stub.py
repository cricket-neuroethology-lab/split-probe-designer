from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import time
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import traceback
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 has no standard TOML parser.
    tomllib = None
from split_probe_designer.process_ownership import run_owned, install_worker_signal_handlers
from split_probe_designer.source_identity import require_current_source_qualified, runtime_source_identity
from split_probe_designer.provenance import atomic_json, begin_finalization, finalize_run, run_recorded, TOOL_CAPTURE_ROOT
from split_probe_designer.jobs.run_snapshot import validate_snapshot
from split_probe_designer.scientific_contracts import (
    BLAST_FIELDS,
    BLAST_OUTFMT,
    PRIMER3_CHEMISTRY,
    validate_blast_outfmt,
)
from split_probe_designer.primer3_diagnostics import (
    PARENT_SCHEMA as PRIMER3_PARENT_SCHEMA,
    SCHEMA as PRIMER3_DIAGNOSTIC_SCHEMA,
)
from split_probe_designer.jobs.blast_loci import (
    POLICY_VERSION as BLAST_LOCUS_POLICY_VERSION,
    SUBJECT_REPORT_LIMIT as BLAST_SUBJECT_REPORT_LIMIT,
    assess as assess_blast_loci,
    settings as blast_locus_settings,
)

PRIMER3_MAX_ARM_LENGTH_NT = 36
PROVENANCE_SCHEMA_VERSION = "F6_PROVENANCE_V1"
F5_EXACT_COMPAT_POLICY_VERSION = BLAST_LOCUS_POLICY_VERSION
F5_APPROX_POLICY_STATUS = "RETURNED_HSP_PERCENTAGE_THRESHOLDS"
F5_RAW_EVIDENCE_CONTRACT = "F5_HYBRID_COMPRESSED_RAW_V1"



# [P0042] begin
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_run_context(output_dir: Path) -> dict:
    run_context_path = output_dir / "run_context.json"
    if run_context_path.exists():
        payload = json.loads(run_context_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("run_context.json must contain an object")
        return payload

    legacy_manifest_path = output_dir / "run_context.json"
    if legacy_manifest_path.exists():
        return json.loads(legacy_manifest_path.read_text(encoding="utf-8"))

    raise FileNotFoundError(
        f"run_context.json is missing: {run_context_path}"
    )


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.write_text(str(text), encoding="utf-8")


def _json_text(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_file_identity(path: Path) -> dict[str, object]:
    if not path.exists() or not path.is_file():
        return {
            "path": str(path),
            "sha256": "",
            "size_bytes": 0,
            "capture_status": "ABSENT",
        }
    before = path.stat()
    digest = _file_sha256(path)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError(f"Input changed while hashing: {path}")
    return {
        "path": str(path),
        "sha256": digest,
        "size_bytes": after.st_size,
        "capture_status": "PERSISTED",
    }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _git_capture(args: list[str]) -> tuple[str, str]:
    try:
        completed = run_owned(
            ["git", *args],
            cwd=str(_repo_root()),
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception as exc:
        return "", f"git unavailable: {exc}"
    if completed.returncode != 0:
        return "", (completed.stderr or completed.stdout or f"git rc={completed.returncode}").strip()
    return (completed.stdout or "").strip(), ""


def _runtime_source_identity() -> dict[str, object]:
    identity = runtime_source_identity()
    identity["source_identity_scheme"] = identity.pop("schema")
    return {
        **identity,
        "capture_errors": list(identity.get("git_capture_errors") or []),
    }


def _executed_source_digest() -> dict[str, object]:
    """Hash the actual imported package bytes in checkout and installed modes."""
    return dict(runtime_source_identity()["package_digest"])


def _bool_from_config(value: object, *, default: bool) -> bool:
    if value is None or value == "":
        return default
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on", "enabled"}:
        return True
    if raw in {"0", "false", "no", "off", "disabled"}:
        return False
    raise ValueError(f"Invalid boolean optimization flag: {value!r}")


def _optimization_flags(run_context: dict[str, object] | None = None) -> dict[str, object]:
    if os.environ.get("SPLIT_PROBE_EXPERIMENTAL_TM_FIRST") is not None or os.environ.get(
        "SPLIT_PROBE_EXPERIMENTAL_BLAST_DEDUP"
    ) is not None:
        raise ValueError("Environment-variable optimization overrides are not supported")
    return {
        "schema": "SPD_OPTIMIZATION_CONTRACT_V2",
        "contract": "PRODUCT_ALWAYS_ON_V1",
        "product_default": "ALWAYS_ON",
        "tm_first_preblast": True,
        "blast_query_dedup": True,
        "defaults": {"tm_first_preblast": True, "blast_query_dedup": True},
        "sources": {
            "run_context": False,
            "env_tm_first": False,
            "env_blast_dedup": False,
        },
    }


def _development_baseline_optimization_flags() -> dict[str, object]:
    return {
        "schema": "SPD_OPTIMIZATION_CONTRACT_V2",
        "contract": "DEVELOPMENT_BASELINE_ONLY",
        "product_default": "ALWAYS_ON",
        "tm_first_preblast": False,
        "blast_query_dedup": False,
        "defaults": {"tm_first_preblast": True, "blast_query_dedup": True},
        "sources": {"isolated_test_harness": True, "env_tm_first": False, "env_blast_dedup": False},
    }


def _read_package_version() -> str:
    if tomllib is None:
        return "UNAVAILABLE"
    pyproject = _repo_root() / "pyproject.toml"
    try:
        return str(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "UNAVAILABLE"


def _installed_package_version() -> str:
    try:
        return importlib.metadata.version("split-probe-designer")
    except importlib.metadata.PackageNotFoundError:
        return "UNAVAILABLE"


def _tool_version_capture(executable: str, args: list[str]) -> dict[str, object]:
    command = [str(executable), *args]
    try:
        completed = run_owned(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except Exception as exc:
        return {
            "resolved_path": str(executable),
            "version_command": _json_text(command),
            "version_text": "",
            "version_sha256": "",
            "capture_status": "FAILED",
            "capture_error": str(exc),
        }
    version_text = ((completed.stdout or "") + (completed.stderr or "")).strip()
    return {
        "resolved_path": str(executable),
        "version_command": _json_text(command),
        "version_text": version_text,
        "version_sha256": _sha256_text(version_text) if version_text else "",
        "capture_status": "CAPTURED" if completed.returncode == 0 and version_text else "PARTIAL",
        "capture_error": "" if completed.returncode == 0 else f"returncode={completed.returncode}",
    }


def _component_manifest_for_prefix(prefix: str, role: str | None = None) -> list[dict[str, object]]:
    if not str(prefix).strip():
        return []
    prefix_path = Path(str(prefix)).expanduser()
    parent = prefix_path.parent if str(prefix_path.parent) else Path(".")
    base = prefix_path.name
    if not parent.exists():
        return []
    components = sorted(path for path in parent.glob(base + ".*") if path.is_file())
    manifest = []
    for component in components:
        suffix = component.suffix
        if role == "bowtie2_index" and suffix not in (".bt2", ".bt2l"):
            continue
        if role == "blast_db" and suffix not in (".nhr", ".nin", ".nsq", ".ndb", ".not", ".ntf", ".nto", ".nog", ".nsd", ".nsi", ".nos", ".nal"):
            continue
        identity = _safe_file_identity(component)
        manifest.append(
            {
                "path": str(component),
                "name": component.name,
                "size_bytes": identity["size_bytes"],
                "sha256": identity["sha256"],
                "capture_status": identity["capture_status"],
            }
        )
    return manifest


def _capture_reference_snapshot(run_context: dict, output_dir: Path) -> dict:
    snapshot = {"targets": _safe_file_identity(output_dir / "targets.fasta")}
    for role, key in (("bowtie2_index", "resolved_bowtie2_index_prefix"), ("blast_db", "resolved_blast_db_prefix")):
        prefix = str(run_context.get(key) or "")
        missing = _missing_reference_components(role, prefix)
        components = _component_manifest_for_prefix(prefix, role)
        snapshot[role] = {"components": components, "missing_core_components": missing,
                          "capture_status": "CAPTURED" if components and not missing else "PARTIAL",
                          "build_provenance_status": "LEGACY_NOT_RECORDED", "source_linkage_status": "UNAVAILABLE"}
    return snapshot


def _retention_policy_status() -> str:
    raw = str(os.environ.get("SPLIT_PROBE_KEEP_INTERMEDIATES", "") or "").strip().lower()
    return "PERSISTED" if raw in {"1", "true", "yes", "on", "debug"} else "DELETED_AFTER_PARSE"


def _validate_reference_checksum(run_context: dict) -> None:
    identity = _genome_reference_identity(run_context)
    if identity['snapshot_consistency'] not in {'VERIFIED', 'CALCULATED', 'UNAVAILABLE'}:
        raise ValueError('Genome FASTA path/SHA-256 ' + identity['snapshot_consistency']
                         + '; reselect a readable reference and verify its checksum before running.')


def _genome_reference_identity(run_context: dict) -> dict:
    path = run_context.get('genome_fasta_path', '')
    declared = run_context.get('genome_fasta_sha256', '')
    valid_path = isinstance(path, str) and bool(path.strip())
    try:
        identity = _safe_file_identity(Path(path)) if valid_path else {'capture_status': 'UNAVAILABLE'}
    except (OSError, ValueError) as exc:
        identity = {'path': path, 'capture_status': 'UNAVAILABLE', 'error': str(exc)}
    identity['snapshot_sha256'] = declared.lower() if isinstance(declared, str) else declared
    if (not isinstance(path, str) or not isinstance(declared, str)
            or (declared != '' and not re.fullmatch(r'[0-9a-fA-F]{64}', declared))):
        state = 'INVALID_DECLARATION'
    elif not path and not declared:
        state = 'UNAVAILABLE'  # Optional identity, not proof of index build ancestry.
    elif not identity.get('sha256'):
        state = 'REFERENCE_UNAVAILABLE'
    elif not declared:
        state = 'CALCULATED'
    else:
        state = 'VERIFIED' if declared.lower() == identity['sha256'] else 'MISMATCH'
    identity['snapshot_consistency'] = state
    return identity


def _missing_reference_components(role: str, prefix: str) -> list[str]:
    if not prefix:
        return ["UNAVAILABLE_PREFIX"]
    if role == "bowtie2_index":
        suffix = "bt2l" if Path(prefix + ".1.bt2l").exists() else "bt2"
        expected = [Path(f"{prefix}.{part}.{suffix}") for part in ("1", "2", "3", "4", "rev.1", "rev.2")]
    else:
        # Core nucleotide components, including numbered volumes; additional
        # format-specific files are hashed without claiming build provenance.
        base = Path(prefix)
        volumes = sorted(base.parent.glob(base.name + ".*.nsq"))
        roots = [str(path)[:-4] for path in volumes] or [prefix]
        expected = [Path(root + suffix) for root in roots for suffix in (".nhr", ".nin", ".nsq")]
    return [str(path) for path in expected if not path.is_file()]


# [P0060b-r5-audit] begin

def _resolve_requested_full_probe_qc_engines(run_context: dict) -> tuple[str, list[str]]:
    requested_engine = str(run_context.get("full_probe_qc_engine", "none") or "none").strip().lower()
    try:
        from split_probe_designer.full_probe_qc.adapter_dispatch import (
            resolve_full_probe_qc_engines,
        )
    except Exception:
        if requested_engine in {"none", "rnastructure", "viennarna"}:
            return requested_engine, ([] if requested_engine == "none" else [requested_engine])
        return "none", []

    executed_engines = resolve_full_probe_qc_engines(requested_engine)
    return requested_engine, list(executed_engines)


def _resolve_subset_candidate_limit(run_context: dict) -> int:
    # [P313H] This is the single source of truth for how many candidates
    # reach display_candidate_subset / candidate_score / the Results table.
    # None of the four legacy override keys below are currently written by
    # any UI (confirmed by audit -- run_setup_tab.py never sets them), so in
    # practice every run uses the fixed default of 50. This is an
    # intentional fixed spec for now rather than an exposed Design
    # Parameter; results_tab.py no longer applies any separate top-N of its
    # own (the old, independent _DEFAULT_PRIMER3_TOP_N=100 was removed --
    # see P313 legacy cleanup), so backend and UI can no longer diverge on
    # how many candidates are shown.
    for key in (
        "qc_subset_size",
        "display_candidate_limit",
        "qc_candidate_limit",
        "full_probe_qc_subset_size",
    ):
        raw = run_context.get(key)
        try:
            value = int(raw)
        except Exception:
            continue
        if value > 0:
            return value
    return 50


# [P0060b-r5-audit] end

# [P0052b] begin
def _default_tool_thread_count() -> int:
    cpu_count = int(os.cpu_count() or 1)
    return max(1, min(8, cpu_count - 1 if cpu_count > 1 else 1))


def _resolved_thread_count(search_defaults: dict[str, object], key: str, default: int | None = None) -> int:
    fallback = _default_tool_thread_count() if default is None else int(default)
    raw = search_defaults.get(key, fallback)
    try:
        value = int(raw or fallback)
    except Exception:
        value = int(fallback)
    return max(1, value)
# [P0052b] end


# [P315-2] begin
def _resolved_max_alignments_for_tile_screen(search_defaults: dict[str, object]) -> int:
    """Resolve the bowtie2 -k value used for tile-level off-target screening.

    Screening only needs to distinguish "<=1 hit" from ">=2 hits" (see the
    hit_count<=1 gate used downstream); asking bowtie2 for fewer than 2
    alignments per read would make that distinction impossible, so 2 is a
    hard floor regardless of what search_defaults supplies (there is
    currently no UI path that can set this key at all -- see
    docs/algorithm_audit_v2.md).
    """
    resolved = _resolved_thread_count(search_defaults, "max_alignments_for_tile_screen", default=2)
    return max(2, resolved)
# [P315-2] end


def _checkpoint_run_db(conn: sqlite3.Connection) -> None:
    conn.commit()
    busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if busy:
        raise RuntimeError("Run DB checkpoint is busy; finalization cannot proceed")


def _read_tsv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"TSV file is missing: {path}")
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        return [dict(row) for row in reader]



def _seed_target_input_rows(conn: sqlite3.Connection, rows: list[dict[str, str]]) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO target_input (
            target_id,
            target_name,
            length_nt,
            target_status,
            canonical_count,
            ambiguous_count,
            invalid_count,
            sequence
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                str(row["target_id"]),
                str(row["target_name"]),
                int(row["length"]),
                str(row["status"]),
                int(row["canonical_count"]),
                int(row["ambiguous_count"]),
                int(row["invalid_count"]),
                str(row["sequence"]),
            )
            for row in rows
        ],
    )


def _remove_path_if_exists(path: Path) -> None:
    path.unlink(missing_ok=True)


def _cleanup_success_intermediates(output_dir: Path) -> dict[str, list[str]]:
    # [P0075a] begin: debug keep intermediates
    keep_intermediates_raw = str(os.environ.get("SPLIT_PROBE_KEEP_INTERMEDIATES", "") or "").strip().lower()
    keep_intermediates = keep_intermediates_raw in {"1", "true", "yes", "on", "debug"}
    if keep_intermediates:
        kept: list[str] = []
        for name in [
            "targets.tsv",
            "targets.fasta",
            "setup_preview.txt",
            "split_probe_anchor_groups.tsv",
            "split_probe_children.tsv",
            "split_probe_candidates.fasta",
            "split_probe_candidate_summary.json",
            "bowtie2_tile_screen.fasta",
            "bowtie2_tile_alignments.sam",
            "bowtie2_tile_hits.tsv",
            "tile_bowtie_screen.tsv",
            "tile_bowtie_screen_summary.json",
            "bowtie2_result_summary.json",
            "bowtie2_stderr.log",
            "blast_short_shortest_screen.fasta",
            "blast_short_shortest_raw.tsv",
            "blast_short_shortest_expanded.tsv",
            "blast_short_shortest_stderr.log",
            "blast_short_longest_screen.fasta",
            "blast_short_longest_raw.tsv",
            "blast_short_longest_stderr.log",
            "blast_short_backoff_screen.fasta",
            "blast_short_backoff_raw.tsv",
            "blast_short_backoff_stderr.log",
            "blast_short_hits.tsv",
            "half_blast_screen.tsv",
            "half_blast_screen_summary.json",
            "blast_short_result_summary.json",
            "candidate_eval.tsv",
            "candidate_eval_summary.json",
            "candidate_primer3_eval.tsv",
            "candidate_primer3_summary.json",
            "run_context.json",
            "run_db.sqlite3",
            "worker_status.json",
            "worker_phase.json",
            "worker_stdout.log",
            "result_stub.json",
        ]:
            if (output_dir / name).exists():
                kept.append(name)
        return {
            "removed_intermediate_artifacts": [],
            "retained_artifacts": kept,
        }
    # [P0075a] end

    scratch_names = [
        "targets.tsv",
        "targets.fasta",
        "setup_preview.txt",
        "split_probe_anchor_groups.tsv",
        "split_probe_candidates.fasta",
        "split_probe_candidate_summary.json",
        "bowtie2_tile_screen.fasta",
        "bowtie2_tile_alignments.sam",
        "bowtie2_tile_hits.tsv",
        "tile_bowtie_screen.tsv",
        "tile_bowtie_screen_summary.json",
        "bowtie2_result_summary.json",
        "bowtie2_stderr.log",
        "blast_short_shortest_raw.tsv",
        "blast_short_shortest_stderr.log",
        "blast_short_longest_screen.fasta",
        "blast_short_longest_raw.tsv",
        "blast_short_longest_stderr.log",
        "blast_short_backoff_screen.fasta",
        "blast_short_backoff_raw.tsv",
        "blast_short_backoff_stderr.log",
        "blast_short_hits.tsv",
        "half_blast_screen.tsv",
        "half_blast_screen_summary.json",
        "blast_short_result_summary.json",
        "candidate_eval.tsv",
        "candidate_primer3_eval.tsv",
        "candidate_primer3_summary.json",
    ]
    removed: list[str] = []
    kept: list[str] = []

    for name in scratch_names:
        path = output_dir / name
        if path.exists():
            _remove_path_if_exists(path)
            removed.append(name)

    for name in [
        "run_context.json",
        "run_db.sqlite3",
        "worker_status.json",
        "worker_phase.json",
        "worker_stdout.log",
        "result_stub.json",
        "execution_contract.json",
        "split_probe_children.tsv",
        "preblast_tm_first.tsv",
        "preblast_tm_first_summary.json",
        "blast_short_shortest_screen.fasta",
        "blast_short_shortest_expanded.tsv",
        "candidate_eval_summary.json",
    ]:
        if (output_dir / name).exists():
            kept.append(name)

    return {
        "removed_intermediate_artifacts": removed,
        "retained_artifacts": kept,
    }

def _split_query_id(query_id: str) -> tuple[str, str]:
    query = str(query_id).strip()
    if query.endswith("__L"):
        return query[:-3], "L"
    if query.endswith("__R"):
        return query[:-3], "R"
    return query, ""


def _cigar_consumption(cigar: str) -> tuple[int, int]:
    if not re.fullmatch(r'(?:[1-9][0-9]*[MIDNSHP=X])+', str(cigar)):
        raise ValueError('Malformed mapped SAM CIGAR')
    operations = [(int(n), op) for n, op in re.findall(r'([0-9]+)([MIDNSHP=X])', cigar)]
    for i, (_n, op) in enumerate(operations):
        if op == 'H' and i not in (0, len(operations)-1):
            raise ValueError('SAM hard clipping must be terminal')
        if op == 'S' and any(o not in {'H', 'S'} for _, o in operations[:i]) and any(o not in {'H', 'S'} for _, o in operations[i+1:]):
            raise ValueError('SAM soft clipping must be terminal inside optional hard clipping')
    query = sum(n for n, op in operations if op in 'MIS=X')
    reference = sum(n for n, op in operations if op in 'MDN=X')
    if query <= 0 or reference <= 0:
        raise ValueError('Mapped SAM CIGAR must consume query and reference')
    return query, reference


def _cigar_query_consumed(cigar: str) -> int:
    return _cigar_consumption(cigar)[0]


def _sam_optional_nm(fields: list[str]) -> int | None:
    for item in fields[11:]:
        if item.startswith("NM:i:"):
            try:
                return int(item.split(":")[-1])
            except ValueError:
                return None
    return None


def _safe_float(value: object) -> float | None:
    try:
        return float(value)
    except Exception:
        return None



def _initialize_run_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;

        CREATE TABLE IF NOT EXISTS target_input (
            target_id TEXT PRIMARY KEY,
            target_name TEXT NOT NULL,
            length_nt INTEGER NOT NULL,
            target_status TEXT NOT NULL,
            canonical_count INTEGER NOT NULL,
            ambiguous_count INTEGER NOT NULL,
            invalid_count INTEGER NOT NULL,
            sequence TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS anchor_group (
            anchor_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            gap_start_1based INTEGER NOT NULL,
            gap_end_1based INTEGER NOT NULL,
            gap_seq TEXT NOT NULL,
            adaptor_gap_filter_applied INTEGER NOT NULL,
            adaptor_gap_filter_pass INTEGER NOT NULL,
            adaptor_gap_filter_reason TEXT NOT NULL,
            adaptor_5p_spacer_seq TEXT NOT NULL,
            adaptor_3p_spacer_seq TEXT NOT NULL,
            n_children_generated INTEGER NOT NULL,
            n_children_pass_cheap INTEGER NOT NULL,
            n_children_pass_pair INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS child_candidate (
            candidate_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            anchor_id TEXT NOT NULL,
            gap_start_1based INTEGER NOT NULL,
            gap_end_1based INTEGER NOT NULL,
            left_len_nt INTEGER NOT NULL,
            right_len_nt INTEGER NOT NULL,
            left_start_1based INTEGER NOT NULL,
            left_end_1based INTEGER NOT NULL,
            right_start_1based INTEGER NOT NULL,
            right_end_1based INTEGER NOT NULL,
            left_target_seq TEXT NOT NULL,
            right_target_seq TEXT NOT NULL,
            left_seq TEXT NOT NULL,
            right_seq TEXT NOT NULL,
            left_gc_fraction REAL NOT NULL,
            right_gc_fraction REAL NOT NULL,
            left_max_homopolymer_nt INTEGER NOT NULL,
            right_max_homopolymer_nt INTEGER NOT NULL,
            left_pass_gc INTEGER NOT NULL,
            right_pass_gc INTEGER NOT NULL,
            left_pass_homopolymer INTEGER NOT NULL,
            right_pass_homopolymer INTEGER NOT NULL,
            left_pass_canonical INTEGER NOT NULL,
            right_pass_canonical INTEGER NOT NULL,
            left_low_complexity_score REAL NOT NULL,
            right_low_complexity_score REAL NOT NULL,
            left_pass_low_complexity INTEGER NOT NULL,
            right_pass_low_complexity INTEGER NOT NULL,
            left_repeat_motif TEXT NOT NULL,
            right_repeat_motif TEXT NOT NULL,
            left_repeat_copy_count INTEGER NOT NULL,
            right_repeat_copy_count INTEGER NOT NULL,
            left_pass_repeat_motif INTEGER NOT NULL,
            right_pass_repeat_motif INTEGER NOT NULL,
            pass_cheap INTEGER NOT NULL,
            pass_pair INTEGER NOT NULL,
            reject_reason TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS search_hit_raw (
            search_hit_pk INTEGER PRIMARY KEY AUTOINCREMENT,
            tool TEXT NOT NULL,
            query_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            query_side TEXT NOT NULL,
            reference_name TEXT NOT NULL,
            position_1based INTEGER,
            position_0based INTEGER,
            end_1based INTEGER,
            strand TEXT,
            mapq INTEGER,
            cigar TEXT,
            alignment_length INTEGER,
            percent_identity REAL,
            mismatch_count INTEGER,
            gapopen_count INTEGER,
            query_start_1based INTEGER,
            query_end_1based INTEGER,
            evalue REAL,
            bitscore REAL,
            full_length_match INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS tile_bowtie_screen (
            tile_group_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            anchor_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            left_len_nt INTEGER NOT NULL,
            right_len_nt INTEGER NOT NULL,
            gap_nt INTEGER NOT NULL,
            tile_len_nt INTEGER NOT NULL,
            tile_hit_count INTEGER NOT NULL,
            tile_pass INTEGER NOT NULL,
            screening_status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS half_blast_screen (
            half_group_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            anchor_id TEXT NOT NULL,
            query_side TEXT NOT NULL,
            shortest_len_nt INTEGER NOT NULL,
            longest_len_nt INTEGER NOT NULL,
            shortest_hit_count INTEGER NOT NULL,
            shortest_pass INTEGER NOT NULL,
            longest_hit_count INTEGER NOT NULL,
            longest_pass INTEGER NOT NULL,
            safe_max_len_nt INTEGER NOT NULL,
            backoff_test_count INTEGER NOT NULL,
            screening_stage TEXT NOT NULL,
            screening_status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidate_eval (
            candidate_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            anchor_id TEXT NOT NULL,
            left_len_nt INTEGER NOT NULL,
            right_len_nt INTEGER NOT NULL,
            pass_cheap INTEGER NOT NULL,
            pass_pair INTEGER NOT NULL,
            screening_eligible INTEGER NOT NULL,
            screening_complete INTEGER NOT NULL,
            bowtie_hit_count INTEGER NOT NULL,
            bowtie_full_length_hit_count INTEGER NOT NULL,
            tile_screen_pass INTEGER NOT NULL,
            left_safe_max_len_nt INTEGER NOT NULL,
            right_safe_max_len_nt INTEGER NOT NULL,
            left_shortest_hit_count INTEGER NOT NULL,
            right_shortest_hit_count INTEGER NOT NULL,
            left_longest_hit_count INTEGER NOT NULL,
            right_longest_hit_count INTEGER NOT NULL,
            left_screen_pass INTEGER NOT NULL,
            right_screen_pass INTEGER NOT NULL,
            blast_screen_pass INTEGER NOT NULL,
            stage_a_tm_eligible INTEGER NOT NULL DEFAULT 1,
            blast_required INTEGER NOT NULL DEFAULT 1,
            blast_executed INTEGER NOT NULL DEFAULT 1,
            screening_state TEXT NOT NULL DEFAULT 'UNKNOWN_LEGACY',
            aggregate_hit_count INTEGER NOT NULL,
            min_mismatch_count INTEGER,
            off_target_risk_flag INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidate_primer3_eval (
            candidate_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            anchor_id TEXT NOT NULL,
            pair_scope TEXT NOT NULL,
            screen_pass INTEGER NOT NULL,
            eval_status TEXT NOT NULL,
            eval_message TEXT NOT NULL,
            primer3_profile_id TEXT NOT NULL,
            adaptor_5p_asset_id TEXT NOT NULL,
            adaptor_3p_asset_id TEXT NOT NULL,
            left_probe_seq TEXT NOT NULL,
            right_probe_seq TEXT NOT NULL,
            left_augmented_seq TEXT NOT NULL,
            right_augmented_seq TEXT NOT NULL,
            base_left_tm REAL,
            base_right_tm REAL,
            base_left_self_any_th REAL,
            base_left_self_end_th REAL,
            base_left_hairpin_th REAL,
            base_right_self_any_th REAL,
            base_right_self_end_th REAL,
            base_right_hairpin_th REAL,
            base_pair_compl_any_th REAL,
            base_pair_compl_end_th REAL,
            primer3_penalty REAL NOT NULL,
            primer3_metrics_valid INTEGER,
            primer3_tm_valid INTEGER
        );

        CREATE TABLE IF NOT EXISTS display_candidate_subset (
            candidate_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            rank_index INTEGER NOT NULL,
            tile_start_1based INTEGER NOT NULL,
            tile_end_1based INTEGER NOT NULL,
            primer3_penalty REAL NOT NULL,
            selection_score REAL,
            eligible_for_ranking INTEGER NOT NULL DEFAULT 1,
            score_contract_version TEXT,
            selection_reason TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidate_score (
            candidate_id TEXT PRIMARY KEY,
            target_id TEXT NOT NULL,
            eligible_for_ranking INTEGER NOT NULL,
            selection_score REAL,
            structure_adjusted_score REAL,
            structure_status TEXT NOT NULL DEFAULT 'not_requested',
            structure_status_reason TEXT,
            tm_component_score REAL,
            primer3_component_score REAL,
            repeat_component_score REAL,
            structure_component_score REAL,
            component_weights_json TEXT NOT NULL DEFAULT '{}',
            normalization_params_json TEXT NOT NULL DEFAULT '{}',
            score_contract_version TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'pre_structure'
        );

        CREATE TABLE IF NOT EXISTS provenance_run_identity (
            run_id TEXT PRIMARY KEY,
            app_version TEXT NOT NULL,
            git_commit TEXT NOT NULL,
            git_tree TEXT NOT NULL,
            git_dirty_state TEXT NOT NULL,
            package_version TEXT NOT NULL,
            python_version TEXT NOT NULL,
            platform TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            provenance_schema_version TEXT NOT NULL,
            f5_specificity_contract_version TEXT NOT NULL,
            f5_approx_policy_status TEXT NOT NULL,
            source_identity_status TEXT NOT NULL,
            notes_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS provenance_tool_identity (
            run_id TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            tool_role TEXT NOT NULL,
            resolved_path TEXT NOT NULL,
            version_text TEXT NOT NULL,
            version_command TEXT NOT NULL,
            version_sha256 TEXT NOT NULL,
            capture_status TEXT NOT NULL,
            capture_error TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (run_id, tool_name, tool_role)
        );

        CREATE TABLE IF NOT EXISTS provenance_reference_identity (
            run_id TEXT NOT NULL,
            resource_role TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            display_name TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            source_size_bytes INTEGER NOT NULL DEFAULT 0,
            sequence_count INTEGER,
            total_bases INTEGER,
            build_artifact_prefix TEXT NOT NULL DEFAULT '',
            build_artifact_manifest_sha256 TEXT NOT NULL DEFAULT '',
            build_command TEXT NOT NULL DEFAULT '',
            build_tool_name TEXT NOT NULL DEFAULT '',
            build_tool_version TEXT NOT NULL DEFAULT '',
            capture_status TEXT NOT NULL,
            notes_json TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (run_id, resource_role, resource_id)
        );

        CREATE TABLE IF NOT EXISTS provenance_file_manifest (
            run_id TEXT NOT NULL,
            artifact_role TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            created_or_finalized_at_utc TEXT NOT NULL,
            storage_class TEXT NOT NULL,
            retention_policy TEXT NOT NULL,
            capture_status TEXT NOT NULL,
            PRIMARY KEY (run_id, artifact_role, relative_path)
        );

        CREATE TABLE IF NOT EXISTS provenance_search_evidence (
            run_id TEXT NOT NULL,
            phase TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            query_class TEXT NOT NULL,
            command_json TEXT NOT NULL,
            parameters_json TEXT NOT NULL,
            raw_artifact_role TEXT NOT NULL,
            raw_artifact_sha256 TEXT NOT NULL,
            parsed_row_count INTEGER NOT NULL DEFAULT 0,
            capture_policy TEXT NOT NULL,
            capture_status TEXT NOT NULL,
            omission_reason TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (run_id, phase, tool_name, query_class, raw_artifact_role)
        );

        CREATE TABLE IF NOT EXISTS provenance_candidate_trace (
            run_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            generation_parameters_json TEXT NOT NULL DEFAULT '{}',
            bowtie2_summary_json TEXT NOT NULL DEFAULT '{}',
            blast_summary_json TEXT NOT NULL DEFAULT '{}',
            primer3_summary_json TEXT NOT NULL DEFAULT '{}',
            specificity_summary_json TEXT NOT NULL DEFAULT '{}',
            filter_decision TEXT NOT NULL DEFAULT '',
            filter_reasons_json TEXT NOT NULL DEFAULT '[]',
            score_contract_version TEXT NOT NULL DEFAULT '',
            rank_index INTEGER,
            selection_reason TEXT NOT NULL DEFAULT '',
            trace_status TEXT NOT NULL,
            PRIMARY KEY (run_id, candidate_id)
        );

        CREATE TABLE IF NOT EXISTS provenance_export_trace (
            run_id TEXT NOT NULL,
            export_id TEXT NOT NULL,
            export_type TEXT NOT NULL,
            export_path TEXT NOT NULL,
            export_sha256 TEXT NOT NULL,
            source_candidate_ids_json TEXT NOT NULL DEFAULT '[]',
            transform_contract_version TEXT NOT NULL DEFAULT '',
            adaptor_identity_json TEXT NOT NULL DEFAULT '{}',
            plate_manifest_sha256 TEXT NOT NULL DEFAULT '',
            created_at_utc TEXT NOT NULL,
            PRIMARY KEY (run_id, export_id)
        );

        CREATE INDEX IF NOT EXISTS idx_search_hit_raw_candidate_id
            ON search_hit_raw(candidate_id);

        CREATE INDEX IF NOT EXISTS idx_search_hit_raw_tool
            ON search_hit_raw(tool);
        """
    )
    _ensure_columns(conn, "candidate_eval", {
        "stage_a_tm_eligible": "INTEGER NOT NULL DEFAULT 1",
        "blast_required": "INTEGER NOT NULL DEFAULT 1",
        "blast_executed": "INTEGER NOT NULL DEFAULT 1",
        "screening_state": "TEXT NOT NULL DEFAULT 'UNKNOWN_LEGACY'",
    })
    _ensure_columns(conn, "candidate_primer3_eval", {
        "screening_state": "TEXT NOT NULL DEFAULT 'UNKNOWN_LEGACY'",
    })
    return conn


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _seed_text(row: dict[str, object], key: str, *, allow_empty: bool = False) -> str:
    value = row[key]
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"Invalid seed text {key}={value!r}")
    return value


def _seed_int(
    row: dict[str, object],
    key: str,
    *,
    minimum: int = 0,
    maximum: int | None = None,
) -> int:
    value = row[key]
    if (type(value) is not int or value < minimum
            or (maximum is not None and value > maximum)):
        raise ValueError(f"Invalid seed integer {key}={value!r}")
    return value


def _seed_number(
    row: dict[str, object],
    key: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    value = row[key]
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not minimum <= value <= maximum):
        raise ValueError(f"Invalid seed number {key}={value!r}")
    return float(value)


def _validate_seed_candidate_batch(
    conn: sqlite3.Connection,
    *,
    anchor_rows: list[dict[str, object]],
    child_rows: list[dict[str, object]],
) -> None:
    target_ids = {str(row[0]) for row in conn.execute("SELECT target_id FROM target_input")}
    anchor_ids: set[str] = set()
    anchors: dict[str, dict[str, object]] = {}
    dna_alphabet = set("ACGTRYSWKMBDHVN")

    for row in anchor_rows:
        anchor_id = _seed_text(row, "anchor_id")
        target_id = _seed_text(row, "target_id")
        if anchor_id in anchor_ids:
            raise ValueError(f"Duplicate anchor_id in seed batch: {anchor_id}")
        if target_id not in target_ids:
            raise ValueError(f"Seed anchor references unknown target_id: {target_id}")
        anchor_ids.add(anchor_id)
        anchors[anchor_id] = row
        start = _seed_int(row, "gap_start_1based", minimum=1)
        end = _seed_int(row, "gap_end_1based", minimum=start)
        gap_seq = _seed_text(row, "gap_seq")
        if len(gap_seq) != end - start + 1 or not set(gap_seq.upper()) <= dna_alphabet:
            raise ValueError(f"Invalid seed gap sequence for anchor_id={anchor_id!r}")
        for key in ("adaptor_gap_filter_applied", "adaptor_gap_filter_pass"):
            _seed_int(row, key, maximum=1)
        for key in ("adaptor_gap_filter_reason", "adaptor_5p_spacer_seq", "adaptor_3p_spacer_seq"):
            value = _seed_text(row, key, allow_empty=True)
            if key.endswith("spacer_seq") and value and not set(value.upper()) <= set("ACGT"):
                raise ValueError(f"Invalid adaptor spacer sequence {key}={value!r}")
        generated = _seed_int(row, "n_children_generated")
        passed_cheap = _seed_int(row, "n_children_pass_cheap")
        passed_pair = _seed_int(row, "n_children_pass_pair")
        if not passed_pair <= passed_cheap <= generated:
            raise ValueError(f"Invalid child counts for anchor_id={anchor_id!r}")

    child_ids: set[str] = set()
    children_by_anchor = Counter()
    cheap_by_anchor = Counter()
    pair_by_anchor = Counter()
    for row in child_rows:
        candidate_id = _seed_text(row, "candidate_id")
        target_id = _seed_text(row, "target_id")
        anchor_id = _seed_text(row, "anchor_id")
        if candidate_id in child_ids:
            raise ValueError(f"Duplicate candidate_id in seed batch: {candidate_id}")
        child_ids.add(candidate_id)
        anchor = anchors.get(anchor_id)
        if anchor is None:
            raise ValueError(f"Seed child references unknown anchor_id: {anchor_id}")
        if target_id != anchor["target_id"]:
            raise ValueError(f"Seed child target mismatch for anchor_id={anchor_id!r}")
        gap_start = _seed_int(row, "gap_start_1based", minimum=1)
        gap_end = _seed_int(row, "gap_end_1based", minimum=gap_start)
        if (gap_start, gap_end) != (anchor["gap_start_1based"], anchor["gap_end_1based"]):
            raise ValueError(f"Seed child gap mismatch for anchor_id={anchor_id!r}")
        left_len = _seed_int(row, "left_len_nt", minimum=1)
        right_len = _seed_int(row, "right_len_nt", minimum=1)
        left_start = _seed_int(row, "left_start_1based", minimum=1)
        left_end = _seed_int(row, "left_end_1based", minimum=left_start)
        right_start = _seed_int(row, "right_start_1based", minimum=1)
        right_end = _seed_int(row, "right_end_1based", minimum=right_start)
        if (left_end - left_start + 1 != left_len or right_end - right_start + 1 != right_len
                or left_end != gap_start - 1 or right_start != gap_end + 1):
            raise ValueError(f"Invalid closed coordinate equations for candidate_id={candidate_id!r}")
        for side, length in (("left", left_len), ("right", right_len)):
            target_seq = _seed_text(row, f"{side}_target_seq")
            sequence = _seed_text(row, f"{side}_seq")
            if (len(target_seq) != length or len(sequence) != length
                    or not set(target_seq.upper()) <= dna_alphabet
                    or not set(sequence.upper()) <= dna_alphabet
                    or sequence.upper() != _reverse_complement(target_seq)):
                raise ValueError(f"Invalid {side} sequence contract for candidate_id={candidate_id!r}")
            _seed_number(row, f"{side}_gc_fraction", minimum=0.0, maximum=1.0)
            _seed_number(row, f"{side}_low_complexity_score", minimum=0.0, maximum=4.0)
            _seed_int(row, f"{side}_max_homopolymer_nt")
            _seed_int(row, f"{side}_repeat_copy_count")
            motif = _seed_text(row, f"{side}_repeat_motif", allow_empty=True)
            if motif and (len(motif) not in (2, 3, 4) or not set(motif.upper()) <= set("ACGT")):
                raise ValueError(f"Invalid {side} repeat motif for candidate_id={candidate_id!r}")
            for suffix in ("pass_gc", "pass_homopolymer", "pass_canonical",
                           "pass_low_complexity", "pass_repeat_motif"):
                _seed_int(row, f"{side}_{suffix}", maximum=1)
        pass_cheap = _seed_int(row, "pass_cheap", maximum=1)
        pass_pair = _seed_int(row, "pass_pair", maximum=1)
        _seed_text(row, "reject_reason", allow_empty=True)
        if pass_pair > pass_cheap:
            raise ValueError(f"pass_pair requires pass_cheap for candidate_id={candidate_id!r}")
        children_by_anchor[anchor_id] += 1
        cheap_by_anchor[anchor_id] += pass_cheap
        pair_by_anchor[anchor_id] += pass_pair

    for anchor_id, row in anchors.items():
        observed = (
            children_by_anchor[anchor_id], cheap_by_anchor[anchor_id], pair_by_anchor[anchor_id]
        )
        declared = (
            row["n_children_generated"], row["n_children_pass_cheap"], row["n_children_pass_pair"]
        )
        if observed != declared:
            raise ValueError(
                f"Seed anchor child-count mismatch for anchor_id={anchor_id!r}: "
                f"declared={declared!r}, observed={observed!r}"
            )

    for table, key, values in (
        ("anchor_group", "anchor_id", anchor_ids),
        ("child_candidate", "candidate_id", child_ids),
    ):
        for value in values:
            if conn.execute(f"SELECT 1 FROM {table} WHERE {key} = ?", (value,)).fetchone():
                raise ValueError(f"Seed collision in {table}: {key}={value!r}")


def _seed_run_db_candidates(
    conn: sqlite3.Connection,
    *,
    anchor_rows: list[dict[str, object]],
    child_rows: list[dict[str, object]],
) -> None:
    _validate_seed_candidate_batch(conn, anchor_rows=anchor_rows, child_rows=child_rows)
    if not conn.in_transaction:
        conn.execute("BEGIN")
    conn.execute("SAVEPOINT seed_candidate_batch")
    try:
        _seed_run_db_candidates_unchecked(
            conn, anchor_rows=anchor_rows, child_rows=child_rows,
        )
    except Exception:
        conn.execute("ROLLBACK TO seed_candidate_batch")
        conn.execute("RELEASE seed_candidate_batch")
        raise
    conn.execute("RELEASE seed_candidate_batch")


def _seed_run_db_candidates_unchecked(
    conn: sqlite3.Connection,
    *,
    anchor_rows: list[dict[str, object]],
    child_rows: list[dict[str, object]],
) -> None:
    conn.executemany(
        """
        INSERT INTO anchor_group (
            anchor_id,
            target_id,
            gap_start_1based,
            gap_end_1based,
            gap_seq,
            adaptor_gap_filter_applied,
            adaptor_gap_filter_pass,
            adaptor_gap_filter_reason,
            adaptor_5p_spacer_seq,
            adaptor_3p_spacer_seq,
            n_children_generated,
            n_children_pass_cheap,
            n_children_pass_pair
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                str(row["anchor_id"]),
                str(row["target_id"]),
                int(row["gap_start_1based"]),
                int(row["gap_end_1based"]),
                str(row["gap_seq"]),
                int(row["adaptor_gap_filter_applied"]),
                int(row["adaptor_gap_filter_pass"]),
                str(row["adaptor_gap_filter_reason"]),
                str(row["adaptor_5p_spacer_seq"]),
                str(row["adaptor_3p_spacer_seq"]),
                int(row["n_children_generated"]),
                int(row["n_children_pass_cheap"]),
                int(row["n_children_pass_pair"]),
            )
            for row in anchor_rows
        ],
    )

    conn.executemany(
        """
        INSERT INTO child_candidate (
            candidate_id,
            target_id,
            anchor_id,
            gap_start_1based,
            gap_end_1based,
            left_len_nt,
            right_len_nt,
            left_start_1based,
            left_end_1based,
            right_start_1based,
            right_end_1based,
            left_target_seq,
            right_target_seq,
            left_seq,
            right_seq,
            left_gc_fraction,
            right_gc_fraction,
            left_max_homopolymer_nt,
            right_max_homopolymer_nt,
            left_pass_gc,
            right_pass_gc,
            left_pass_homopolymer,
            right_pass_homopolymer,
            left_pass_canonical,
            right_pass_canonical,
            left_low_complexity_score,
            right_low_complexity_score,
            left_pass_low_complexity,
            right_pass_low_complexity,
            left_repeat_motif,
            right_repeat_motif,
            left_repeat_copy_count,
            right_repeat_copy_count,
            left_pass_repeat_motif,
            right_pass_repeat_motif,
            pass_cheap,
            pass_pair,
            reject_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                str(row["candidate_id"]),
                str(row["target_id"]),
                str(row["anchor_id"]),
                int(row["gap_start_1based"]),
                int(row["gap_end_1based"]),
                int(row["left_len_nt"]),
                int(row["right_len_nt"]),
                int(row["left_start_1based"]),
                int(row["left_end_1based"]),
                int(row["right_start_1based"]),
                int(row["right_end_1based"]),
                str(row["left_target_seq"]),
                str(row["right_target_seq"]),
                str(row["left_seq"]),
                str(row["right_seq"]),
                float(row["left_gc_fraction"]),
                float(row["right_gc_fraction"]),
                int(row["left_max_homopolymer_nt"]),
                int(row["right_max_homopolymer_nt"]),
                int(row["left_pass_gc"]),
                int(row["right_pass_gc"]),
                int(row["left_pass_homopolymer"]),
                int(row["right_pass_homopolymer"]),
                int(row["left_pass_canonical"]),
                int(row["right_pass_canonical"]),
                float(row["left_low_complexity_score"]),
                float(row["right_low_complexity_score"]),
                int(row["left_pass_low_complexity"]),
                int(row["right_pass_low_complexity"]),
                str(row["left_repeat_motif"]),
                str(row["right_repeat_motif"]),
                int(row["left_repeat_copy_count"]),
                int(row["right_repeat_copy_count"]),
                int(row["left_pass_repeat_motif"]),
                int(row["right_pass_repeat_motif"]),
                int(row["pass_cheap"]),
                int(row["pass_pair"]),
                str(row.get("reject_reason", "")),
            )
            for row in child_rows
        ],
    )


def _build_search_hit_records(
    *,
    tool: str,
    hits: list[dict[str, object]],
    child_by_candidate: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for hit in hits:
        query_id = str(hit.get("target_id", "") or "").strip()
        candidate_id, query_side = _split_query_id(query_id)
        candidate_row = child_by_candidate.get(candidate_id)
        if candidate_row is None:
            continue

        if tool == "bowtie2":
            expected_len = int(candidate_row["left_len_nt"]) if query_side == "L" else int(candidate_row["right_len_nt"])
            query_length = int(hit.get("query_length", 0) or 0)
            full_length_match = int(query_length == expected_len and int(hit.get("query_consumed_length", 0) or 0) == expected_len)
            row = {
                "tool": tool,
                "query_id": query_id,
                "candidate_id": candidate_id,
                "query_side": query_side,
                "reference_name": str(hit.get("reference_name", "") or ""),
                "position_1based": int(hit.get("position_1based", 0) or 0),
                "position_0based": int(hit.get("position_0based", 0) or 0),
                "end_1based": int(hit.get("end_1based", 0) or 0),
                "strand": str(hit.get("strand", "") or ""),
                "mapq": int(hit.get("mapq", 0) or 0),
                "cigar": str(hit.get("cigar", "") or ""),
                "alignment_length": int(hit.get("query_consumed_length", 0) or 0),
                "percent_identity": None,
                "mismatch_count": hit.get("mismatch_count", None),
                "gapopen_count": None,
                "query_start_1based": 1 if query_length > 0 else None,
                "query_end_1based": query_length if query_length > 0 else None,
                "evalue": None,
                "bitscore": None,
                "full_length_match": full_length_match,
            }
        else:
            expected_len = int(candidate_row["left_len_nt"]) if query_side == "L" else int(candidate_row["right_len_nt"])
            query_start = int(hit.get("query_start_1based", 0) or 0)
            query_end = int(hit.get("query_end_1based", 0) or 0)
            alignment_length = int(hit.get("alignment_length", 0) or 0)
            full_length_match = int(query_start == 1 and query_end == expected_len and alignment_length == expected_len)
            end_1based = int(hit.get("end_1based", 0) or 0)
            row = {
                "tool": tool,
                "query_id": query_id,
                "candidate_id": candidate_id,
                "query_side": query_side,
                "reference_name": str(hit.get("reference_name", "") or ""),
                "position_1based": int(hit.get("start_1based", 0) or 0),
                "position_0based": int(hit.get("start_1based", 1) or 1) - 1,
                "end_1based": end_1based,
                "strand": str(hit.get("strand", "") or ""),
                "mapq": None,
                "cigar": None,
                "alignment_length": alignment_length,
                "percent_identity": _safe_float(hit.get("percent_identity")),
                "mismatch_count": int(hit.get("mismatch_count", 0) or 0),
                "gapopen_count": int(hit.get("gapopen_count", 0) or 0),
                "query_start_1based": query_start,
                "query_end_1based": query_end,
                "evalue": _safe_float(hit.get("evalue")),
                "bitscore": _safe_float(hit.get("bitscore")),
                "full_length_match": full_length_match,
            }
        rows.append(row)
    return rows


def _writer_int(row, key, minimum=0, maximum=None, *, nullable=False):
    value = row[key]
    if nullable and value is None:
        return
    if (type(value) is not int or value < minimum
            or (maximum is not None and value > maximum)):
        raise ValueError(f"Invalid writer integer {key}={value!r}")


def _writer_text(row, *keys, allow_empty=False):
    for key in keys:
        value = row[key]
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            raise ValueError(f"Invalid writer text {key}={value!r}")


def _writer_identity(
    conn,
    row,
    *,
    candidate=False,
    require_anchor=True,
    standalone=False,
):
    table, key = ('child_candidate', 'candidate_id') if candidate else ('anchor_group', 'anchor_id')
    fields = ('target_id', 'anchor_id') if candidate and require_anchor else ('target_id',)
    if standalone:
        tables = {
            str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        parent_count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if table in tables else 0
        run_count = conn.execute("SELECT count(*) FROM provenance_run_identity").fetchone()[0] if "provenance_run_identity" in tables else 0
        if parent_count or run_count:
            raise ValueError("Standalone writer mode requires no production ancestry")
        return
    parent = conn.execute(
        f"SELECT {', '.join(fields)} FROM {table} WHERE {key} = ?", (row[key],)
    ).fetchone()
    if parent is None:
        raise ValueError(f"Writer parent is missing for {key}={row[key]!r}")
    if tuple(row[field] for field in fields) != tuple(parent):
        raise ValueError(f"Writer identity mismatch for {key}={row[key]!r}")


def _insert_search_hit_records(
    conn: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    for row in rows:
        _writer_text(row, 'tool', 'query_id', 'candidate_id', 'reference_name')
        _writer_text(row, 'query_side', allow_empty=True)
        _writer_int(row, 'full_length_match', maximum=1)
        for key in ('position_1based', 'end_1based', 'alignment_length',
                    'query_start_1based', 'query_end_1based'):
            _writer_int(row, key, minimum=1, nullable=True)
        for key in ('position_0based', 'mapq', 'mismatch_count', 'gapopen_count'):
            _writer_int(row, key, nullable=True)
        for key in ('percent_identity', 'evalue', 'bitscore'):
            value = row[key]
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError(f"Invalid raw measurement {key}={value!r}")
        if row['percent_identity'] is not None and not 0 <= row['percent_identity'] <= 100:
            raise ValueError('Invalid raw percent_identity')
        if row['evalue'] is not None and row['evalue'] < 0:
            raise ValueError('Invalid raw evalue')
        if row['strand'] not in (None, '+', '-', 'plus', 'minus'):
            raise ValueError('Invalid raw strand')
        if row['cigar'] is not None:
            _writer_text(row, 'cigar', allow_empty=True)
        if (row['position_1based'] is not None and row['position_0based'] is not None
                and row['position_1based'] != row['position_0based'] + 1):
            raise ValueError('Inconsistent raw position conventions')
        if standalone:
            _writer_identity(conn, row, candidate=True, standalone=True)
        elif conn.execute(
            "SELECT 1 FROM child_candidate WHERE candidate_id = ?", (row["candidate_id"],)
        ).fetchone() is None:
            raise ValueError(f"Writer parent is missing for candidate_id={row['candidate_id']!r}")
    # Raw HSP duplicates are evidence, not candidate-key conflicts.
    _execute_score_batch(conn,
        """
        INSERT INTO search_hit_raw (
            tool,
            query_id,
            candidate_id,
            query_side,
            reference_name,
            position_1based,
            position_0based,
            end_1based,
            strand,
            mapq,
            cigar,
            alignment_length,
            percent_identity,
            mismatch_count,
            gapopen_count,
            query_start_1based,
            query_end_1based,
            evalue,
            bitscore,
            full_length_match
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["tool"],
                row["query_id"],
                row["candidate_id"],
                row["query_side"],
                row["reference_name"],
                row["position_1based"],
                row["position_0based"],
                row["end_1based"],
                row["strand"],
                row["mapq"],
                row["cigar"],
                row["alignment_length"],
                row["percent_identity"],
                row["mismatch_count"],
                row["gapopen_count"],
                row["query_start_1based"],
                row["query_end_1based"],
                row["evalue"],
                row["bitscore"],
                row["full_length_match"],
            )
            for row in rows
        ],
    )


def _record_run_identity_provenance(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    run_context: dict[str, object],
) -> None:
    source_identity = _runtime_source_identity()
    source_digest = _executed_source_digest()
    optimization_flags = _optimization_flags(run_context)
    notes = {
        "run_context_keys": sorted(str(key) for key in run_context.keys()),
        "source_identity_errors": source_identity.get("capture_errors", []),
        "executed_source_digest": source_digest,
        "optimization_flags": optimization_flags,
        "installed_metadata_matches_source": _installed_package_version() == _read_package_version(),
        "screening_reference_intent": "genomic_nucleotide",
        "locus_on_target_approx_policy": "AUTHOR_APPROVED_RETURNED_HSP_COUNT_ONLY",
    }
    conn.execute(
        """
        INSERT OR REPLACE INTO provenance_run_identity (
            run_id,
            app_version,
            git_commit,
            git_tree,
            git_dirty_state,
            package_version,
            python_version,
            platform,
            created_at_utc,
            provenance_schema_version,
            f5_specificity_contract_version,
            f5_approx_policy_status,
            source_identity_status,
            notes_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            _read_package_version(),
            str(source_identity.get("git_commit") or ""),
            str(source_identity.get("git_tree") or ""),
            str(source_identity.get("git_dirty_state") or "UNKNOWN"),
            _installed_package_version(),
            sys.version.split()[0],
            platform.platform(),
            _utc_now(),
            PROVENANCE_SCHEMA_VERSION,
            F5_EXACT_COMPAT_POLICY_VERSION,
            F5_APPROX_POLICY_STATUS,
            str(source_identity.get("source_identity_status") or "PARTIAL"),
            _json_text(notes),
        ),
    )


def _write_execution_contract(
    output_dir: Path,
    *,
    run_id: str,
    run_context: dict[str, object],
    candidate_eval_rows: list[dict[str, object]],
) -> Path:
    stage_state_counts: dict[str, int] = {}
    for row in candidate_eval_rows:
        state = str(row.get("screening_state") or row.get("blast_screen_status") or "UNKNOWN_LEGACY")
        stage_state_counts[state] = stage_state_counts.get(state, 0) + 1
    identity = json.loads((output_dir / "run_identity.json").read_text())
    payload = {
        "schema": "SPD_EXECUTION_CONTRACT_V2",
        "run_id": run_id,
        "trust_boundary": (
            "Verifies consistency among manifest-bound execution artifacts; "
            "does not authenticate an attacker who can rewrite all artifacts and trust anchors."
        ),
        "request_identity": _safe_file_identity(output_dir / "run_context.json"),
        "optimization_contract": _optimization_flags(run_context),
        "source_identity": {
            "schema": identity.get("source_identity_scheme"),
            "identity_scheme": identity.get("identity_scheme"),
            "installation_mode": identity.get("installation_mode"),
            "git_commit": identity.get("git_commit"),
            "git_tree": identity.get("git_tree"),
            "git_dirty_state": identity.get("git_dirty_state"),
            "python_executable": identity.get("python_executable"),
            "package_version": identity.get("package_version"),
            "package_metadata": identity.get("package_metadata"),
            "package_digest": identity.get("package_digest"),
            "executed_source_digest": identity.get("executed_source_digest"),
        },
        "stage_a_input": _safe_file_identity(output_dir / "split_probe_children.tsv"),
        "stage_a_output": {
            "tsv": _safe_file_identity(output_dir / "preblast_tm_first.tsv"),
            "summary": _safe_file_identity(output_dir / "preblast_tm_first_summary.json"),
        },
        "blast_query_ownership": {
            "query_fasta": _safe_file_identity(output_dir / "blast_short_shortest_screen.fasta"),
            "decisions": _safe_file_identity(output_dir / "blast_locus_decisions.json"),
            "raw_search_evidence": _safe_file_identity(output_dir / "raw_search_evidence.json"),
        },
        "candidate_screening_state": {
            "table": "candidate_eval",
            "allowed_states": [
                "NOT_SCREENED_TM_INELIGIBLE",
                "SCREENED_PASS",
                "SCREENED_REJECT",
                "NOT_SCREENED_OTHER",
                "UNKNOWN_LEGACY",
            ],
            "counts": stage_state_counts,
        },
    }
    path = output_dir / "execution_contract.json"
    atomic_json(path, payload)
    return path


def _record_tool_identity_provenance(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    tool_name: str,
    tool_role: str,
    executable: str,
    version_args: list[str],
) -> None:
    identity = _tool_version_capture(executable, version_args)
    conn.execute(
        """
        INSERT OR REPLACE INTO provenance_tool_identity (
            run_id,
            tool_name,
            tool_role,
            resolved_path,
            version_text,
            version_command,
            version_sha256,
            capture_status,
            capture_error
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            tool_name,
            tool_role,
            str(identity["resolved_path"]),
            str(identity["version_text"]),
            str(identity["version_command"]),
            str(identity["version_sha256"]),
            str(identity["capture_status"]),
            str(identity["capture_error"]),
        ),
    )


def _record_reference_identity_provenance(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    run_context: dict[str, object],
    targets_fasta: Path,
    bowtie2_index_prefix: str,
    blast_db_prefix: str,
    reference_snapshot: dict | None = None,
) -> None:
    target_identity = _safe_file_identity(targets_fasta)
    conn.execute(
        """
        INSERT OR REPLACE INTO provenance_reference_identity (
            run_id, resource_role, resource_id, display_name, source_path,
            source_sha256, source_size_bytes, sequence_count, total_bases,
            build_artifact_prefix, build_artifact_manifest_sha256, build_command,
            build_tool_name, build_tool_version, capture_status, notes_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            "target_input_fasta",
            "targets.fasta",
            "targets.fasta",
            str(targets_fasta),
            str(target_identity["sha256"]),
            int(target_identity["size_bytes"]),
            None,
            None,
            "",
            "",
            "",
            "",
            "",
            str(target_identity["capture_status"]),
            _json_text({"source": "run_output"}),
        ),
    )

    for role, prefix in (("bowtie2_index", bowtie2_index_prefix), ("blast_db", blast_db_prefix)):
        captured = (reference_snapshot or {}).get(role)
        manifest = captured["components"] if captured else _component_manifest_for_prefix(prefix, role)
        missing_components = captured["missing_core_components"] if captured else _missing_reference_components(role, prefix)
        manifest_text = _json_text(manifest)
        conn.execute(
            """
            INSERT OR REPLACE INTO provenance_reference_identity (
                run_id, resource_role, resource_id, display_name, source_path,
                source_sha256, source_size_bytes, sequence_count, total_bases,
                build_artifact_prefix, build_artifact_manifest_sha256, build_command,
                build_tool_name, build_tool_version, capture_status, notes_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                role,
                str(prefix),
                Path(str(prefix)).name,
                str(prefix),
                "",  # A selected genome digest does not prove index build ancestry.
                0,
                None,
                None,
                str(prefix),
                _sha256_text(manifest_text) if manifest else "",
                "",
                "",
                "",
                "CAPTURED" if manifest and not missing_components else "PARTIAL",
                _json_text({"component_manifest": manifest, "build_provenance_status": "LEGACY_NOT_RECORDED",
                            "declared_genome_sha256": run_context.get("genome_fasta_sha256") or run_context.get("genome_fasta_sha256_snapshot") or "",
                            "source_linkage_status": "UNAVAILABLE", "missing_core_components": missing_components,
                            "component_completeness": "MISSING_CORE_COMPONENTS" if missing_components else "CORE_COMPONENTS_PRESENT"}),
            ),
        )


def _record_file_manifest(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    output_dir: Path,
    artifact_role: str,
    path: Path,
    storage_class: str = "run_file",
    retention_policy: str = "active",
    capture_status: str | None = None,
) -> None:
    identity = _safe_file_identity(path)
    try:
        relative_path = str(path.resolve().relative_to(output_dir.resolve()))
    except Exception:
        relative_path = str(path)
    conn.execute(
        """
        INSERT OR REPLACE INTO provenance_file_manifest (
            run_id, artifact_role, relative_path, sha256, size_bytes,
            created_or_finalized_at_utc, storage_class, retention_policy, capture_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            artifact_role,
            relative_path,
            str(identity["sha256"]),
            int(identity["size_bytes"]),
            _utc_now(),
            storage_class,
            retention_policy,
            capture_status or str(identity["capture_status"]),
        ),
    )


def _gzip_raw_evidence_atomic(source: Path, destination: Path) -> None:
    if source.is_symlink() or destination.is_symlink():
        raise ValueError("Raw evidence paths must not be symlinks")
    fd, temporary_name = tempfile.mkstemp(prefix=".raw-evidence-", dir=destination.parent)
    try:
        with source.open("rb") as input_stream, os.fdopen(fd, "wb") as raw_output:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw_output, mtime=0) as output_stream:
                shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)
            raw_output.flush()
            os.fsync(raw_output.fileno())
        os.replace(temporary_name, destination)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _raw_evidence_records(path: Path, tool_name: str) -> tuple[int, list[str]]:
    record_count = 0
    query_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            line = raw_line.rstrip("\n")
            if not line or (tool_name == "bowtie2" and line.startswith("@")):
                continue
            fields = line.split("\t")
            if tool_name == "bowtie2":
                if len(fields) < 11:
                    raise ValueError(f"Malformed retained SAM row at line {line_number}")
                try:
                    unmapped = int(fields[1]) & 4
                except ValueError as exc:
                    raise ValueError(f"Malformed retained SAM flag at line {line_number}") from exc
                if unmapped:
                    continue
            elif len(fields) != len(BLAST_FIELDS):
                raise ValueError(f"Malformed retained BLAST row at line {line_number}")
            record_count += 1
            query_ids.add(fields[0])
    return record_count, sorted(query_ids)


def _raw_query_linkage(
    conn: sqlite3.Connection,
    *,
    tool_name: str,
    query_ids: list[str],
    decision_queries: dict[str, object],
) -> list[dict[str, object]]:
    linkage: list[dict[str, object]] = []
    all_queries = sorted(set(query_ids) | set(decision_queries))
    for query_id in all_queries:
        if tool_name == "bowtie2":
            row = conn.execute(
                "SELECT target_id,anchor_id,candidate_id,tile_len_nt FROM tile_bowtie_screen "
                "WHERE tile_group_id=?",
                (query_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Retained Bowtie2 query has no tile linkage: {query_id}")
            linkage.append({
                "query_id": query_id, "query_scope": "representative_tile_candidate",
                "target_id": row[0], "anchor_id": row[1], "candidate_ids": [row[2]],
                "query_length": row[3],
            })
            continue
        half_group_id, length_nt = _parse_half_screen_query_id(query_id)
        row = conn.execute(
            "SELECT target_id,anchor_id,query_side FROM half_blast_screen WHERE half_group_id=?",
            (half_group_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Retained BLAST query has no half-group linkage: {query_id}")
        length_column = "left_len_nt" if row[2] == "L" else "right_len_nt"
        candidates = [
            item[0] for item in conn.execute(
                f"SELECT candidate_id FROM child_candidate WHERE anchor_id=? AND {length_column}=? "
                "ORDER BY candidate_id",
                (row[1], length_nt),
            )
        ]
        linkage.append({
            "query_id": query_id, "query_scope": "anchor_side_length_group",
            "target_id": row[0], "anchor_id": row[1], "candidate_ids": candidates,
            "query_side": row[2], "query_length": length_nt,
        })
    return linkage


def _retain_raw_search_evidence(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    output_dir: Path,
) -> dict[str, object] | None:
    sidecar_path = output_dir / "raw_search_evidence.json"
    rows = conn.execute(
        "SELECT phase,tool_name,query_class,command_json,parameters_json,"
        "raw_artifact_role,raw_artifact_sha256,parsed_row_count "
        "FROM provenance_search_evidence WHERE run_id=? ORDER BY phase,raw_artifact_role",
        (run_id,),
    ).fetchall()
    if not rows:
        return json.loads(sidecar_path.read_text()) if sidecar_path.is_file() else None
    decision_path = output_dir / "blast_locus_decisions.json"
    decision_payload = json.loads(decision_path.read_text()) if decision_path.is_file() else {}
    decision_queries = dict(decision_payload.get("queries") or {})
    entries: list[dict[str, object]] = []
    for row in rows:
        phase, tool_name, query_class, command_json, parameters_json = row[:5]
        raw_name, recorded_sha256, parsed_row_count = row[5:]
        if not isinstance(raw_name, str) or Path(raw_name).name != raw_name:
            raise ValueError(f"Unsafe raw evidence role: {raw_name!r}")
        raw_path = output_dir / raw_name
        if not raw_path.is_file():
            continue
        original = _safe_file_identity(raw_path)
        if recorded_sha256 and original["sha256"] != recorded_sha256:
            raise ValueError(f"Raw evidence changed after parse: {raw_name}")
        record_count, hit_query_ids = _raw_evidence_records(raw_path, tool_name)
        if record_count != parsed_row_count:
            raise ValueError(
                f"Raw evidence row-count mismatch for {raw_name}: "
                f"recorded={parsed_row_count}, observed={record_count}"
            )
        compressed_path = output_dir / f"{raw_name}.gz"
        _gzip_raw_evidence_atomic(raw_path, compressed_path)
        compressed = _safe_file_identity(compressed_path)
        phase_decisions = decision_queries if tool_name == "blastn" else {
            item[0]: {
                "tile_hit_count": item[1], "tile_pass": item[2],
                "screening_status": item[3],
            }
            for item in conn.execute(
                "SELECT tile_group_id,tile_hit_count,tile_pass,screening_status "
                "FROM tile_bowtie_screen ORDER BY tile_group_id"
            )
        }
        tool = conn.execute(
            "SELECT resolved_path,version_text,version_sha256,capture_status "
            "FROM provenance_tool_identity WHERE run_id=? AND tool_name=? ORDER BY tool_role LIMIT 1",
            (run_id, tool_name),
        ).fetchone()
        entry = {
            "phase": phase, "tool_name": tool_name, "query_class": query_class,
            "raw_artifact": raw_name, "compressed_artifact": compressed_path.name,
            "compression": "gzip", "gzip_mtime": 0,
            "original_sha256": original["sha256"],
            "original_size_bytes": original["size_bytes"],
            "compressed_sha256": compressed["sha256"],
            "compressed_size_bytes": compressed["size_bytes"],
            "record_count": record_count, "hit_query_ids": hit_query_ids,
            "command": json.loads(command_json), "parameters": json.loads(parameters_json),
            "blast_outfmt": BLAST_OUTFMT if tool_name == "blastn" else None,
            "tool_identity": ({
                "resolved_path": tool[0], "version_text": tool[1],
                "version_sha256": tool[2], "capture_status": tool[3],
            } if tool else {"capture_status": "UNAVAILABLE"}),
            "query_linkage": _raw_query_linkage(
                conn, tool_name=tool_name, query_ids=hit_query_ids,
                decision_queries=phase_decisions,
            ),
            "decision_evidence": (
                "blast_locus_decisions.json" if tool_name == "blastn" else "tile_bowtie_screen"
            ),
            "decisions": phase_decisions,
            "interpretation": "conditional_on_returned_alignments",
        }
        if tool_name == "blastn" and isinstance(decision_payload.get("query_deduplication"), dict):
            entry["query_deduplication"] = decision_payload["query_deduplication"]
            derived_name = str(decision_payload.get("derived_expanded_artifact") or "")
            if derived_name:
                derived_path = output_dir / derived_name
                if not derived_path.is_file():
                    raise ValueError(f"Derived expanded BLAST artifact missing: {derived_name}")
                entry["derived_expanded_artifact"] = derived_name
                entry["derived_expanded_identity"] = _safe_file_identity(derived_path)
                _record_file_manifest(
                    conn, run_id=run_id, output_dir=output_dir,
                    artifact_role=f"derived_expanded:{derived_name}", path=derived_path,
                    storage_class="derived_search_evidence", retention_policy="required",
                )
        entries.append(entry)
        _record_file_manifest(
            conn, run_id=run_id, output_dir=output_dir,
            artifact_role=f"compressed_raw:{raw_name}", path=compressed_path,
            storage_class="compressed_raw_evidence", retention_policy="required",
            capture_status="PERSISTED_COMPRESSED",
        )
        conn.execute(
            "UPDATE provenance_search_evidence SET capture_policy=?,capture_status=?,omission_reason=? "
            "WHERE run_id=? AND phase=? AND raw_artifact_role=?",
            ("HYBRID_COMPRESSED_RAW", "PERSISTED_COMPRESSED", compressed_path.name,
             run_id, phase, raw_name),
        )
    if not entries:
        return None
    payload = {
        "schema": F5_RAW_EVIDENCE_CONTRACT, "run_id": run_id,
        "capture_status": "PERSISTED_COMPRESSED", "entries": entries,
        "scope": "BLAST returned HSPs and Bowtie2 returned alignments only",
    }
    atomic_json(sidecar_path, payload)
    _record_file_manifest(
        conn, run_id=run_id, output_dir=output_dir,
        artifact_role="raw_search_evidence", path=sidecar_path,
        storage_class="decision_linkage", retention_policy="required",
    )
    return payload


def _reconcile_retained_evidence(conn: sqlite3.Connection, output_dir: Path, removed: set[str]) -> None:
    """Keep parse-time digests, but report the actual final retention state."""
    target_state = ("PERSISTED" if (output_dir / "targets.fasta").is_file() else
                    "DELETED_AFTER_PARSE" if "targets.fasta" in removed else "UNAVAILABLE")
    conn.execute("UPDATE provenance_reference_identity SET capture_status=? WHERE resource_role='target_input_fasta'", (target_state,))
    for role, relative in conn.execute("SELECT artifact_role, relative_path FROM provenance_file_manifest").fetchall():
        path = output_dir / relative
        state = "PERSISTED" if path.is_file() else ("DELETED_AFTER_PARSE" if relative in removed else "UNAVAILABLE")
        conn.execute("UPDATE provenance_file_manifest SET capture_status=? WHERE artifact_role=?", (state, role))
    for (role,) in conn.execute("SELECT raw_artifact_role FROM provenance_search_evidence").fetchall():
        path = output_dir / role
        compressed = output_dir / f"{role}.gz"
        state = ("PERSISTED" if path.is_file() else
                 "PERSISTED_COMPRESSED" if compressed.is_file() else
                 "DELETED_AFTER_PARSE" if role in removed else "UNAVAILABLE")
        conn.execute("UPDATE provenance_search_evidence SET capture_status=?, omission_reason=? WHERE raw_artifact_role=?",
                     (state, compressed.name if state == "PERSISTED_COMPRESSED" else
                      "successful-run cleanup" if state == "DELETED_AFTER_PARSE" else "", role))


def _finalize_capture_metadata(output_dir: Path, run_context: dict, status: str, removed: set[str]) -> None:
    locus_path = output_dir / "blast_locus_decisions.json"
    if locus_path.exists():
        evidence = json.loads(locus_path.read_text())
        raw_name = evidence["raw_artifact"]
        evidence["raw_retention_status"] = (
            "PERSISTED" if (output_dir / raw_name).is_file() else
            "PERSISTED_COMPRESSED" if (output_dir / f"{raw_name}.gz").is_file() else
            "DELETED_AFTER_PARSE" if raw_name in removed else "UNAVAILABLE"
        )
        atomic_json(locus_path, evidence)
    identity_path = output_dir / "run_identity.json"
    if identity_path.exists():
        payload = json.loads(identity_path.read_text())
        payload.update(run_status=status, effective_parameters=run_context.get("design_defaults_snapshot", {}),
                       context_identity=_safe_file_identity(output_dir / "run_context.json"))
        if "reference_snapshot" not in payload:
            payload["reference_snapshot"] = _capture_reference_snapshot(run_context, output_dir)
        target_identity = dict(payload["reference_snapshot"]["targets"])
        target_identity["capture_status"] = ("PERSISTED" if (output_dir / "targets.fasta").is_file() else
                                             "DELETED_AFTER_PARSE" if "targets.fasta" in removed else "UNAVAILABLE")
        payload["reference_snapshot"]["targets"] = target_identity
        payload["target_fasta_identity"] = dict(target_identity)
        payload["tool_invocation_journal"] = ("tool_invocations.json" if (output_dir / "tool_invocations.json").exists() else "NOT_COLLECTED_BY_POLICY")
        payload["genome_fasta_identity"] = _genome_reference_identity(run_context)
        journals = []
        for path in sorted(output_dir.glob("*.execution.json")):
            journal = json.loads(path.read_text())
            raw_path = output_dir / journal["raw_path"]
            journal["retention_status"] = ("PERSISTED" if raw_path.is_file() else
                                            "DELETED_AFTER_PARSE" if raw_path.name in removed else "UNAVAILABLE")
            atomic_json(path, journal)
            journals.append(path.name)
        payload.update(search_journals=journals, search_evidence_status="CAPTURED_PARTIAL" if journals else "NOT_COLLECTED")
        atomic_json(identity_path, payload)


def _completed_run_outcome(
    *,
    selected_count: int,
    requested_structure_engine: str,
    full_probe_qc_status: str,
) -> dict[str, str]:
    if selected_count > 0:
        result_outcome = "selected_probes"
        result_reason = "selected_candidate_subset_nonempty"
    else:
        result_outcome = "no_suitable_probes"
        result_reason = "no_candidates_met_all_selection_requirements"

    if requested_structure_engine == "none":
        structure_outcome = "skipped"
        structure_reason = "structure_qc_engine_none"
    elif selected_count == 0:
        structure_outcome = "not_run"
        structure_reason = "no_selected_candidates"
    elif full_probe_qc_status == "completed_single_structure_qc":
        structure_outcome = "completed"
        structure_reason = "selected_candidates_evaluated"
    else:
        structure_outcome = "not_completed"
        structure_reason = full_probe_qc_status or "unknown"

    return {
        "result_outcome": result_outcome,
        "result_outcome_reason": result_reason,
        "structure_qc_outcome": structure_outcome,
        "structure_qc_outcome_reason": structure_reason,
    }


def _record_search_evidence(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    phase: str,
    tool_name: str,
    query_class: str,
    command: list[str],
    parameters: dict[str, object],
    raw_artifact_role: str,
    raw_artifact_path: Path,
    parsed_row_count: int,
    capture_status: str | None = None,
    omission_reason: str = "",
) -> None:
    identity = _safe_file_identity(raw_artifact_path)
    final_capture_status = capture_status or str(identity["capture_status"])
    conn.execute(
        """
        INSERT OR REPLACE INTO provenance_search_evidence (
            run_id, phase, tool_name, query_class, command_json, parameters_json,
            raw_artifact_role, raw_artifact_sha256, parsed_row_count,
            capture_policy, capture_status, omission_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            phase,
            tool_name,
            query_class,
            _json_text(command),
            _json_text(parameters),
            raw_artifact_role,
            str(identity["sha256"]),
            int(parsed_row_count),
            _retention_policy_status(),
            final_capture_status,
            omission_reason,
        ),
    )


def _record_candidate_trace_provenance(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    candidate_eval_rows: list[dict[str, object]],
    subset_table_rows: list[dict[str, object]],
    design_defaults: dict[str, object],
) -> None:
    primer3_metadata = dict(conn.execute(
        'SELECT candidate_id,primer3_summary_json FROM provenance_candidate_trace WHERE run_id=?',
        (run_id,),
    ))
    subset_by_candidate = {str(row["candidate_id"]): row for row in subset_table_rows}
    rows = []
    for row in candidate_eval_rows:
        candidate_id = str(row["candidate_id"])
        subset = subset_by_candidate.get(candidate_id, {})
        filter_decision = "accepted_for_display" if subset else "not_selected_for_display"
        reasons = []
        screening_state = str(row.get("screening_state") or row.get("blast_screen_status") or "UNKNOWN_LEGACY")
        if int(row.get("tile_screen_pass", 0) or 0) == 0:
            reasons.append("tile_screen_reject")
        if screening_state == "NOT_SCREENED_TM_INELIGIBLE":
            reasons.append("tm_first_ineligible_not_blast_screened")
        elif int(row.get("blast_screen_pass", 0) or 0) == 0:
            reasons.append("blast_screen_reject")
        rows.append(
            (
                run_id,
                candidate_id,
                str(row.get("target_id", "")),
                _json_text(design_defaults.get("candidate_generation") or {}),
                _json_text({
                    "tile_hit_count": row.get("bowtie_hit_count"),
                    "tile_screen_pass": row.get("tile_screen_pass"),
                    "policy": F5_EXACT_COMPAT_POLICY_VERSION,
                }),
                _json_text({
                    "left_shortest_hit_count": row.get("left_shortest_hit_count"),
                    "right_shortest_hit_count": row.get("right_shortest_hit_count"),
                    "blast_screen_pass": row.get("blast_screen_pass"),
                    "screening_state": screening_state,
                    "stage_a_tm_eligible": row.get("stage_a_tm_eligible"),
                    "blast_required": row.get("blast_required"),
                    "blast_executed": row.get("blast_executed"),
                    "policy": F5_EXACT_COMPAT_POLICY_VERSION,
                    "on_target_attribution": "ON_TARGET_UNRESOLVED",
                    "on_target_required": False,
                    "decision_evidence": "blast_locus_decisions.json",
                    "query_ids": [
                        _make_half_screen_query_id(str(row.get("anchor_id", "")) + "__" + side,
                                                  int(row.get(length_key, 0)))
                        for side, length_key in (("L", "left_len_nt"), ("R", "right_len_nt"))
                    ] if row.get("screening_eligible") and row.get("tile_screen_pass") else [],
                    "effective_settings": blast_locus_settings(
                        (design_defaults.get("search_defaults") or {}).get("blast_short") or {}),
                }),
                primer3_metadata.get(candidate_id, "{}"),
                _json_text({
                    "exact_policy": F5_EXACT_COMPAT_POLICY_VERSION,
                    "approx_policy_status": F5_APPROX_POLICY_STATUS,
                    "on_target_attribution": "ON_TARGET_UNRESOLVED",
                }),
                filter_decision,
                _json_text(reasons),
                str(subset.get("score_contract_version", "") or ""),
                subset.get("rank_index"),
                str(subset.get("selection_reason", "") or ""),
                "CAPTURED_PARTIAL",
            )
        )
    conn.executemany(
        """
        INSERT OR REPLACE INTO provenance_candidate_trace (
            run_id, candidate_id, target_id, generation_parameters_json,
            bowtie2_summary_json, blast_summary_json, primer3_summary_json,
            specificity_summary_json, filter_decision, filter_reasons_json,
            score_contract_version, rank_index, selection_reason, trace_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _build_candidate_eval_rows(
    *,
    child_rows: list[dict[str, object]],
    tile_screen_rows: list[dict[str, object]],
    half_screen_rows: list[dict[str, object]],
    tm_first_rejected_candidate_ids: set[str] | None = None,
) -> list[dict[str, object]]:
    tm_first_rejected_candidate_ids = set(tm_first_rejected_candidate_ids or set())
    tile_screen_by_anchor = {
        str(row["anchor_id"]): row
        for row in tile_screen_rows
    }
    half_screen_by_id = {
        str(row["half_group_id"]): row
        for row in half_screen_rows
    }

    eval_rows: list[dict[str, object]] = []
    for child in child_rows:
        candidate_id = str(child["candidate_id"])
        anchor_id = str(child["anchor_id"])

        tile_screen = tile_screen_by_anchor.get(anchor_id)
        left_screen = half_screen_by_id.get(f"{anchor_id}__L")
        right_screen = half_screen_by_id.get(f"{anchor_id}__R")

        screening_eligible = int(int(child["pass_pair"]) == 1)
        tile_hit_count = int(tile_screen["tile_hit_count"]) if tile_screen is not None else -1
        tile_screen_pass = int(tile_screen["tile_pass"]) if tile_screen is not None else 0
        tm_first_rejected = candidate_id in tm_first_rejected_candidate_ids

        if screening_eligible == 1 and tile_screen is not None:
            screening_complete = int(
                tile_screen_pass == 0
                or tm_first_rejected
                or (left_screen is not None and right_screen is not None)
            )
        else:
            screening_complete = 0

        if tm_first_rejected:
            left_safe_max_len = 0
            left_shortest_hit_count = -1
            left_longest_hit_count = -1
            left_screen_pass = 0
        elif left_screen is None:
            left_safe_max_len = 0
            left_shortest_hit_count = -1
            left_longest_hit_count = -1
            left_screen_pass = 0
        else:
            left_safe_max_len = int(left_screen["safe_max_len_nt"])
            left_shortest_hit_count = int(left_screen["shortest_hit_count"])
            left_longest_hit_count = int(left_screen["longest_hit_count"])
            left_screen_pass = int(int(child["left_len_nt"]) <= left_safe_max_len)
            if "length_decisions" in left_screen:
                decision = left_screen["length_decisions"].get(int(child["left_len_nt"]))
                if decision is None and screening_eligible:
                    raise ValueError(f"Missing left BLAST decision for {candidate_id}")
                left_screen_pass = int(decision is not None and decision["decision"] == "PASS")

        if tm_first_rejected:
            right_safe_max_len = 0
            right_shortest_hit_count = -1
            right_longest_hit_count = -1
            right_screen_pass = 0
        elif right_screen is None:
            right_safe_max_len = 0
            right_shortest_hit_count = -1
            right_longest_hit_count = -1
            right_screen_pass = 0
        else:
            right_safe_max_len = int(right_screen["safe_max_len_nt"])
            right_shortest_hit_count = int(right_screen["shortest_hit_count"])
            right_longest_hit_count = int(right_screen["longest_hit_count"])
            right_screen_pass = int(int(child["right_len_nt"]) <= right_safe_max_len)
            if "length_decisions" in right_screen:
                decision = right_screen["length_decisions"].get(int(child["right_len_nt"]))
                if decision is None and screening_eligible:
                    raise ValueError(f"Missing right BLAST decision for {candidate_id}")
                right_screen_pass = int(decision is not None and decision["decision"] == "PASS")

        blast_screen_pass = int(
            screening_complete == 1
            and tile_screen_pass == 1
            and left_screen_pass == 1
            and right_screen_pass == 1
        )

        min_mismatch_count = None

        blast_screen_status = "NOT_SCREENED_TM_INELIGIBLE" if tm_first_rejected else (
            "SCREENED_PASS" if blast_screen_pass == 1 else (
                "SCREENED_REJECT" if screening_complete == 1 else "NOT_SCREENED_OTHER"
            )
        )
        stage_a_tm_eligible = 0 if tm_first_rejected else 1
        blast_required = 0 if tm_first_rejected else int(screening_eligible == 1 and tile_screen_pass == 1)
        blast_executed = 0 if tm_first_rejected else int(screening_complete == 1)

        if tm_first_rejected:
            aggregate_hit_count = max(tile_hit_count, 0)
            off_target_risk_flag = 0
        elif screening_complete == 1:
            aggregate_hit_count = max(tile_hit_count, 0) + (0 if blast_screen_pass == 1 else 1)
            off_target_risk_flag = 1 if (tile_screen_pass == 0 or blast_screen_pass == 0) else 0
        else:
            aggregate_hit_count = max(tile_hit_count, 0)
            off_target_risk_flag = 0

        eval_rows.append(
            {
                "candidate_id": candidate_id,
                "target_id": str(child["target_id"]),
                "anchor_id": anchor_id,
                "left_len_nt": int(child["left_len_nt"]),
                "right_len_nt": int(child["right_len_nt"]),
                "pass_cheap": int(child["pass_cheap"]),
                "pass_pair": int(child["pass_pair"]),
                "screening_eligible": screening_eligible,
                "screening_complete": screening_complete,
                "bowtie_hit_count": max(tile_hit_count, 0),
                "bowtie_full_length_hit_count": max(tile_hit_count, 0),
                "tile_screen_pass": tile_screen_pass,
                "left_safe_max_len_nt": left_safe_max_len,
                "right_safe_max_len_nt": right_safe_max_len,
                "left_shortest_hit_count": left_shortest_hit_count,
                "right_shortest_hit_count": right_shortest_hit_count,
                "left_longest_hit_count": left_longest_hit_count,
                "right_longest_hit_count": right_longest_hit_count,
                "left_screen_pass": left_screen_pass,
                "right_screen_pass": right_screen_pass,
                "blast_screen_pass": blast_screen_pass,
                "blast_screen_status": blast_screen_status,
                "screening_state": blast_screen_status,
                "stage_a_tm_eligible": stage_a_tm_eligible,
                "blast_required": blast_required,
                "blast_executed": blast_executed,
                "aggregate_hit_count": aggregate_hit_count,
                "min_mismatch_count": min_mismatch_count,
                "off_target_risk_flag": off_target_risk_flag,
            }
        )

    eval_rows.sort(
        key=lambda row: (
            int(row["pass_pair"] != 1),
            int(row["tile_screen_pass"] != 1),
            int(row["screening_complete"] != 1),
            int(row["blast_screen_pass"] != 1),
            int(row["off_target_risk_flag"]),
            int(row["aggregate_hit_count"]),
            str(row["candidate_id"]),
        )
    )
    return eval_rows


def _insert_candidate_eval_rows(
    conn: sqlite3.Connection,
    eval_rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    normalized_rows = [dict(row) for row in eval_rows]
    for row in normalized_rows:
        if "screening_state" not in row:
            if row.get("blast_screen_status") == "NOT_SCREENED_TM_INELIGIBLE":
                row["screening_state"] = "NOT_SCREENED_TM_INELIGIBLE"
            elif row.get("screening_complete") == 1:
                row["screening_state"] = "SCREENED_PASS" if row.get("blast_screen_pass") == 1 else "SCREENED_REJECT"
            elif row.get("screening_complete") == 0:
                row["screening_state"] = "NOT_SCREENED_OTHER"
            else:
                row["screening_state"] = "UNKNOWN_LEGACY"
        row.setdefault("blast_screen_status", row["screening_state"])
        row.setdefault("stage_a_tm_eligible", 0 if row["screening_state"] == "NOT_SCREENED_TM_INELIGIBLE" else 1)
        row.setdefault(
            "blast_required",
            0 if row["screening_state"] == "NOT_SCREENED_TM_INELIGIBLE"
            else int(row.get("screening_eligible") == 1 and row.get("tile_screen_pass") == 1),
        )
        row.setdefault("blast_executed", 0 if row["screening_state"] == "NOT_SCREENED_TM_INELIGIBLE" else int(row.get("screening_complete") == 1))
        _writer_text(row, 'candidate_id', 'target_id', 'anchor_id')
        _writer_identity(conn, row, candidate=True, standalone=standalone)
        for key in ('left_len_nt', 'right_len_nt'):
            _writer_int(row, key, minimum=1)
        for key in ('pass_cheap', 'pass_pair', 'screening_eligible', 'screening_complete',
                    'tile_screen_pass', 'left_screen_pass', 'right_screen_pass',
                    'blast_screen_pass', 'stage_a_tm_eligible', 'blast_required',
                    'blast_executed', 'off_target_risk_flag'):
            _writer_int(row, key, maximum=1)
        for key in ('bowtie_hit_count', 'bowtie_full_length_hit_count',
                    'left_safe_max_len_nt', 'right_safe_max_len_nt', 'aggregate_hit_count'):
            _writer_int(row, key)
        for key in ('left_shortest_hit_count', 'right_shortest_hit_count',
                    'left_longest_hit_count', 'right_longest_hit_count'):
            _writer_int(row, key, minimum=-1)
        _writer_int(row, 'min_mismatch_count', nullable=True)
        if row['screening_eligible'] != row['pass_pair']:
            raise ValueError('Inconsistent candidate screening eligibility')
        expected = int(all(row[key] == 1 for key in (
            'screening_complete', 'tile_screen_pass', 'left_screen_pass', 'right_screen_pass')))
        if row['blast_screen_pass'] != expected:
            raise ValueError('Inconsistent candidate BLAST decision')
        aggregate = row['bowtie_hit_count']
        risk = 0
        state = str(row.get("screening_state") or row.get("blast_screen_status") or "UNKNOWN_LEGACY")
        if state not in {"NOT_SCREENED_TM_INELIGIBLE", "SCREENED_PASS", "SCREENED_REJECT", "NOT_SCREENED_OTHER", "UNKNOWN_LEGACY"}:
            raise ValueError(f"Invalid candidate screening state: {state}")
        if row.get('blast_screen_status') == "NOT_SCREENED_TM_INELIGIBLE":
            aggregate = row['bowtie_hit_count']
            risk = 0
        elif row['screening_complete']:
            aggregate += int(row['blast_screen_pass'] == 0)
            risk = int(row['tile_screen_pass'] == 0 or row['blast_screen_pass'] == 0)
        if (row['bowtie_full_length_hit_count'] != row['bowtie_hit_count']
                or row['aggregate_hit_count'] != aggregate
                or row['off_target_risk_flag'] != risk):
            raise ValueError('Inconsistent candidate count/risk summary')
    _execute_score_batch(conn,
        """
        INSERT OR REPLACE INTO candidate_eval (
            candidate_id,
            target_id,
            anchor_id,
            left_len_nt,
            right_len_nt,
            pass_cheap,
            pass_pair,
            screening_eligible,
            screening_complete,
            bowtie_hit_count,
            bowtie_full_length_hit_count,
            tile_screen_pass,
            left_safe_max_len_nt,
            right_safe_max_len_nt,
            left_shortest_hit_count,
            right_shortest_hit_count,
            left_longest_hit_count,
            right_longest_hit_count,
            left_screen_pass,
            right_screen_pass,
            blast_screen_pass,
            stage_a_tm_eligible,
            blast_required,
            blast_executed,
            screening_state,
            aggregate_hit_count,
            min_mismatch_count,
            off_target_risk_flag
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["candidate_id"],
                row["target_id"],
                row["anchor_id"],
                row["left_len_nt"],
                row["right_len_nt"],
                row["pass_cheap"],
                row["pass_pair"],
                row["screening_eligible"],
                row["screening_complete"],
                row["bowtie_hit_count"],
                row["bowtie_full_length_hit_count"],
                row["tile_screen_pass"],
                row["left_safe_max_len_nt"],
                row["right_safe_max_len_nt"],
                row["left_shortest_hit_count"],
                row["right_shortest_hit_count"],
                row["left_longest_hit_count"],
                row["right_longest_hit_count"],
                row["left_screen_pass"],
                row["right_screen_pass"],
                row["blast_screen_pass"],
                row["stage_a_tm_eligible"],
                row["blast_required"],
                row["blast_executed"],
                row.get("screening_state", row.get("blast_screen_status", "UNKNOWN_LEGACY")),
                row["aggregate_hit_count"],
                row["min_mismatch_count"],
                row["off_target_risk_flag"],
            )
            for row in normalized_rows
        ],
    )



def _write_candidate_eval_tsv(path: Path, eval_rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "candidate_id",
                "target_id",
                "anchor_id",
                "left_len_nt",
                "right_len_nt",
                "pass_cheap",
                "pass_pair",
                "screening_eligible",
                "screening_complete",
                "bowtie_hit_count",
                "bowtie_full_length_hit_count",
                "left_safe_max_len_nt",
                "right_safe_max_len_nt",
                "left_shortest_hit_count",
                "right_shortest_hit_count",
                "left_longest_hit_count",
                "right_longest_hit_count",
                "left_screen_pass",
                "right_screen_pass",
                "blast_screen_pass",
                "blast_screen_status",
                "stage_a_tm_eligible",
                "blast_required",
                "blast_executed",
                "screening_state",
                "aggregate_hit_count",
                "min_mismatch_count",
                "off_target_risk_flag",
            ]
        )
        for row in eval_rows:
            writer.writerow(
                [
                    row["candidate_id"],
                    row["target_id"],
                    row["anchor_id"],
                    row["left_len_nt"],
                    row["right_len_nt"],
                    row["pass_cheap"],
                    row["pass_pair"],
                    row["screening_eligible"],
                    row["screening_complete"],
                    row["bowtie_hit_count"],
                    row["bowtie_full_length_hit_count"],
                    row["left_safe_max_len_nt"],
                    row["right_safe_max_len_nt"],
                    row["left_shortest_hit_count"],
                    row["right_shortest_hit_count"],
                    row["left_longest_hit_count"],
                    row["right_longest_hit_count"],
                    row["left_screen_pass"],
                    row["right_screen_pass"],
                    row["blast_screen_pass"],
                    row.get("blast_screen_status", "UNKNOWN_LEGACY"),
                    row.get("stage_a_tm_eligible", ""),
                    row.get("blast_required", ""),
                    row.get("blast_executed", ""),
                    row.get("screening_state", row.get("blast_screen_status", "UNKNOWN_LEGACY")),
                    row["aggregate_hit_count"],
                    row["min_mismatch_count"],
                    row["off_target_risk_flag"],
                ]
            )


# [P0054] begin
def _resolve_primer3_core_executable() -> str:
    for candidate in ("primer3_core", "primer3"):
        found = shutil.which(candidate)
        if found:
            return found
    raise FileNotFoundError("primer3_core executable is not available on PATH.")


def _selected_adaptor_sequences_for_primer3(run_context: dict) -> dict[str, str]:
    five_id = str(run_context.get("adaptor_5p_id") or "").strip()
    three_id = str(run_context.get("adaptor_3p_id") or "").strip()
    five_seq = ""
    three_seq = ""

    records = list(run_context.get("selected_sequence_assets") or [])
    if records:
        for row in records:
            asset_kind = str(row.get("asset_kind") or "").strip().lower()
            probe_side = str(row.get("probe_side") or "").strip().lower()
            seq = str(row.get("normalized_sequence") or row.get("raw_sequence") or row.get("sequence") or "").strip()
            asset_id = str(row.get("asset_id") or row.get("record_id") or "").strip()
            if asset_kind == "adaptor_5p" or probe_side == "5p":
                five_id = asset_id or five_id
                five_seq = seq or five_seq
            elif asset_kind == "adaptor_3p" or probe_side == "3p":
                three_id = asset_id or three_id
                three_seq = seq or three_seq

    if not five_seq or not three_seq:
        for row in list(run_context.get("adaptor_records") or []):
            side = _infer_adaptor_side(row)
            seq = str(row.get("normalized_sequence") or row.get("raw_sequence") or row.get("sequence") or row.get("seq") or "").strip()
            asset_id = str(row.get("asset_id") or row.get("record_id") or "").strip()
            if side == "5p" and not five_seq:
                five_id = asset_id or five_id
                five_seq = seq
            elif side == "3p" and not three_seq:
                three_id = asset_id or three_id
                three_seq = seq

    return {
        "adaptor_5p_id": five_id,
        "adaptor_3p_id": three_id,
        "adaptor_5p_sequence": five_seq,
        "adaptor_3p_sequence": three_seq,
    }


def _parse_primer3_records(stdout_text: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in str(stdout_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "=":
            if current:
                records.append(current)
                current = {}
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        current[key] = value
    if current:
        records.append(current)
    return records


def _primer3_float(record: dict[str, str], key: str) -> float | None:
    value = str(record.get(key, "")).strip()
    if not value:
        return None
    try:
        return float(value)
    except Exception:
        return None


# [P314A0] begin
def _is_valid_primer3_metric(value: object) -> bool:
    """Rejects sentinel/non-finite thermodynamic values Primer3 sometimes
    emits (confirmed via a read-only audit of 132 real run_db.sqlite3 files:
    ~13% of runs contained at least one PRIMER_*_TH value of exactly
    -1.7976931348623157e+308, i.e. -sys.float_info.max, for ~0.5% of
    candidates in those runs). Real SELF_ANY/SELF_END/HAIRPIN/COMPL_ANY/
    COMPL_END_TH values observed across that audit topped out at ~250; a
    magnitude this large is not a real thermodynamic threshold. Such
    candidates must never contribute to primer3_penalty or be treated as
    eval_status='completed' -- see docs/phase1_audit_P314A_P314D.md.
    """
    if value is None:
        return False
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(numeric):
        return False
    if abs(numeric) > 1.0e6:
        return False
    return True
# [P314A0] end


def _run_primer3_boulder_records(
    *,
    primer3_executable: str,
    records: list[dict[str, str]],
    chunk_size: int = 250,
    capture: bool = True,
) -> dict[str, dict[str, str]]:
    results: dict[str, dict[str, str]] = {}
    if not records:
        return results

    for start in range(0, len(records), chunk_size):
        chunk = records[start:start + chunk_size]
        payload_lines: list[str] = []
        for row in chunk:
            for key, value in row.items():
                payload_lines.append(f"{key}={value}")
            payload_lines.append("=")
        payload = "\n".join(payload_lines) + "\n"
        runner = run_recorded if capture else run_owned
        completed = runner([primer3_executable], input=payload, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            raise RuntimeError(
                f"primer3_core failed with returncode={completed.returncode}: {str(completed.stderr or '').strip()}"
            )
        for record in _parse_primer3_records(completed.stdout):
            record_id = str(record.get("SEQUENCE_ID") or "").strip()
            if record_id:
                results[record_id] = record
    return results


def _build_primer3_check_record(
    record_id: str,
    left_seq: str,
    right_seq: str,
    primer3_cfg: dict[str, float | None] | None = None,
) -> dict[str, str]:
    template = f"{left_seq}{'A' * 8}{_reverse_complement(right_seq)}"
    left_len = len(str(left_seq))
    right_len = len(str(right_seq))
    cfg = dict(primer3_cfg or {})
    record = {
        "SEQUENCE_ID": record_id,
        "SEQUENCE_TEMPLATE": template,
        "SEQUENCE_PRIMER": str(left_seq),
        "SEQUENCE_PRIMER_REVCOMP": str(right_seq),
        "PRIMER_TASK": "check_primers",
        "PRIMER_EXPLAIN_FLAG": "1",
        "PRIMER_MIN_SIZE": str(min(left_len, right_len)),
        "PRIMER_OPT_SIZE": str(round((left_len + right_len) / 2)),
        "PRIMER_MAX_SIZE": str(max(left_len, right_len)),
        "PRIMER_THERMODYNAMIC_OLIGO_ALIGNMENT": "1",
        "PRIMER_THERMODYNAMIC_TEMPLATE_ALIGNMENT": "0",
    }
    if cfg.get("tm_min") is not None:
        record["PRIMER_MIN_TM"] = str(cfg["tm_min"])
    if cfg.get("tm_pref") is not None:
        record["PRIMER_OPT_TM"] = str(cfg["tm_pref"])
    if cfg.get("tm_max") is not None:
        record["PRIMER_MAX_TM"] = str(cfg["tm_max"])
    chemistry_tags = {
        "salt_monovalent_mM": "PRIMER_SALT_MONOVALENT",
        "salt_divalent_mM": "PRIMER_SALT_DIVALENT",
        "dntp_mM": "PRIMER_DNTP_CONC",
        "dna_concentration_nM": "PRIMER_DNA_CONC",
        "tm_formula": "PRIMER_TM_FORMULA",
        "salt_corrections": "PRIMER_SALT_CORRECTIONS",
    }
    for key, tag in chemistry_tags.items():
        record[tag] = str(cfg.get(key, PRIMER3_CHEMISTRY[key]))
    return record



def _build_candidate_primer3_rows(
    *,
    run_context: dict,
    child_rows: list[dict[str, object]],
    candidate_eval_rows: list[dict[str, object]],
    emit,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    child_by_id = {str(row["candidate_id"]): row for row in child_rows}
    primer3_cfg = _primer3_cfg_from_run_context(run_context)
    adaptor_ctx = _selected_adaptor_sequences_for_primer3(run_context)
    adaptor_5p_seq = str(adaptor_ctx.get("adaptor_5p_sequence") or "")
    adaptor_3p_seq = str(adaptor_ctx.get("adaptor_3p_sequence") or "")
    adaptor_5p_id = str(adaptor_ctx.get("adaptor_5p_id") or "")
    adaptor_3p_id = str(adaptor_ctx.get("adaptor_3p_id") or "")
    primer3_profile_id = str(run_context.get("primer3_profile_id") or "")

    emit(f"[design-run][primer3] candidate_eval_row_count={len(candidate_eval_rows)}")

    base_records: list[dict[str, str]] = []
    rows: list[dict[str, object]] = []
    screen_pass_count = 0

    for eval_row in candidate_eval_rows:
        candidate_id = str(eval_row["candidate_id"])
        child = child_by_id.get(candidate_id)
        if child is None:
            continue

        left_probe_seq = str(child.get("left_seq") or "")
        right_probe_seq = str(child.get("right_seq") or "")
        # [P0086] begin: place adaptor halves on opposite termini so split-HCR halves face inward on-target
        left_augmented = f"{adaptor_5p_seq}{left_probe_seq}"
        right_augmented = f"{right_probe_seq}{adaptor_3p_seq}"
        # [P0086] end
        screen_pass = int(eval_row.get("blast_screen_pass", 0) or 0)

        row = {
            "candidate_id": candidate_id,
            "target_id": str(eval_row["target_id"]),
            "anchor_id": str(eval_row["anchor_id"]),
            "pair_scope": "within_candidate_only",
            "screen_pass": screen_pass,
            "screening_state": str(eval_row.get("screening_state") or eval_row.get("blast_screen_status") or "UNKNOWN_LEGACY"),
            "eval_status": "skipped_screen_fail",
            "eval_message": (
                "Skipped Primer3 because candidate was Tm-ineligible before BLAST screening."
                if str(eval_row.get("screening_state") or eval_row.get("blast_screen_status") or "")
                == "NOT_SCREENED_TM_INELIGIBLE"
                else "Skipped Primer3 because candidate failed specificity screening."
            ),
            "primer3_profile_id": primer3_profile_id,
            "adaptor_5p_asset_id": adaptor_5p_id,
            "adaptor_3p_asset_id": adaptor_3p_id,
            "left_probe_seq": left_probe_seq,
            "right_probe_seq": right_probe_seq,
            "left_augmented_seq": left_augmented,
            "right_augmented_seq": right_augmented,
            "base_left_tm": None,
            "base_right_tm": None,
            "base_left_self_any_th": None,
            "base_left_self_end_th": None,
            "base_left_hairpin_th": None,
            "base_right_self_any_th": None,
            "base_right_self_end_th": None,
            "base_right_hairpin_th": None,
            "base_pair_compl_any_th": None,
            "base_pair_compl_end_th": None,
            "primer3_penalty": 0.0,
            "primer3_metrics_valid": None,  # [P314A0] None = not evaluated
            "primer3_tm_valid": None,  # [P315-3] None = not evaluated
        }
        rows.append(row)

        if screen_pass != 1:
            continue

        screen_pass_count += 1
        row["eval_status"] = "pending"
        row["eval_message"] = "Pending Primer3 evaluation."
        row["left_tm"] = None
        row["right_tm"] = None
        row["pair_tm"] = None
        row["left_tm_in_range"] = 0
        row["right_tm_in_range"] = 0
        row["tm_pref_distance"] = None
        # [P0060a-r1] core-only: Primer3 sees only probe-core sequences.
        base_records.append(
            _build_primer3_check_record(
                f"BASE::{candidate_id}",
                left_probe_seq,
                right_probe_seq,
                primer3_cfg,
            )
        )

    emit(f"[design-run][primer3] screen_pass_count={screen_pass_count}")
    emit(f"[design-run][primer3] base_record_count={len(base_records)}")

    primer3_executable = _resolve_primer3_core_executable()
    base_results = _run_primer3_boulder_records(
        primer3_executable=primer3_executable,
        records=base_records,
    )
    emit(f"[design-run][primer3] primer3_result_count={len(base_results)}")

    evaluated_count = 0
    failed_count = 0
    for row in rows:
        candidate_id = str(row["candidate_id"])
        if int(row["screen_pass"]) != 1:
            continue

        base = base_results.get(f"BASE::{candidate_id}")
        if base is None:
            row["eval_status"] = "error"
            row["eval_message"] = "Missing base Primer3 record output."
            failed_count += 1
            continue

        primer3_error = str(base.get("PRIMER_ERROR", "") or "").strip()
        if primer3_error:
            row["eval_status"] = "error"
            row["eval_message"] = primer3_error
            failed_count += 1
            continue

        row["base_left_tm"] = _primer3_float(base, "PRIMER_LEFT_0_TM")
        row["base_right_tm"] = _primer3_float(base, "PRIMER_RIGHT_0_TM")
        row["base_left_self_any_th"] = _primer3_float(base, "PRIMER_LEFT_0_SELF_ANY_TH")
        row["base_left_self_end_th"] = _primer3_float(base, "PRIMER_LEFT_0_SELF_END_TH")
        row["base_left_hairpin_th"] = _primer3_float(base, "PRIMER_LEFT_0_HAIRPIN_TH")
        row["base_right_self_any_th"] = _primer3_float(base, "PRIMER_RIGHT_0_SELF_ANY_TH")
        row["base_right_self_end_th"] = _primer3_float(base, "PRIMER_RIGHT_0_SELF_END_TH")
        row["base_right_hairpin_th"] = _primer3_float(base, "PRIMER_RIGHT_0_HAIRPIN_TH")
        row["base_pair_compl_any_th"] = _primer3_float(base, "PRIMER_PAIR_0_COMPL_ANY_TH")
        row["base_pair_compl_end_th"] = _primer3_float(base, "PRIMER_PAIR_0_COMPL_END_TH")

        primer3_warning = str(base.get("PRIMER_WARNING", "") or "").strip()
        if row["base_left_tm"] is None or row["base_right_tm"] is None:
            row["eval_status"] = "constraint_failed"
            row["eval_message"] = primer3_warning or "Primer3 returned no valid Tm metrics."
            failed_count += 1
            continue

        # [P315-3] begin: reject sentinel/non-finite Tm values before they can
        # enter the tm_min/tm_max range filter (_apply_tm_filters_and_preference)
        # or any selection_score arithmetic (_tm_component_quality). Reuses the
        # same _is_valid_primer3_metric helper as the 8 structural metrics
        # below, since base_left_tm/base_right_tm come from the same Primer3
        # boulder-IO output and are susceptible to the identical sentinel/
        # non-finite bug (docs/algorithm_audit_v2.md found this gap: only the
        # 8 structural metrics were validated, not Tm). This is a distinct
        # diagnostic contract from "Tm is a real, finite value but outside the
        # user's tm_min/tm_max range" -- that case still reaches eval_status=
        # "completed" here and is rejected later with its own
        # left_empty/right_empty reason, not this one.
        tm_valid = _is_valid_primer3_metric(row["base_left_tm"]) and _is_valid_primer3_metric(
            row["base_right_tm"]
        )
        row["primer3_tm_valid"] = tm_valid
        if not tm_valid:
            row["eval_status"] = "invalid_primer3_tm"
            row["eval_message"] = (
                "Primer3 Tm was a non-finite/sentinel value (invalid_primer3_tm)."
            )
            failed_count += 1
            continue
        # [P315-3] end

        # [P314A0] begin: reject sentinel/non-finite structural metrics
        # before they can be summed into primer3_penalty. Confirmed via a
        # read-only audit of 132 real run_db.sqlite3 files that Primer3
        # occasionally emits -1.7976931348623157e+308 (-sys.float_info.max)
        # for a *_TH value; treating that as 0 or silently summing it would
        # corrupt primer3_penalty (and, downstream, any normalization of
        # it) for the affected candidate. Such candidates are marked
        # ineligible for ranking rather than scored.
        primer3_metric_keys = (
            "base_left_self_any_th",
            "base_left_self_end_th",
            "base_left_hairpin_th",
            "base_right_self_any_th",
            "base_right_self_end_th",
            "base_right_hairpin_th",
            "base_pair_compl_any_th",
            "base_pair_compl_end_th",
        )
        metrics_valid = all(_is_valid_primer3_metric(row.get(key)) for key in primer3_metric_keys)
        row["primer3_metrics_valid"] = metrics_valid
        if not metrics_valid:
            row["eval_status"] = "invalid_primer3_metric"
            row["eval_message"] = (
                "One or more Primer3 structural threshold metrics were "
                "non-finite/sentinel values (invalid_primer3_metric)."
            )
            failed_count += 1
            continue
        # [P314A0] end

        row["eval_status"] = "completed"
        row["eval_message"] = primer3_warning or "completed"
        evaluated_count += 1

        penalty = 0.0
        for key in (
            "base_left_self_any_th",
            "base_left_self_end_th",
            "base_left_hairpin_th",
            "base_right_self_any_th",
            "base_right_self_end_th",
            "base_right_hairpin_th",
            "base_pair_compl_any_th",
            "base_pair_compl_end_th",
        ):
            value = row.get(key)
            if value is not None:
                penalty += float(value)
        row["primer3_penalty"] = round(penalty, 4)

        left_tm, right_tm, pair_tm = _extract_primer3_tm_metrics(base, None)
        row["left_tm"] = round(left_tm, 4) if left_tm is not None else None
        row["right_tm"] = round(right_tm, 4) if right_tm is not None else None
        row["pair_tm"] = round(pair_tm, 4) if pair_tm is not None else None

        tm_min = primer3_cfg.get("tm_min")
        tm_pref = primer3_cfg.get("tm_pref")
        tm_max = primer3_cfg.get("tm_max")

        left_tm_in_range = (
            left_tm is not None
            and tm_min is not None
            and tm_max is not None
            and tm_min <= left_tm <= tm_max
        )
        right_tm_in_range = (
            right_tm is not None
            and tm_min is not None
            and tm_max is not None
            and tm_min <= right_tm <= tm_max
        )

        row["left_tm_in_range"] = 1 if left_tm_in_range else 0
        row["right_tm_in_range"] = 1 if right_tm_in_range else 0

        if tm_pref is not None and left_tm is not None and right_tm is not None:
            row["tm_pref_distance"] = round(abs(left_tm - tm_pref) + abs(right_tm - tm_pref), 4)
        else:
            row["tm_pref_distance"] = None

    summary = {
        "pair_scope": "within_candidate_only",
        "selected_primer3_profile_id": primer3_profile_id,
        "candidate_count": len(rows),
        "screen_pass_count": sum(int(row["screen_pass"]) for row in rows),
        "blast_screen_pass_count": sum(int(row["screen_pass"]) for row in rows),
        "evaluated_count": evaluated_count,
        # [P0060a-r2d] begin compatibility bridge
        "adapter_eval_applied_count": 0,
        "adapter_evaluated_count": 0,
        # [P0060a-r2d] end
        "failed_count": failed_count,
        "constraint_failed_count": failed_count,
        # [P314A0]
        "invalid_primer3_metric_count": sum(
            1 for row in rows if str(row.get("eval_status") or "") == "invalid_primer3_metric"
        ),
        "adaptor_5p_asset_id": adaptor_5p_id,
        "adaptor_3p_asset_id": adaptor_3p_id,
        "primer3_executable": primer3_executable,
        "message": "P0060a-r1 core-only candidate-level Primer3 evaluation completed.",
    }
    return rows, summary


def _insert_candidate_primer3_rows(conn: sqlite3.Connection, rows: list[dict[str, object]],
                                  *, run_id: str, diagnostics=None,
                                  standalone: bool = False) -> None:
    from split_probe_designer.primer3_diagnostics import prepare_batch, batch_transaction
    normalized, metadata = prepare_batch(rows, run_id, _is_valid_primer3_metric, diagnostics)
    declared_runs = {item[0] for item in conn.execute('SELECT run_id FROM provenance_run_identity')}
    child_count = conn.execute('SELECT count(*) FROM child_candidate').fetchone()[0]
    if standalone:
        if declared_runs or child_count:
            raise ValueError('Primer3 standalone mode requires no run or candidate parents')
    elif declared_runs != {run_id}:
        raise ValueError('Primer3 production run identity is missing or mismatched')
    trace_targets = dict(conn.execute(
        'SELECT candidate_id,target_id FROM provenance_candidate_trace WHERE run_id=?', (run_id,)))
    existing = {row[0] for row in conn.execute('SELECT candidate_id FROM candidate_primer3_eval')}
    for row in rows:
        if not standalone:
            parent = conn.execute(
                'SELECT target_id,anchor_id FROM child_candidate WHERE candidate_id=?',
                (row['candidate_id'],),
            ).fetchone()
            if parent is None:
                raise ValueError('Primer3 candidate parent is missing')
            if (row['target_id'], row['anchor_id']) != tuple(parent):
                raise ValueError('Primer3 candidate target/anchor parent mismatch')
        if row['candidate_id'] in existing:
            raise ValueError('Primer3 candidate already persisted')
        if row['candidate_id'] in trace_targets and trace_targets[row['candidate_id']] != row['target_id']:
            raise ValueError('Primer3 provenance target identity mismatch')
    if not rows:
        return
    with batch_transaction(conn):
        _insert_candidate_primer3_values(conn, normalized)
        conn.executemany(
            '''INSERT INTO provenance_candidate_trace
               (run_id,candidate_id,target_id,primer3_summary_json,trace_status)
               VALUES (?,?,?,?, 'PRIMER3_PERSISTED')
               ON CONFLICT(run_id,candidate_id) DO UPDATE SET
               primer3_summary_json=excluded.primer3_summary_json''',
            [(run_id, row['candidate_id'], row['target_id'], payload)
             for row, payload in zip(rows, metadata)],
        )


def _insert_candidate_primer3_values(conn, rows):
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(candidate_primer3_eval)")}
    has_screening_state = "screening_state" in columns
    column_sql = """
            candidate_id,
            target_id,
            anchor_id,
            pair_scope,
            screen_pass,
            eval_status,
            eval_message,
            primer3_profile_id,
            adaptor_5p_asset_id,
            adaptor_3p_asset_id,
            left_probe_seq,
            right_probe_seq,
            left_augmented_seq,
            right_augmented_seq,
            base_left_tm,
            base_right_tm,
            base_left_self_any_th,
            base_left_self_end_th,
            base_left_hairpin_th,
            base_right_self_any_th,
            base_right_self_end_th,
            base_right_hairpin_th,
            base_pair_compl_any_th,
            base_pair_compl_end_th,
            primer3_penalty,
            primer3_metrics_valid,
            primer3_tm_valid
    """
    placeholders = "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?"
    if has_screening_state:
        column_sql += ",\n            screening_state"
        placeholders += ", ?"
    conn.executemany(
        f"""
        INSERT INTO candidate_primer3_eval (
            {column_sql}
        )
        VALUES ({placeholders})
        """,
        [
            tuple(
                list(
                    (
                row["candidate_id"], row["target_id"], row["anchor_id"], row["pair_scope"], row["screen_pass"],
                row["eval_status"], row["eval_message"], row["primer3_profile_id"], row["adaptor_5p_asset_id"], row["adaptor_3p_asset_id"],
                row["left_probe_seq"], row["right_probe_seq"], row["left_augmented_seq"], row["right_augmented_seq"],
                row["base_left_tm"], row["base_right_tm"], row["base_left_self_any_th"], row["base_left_self_end_th"], row["base_left_hairpin_th"],
                row["base_right_self_any_th"], row["base_right_self_end_th"], row["base_right_hairpin_th"], row["base_pair_compl_any_th"], row["base_pair_compl_end_th"],
                row["primer3_penalty"],
                row.get("primer3_metrics_valid"),
                row.get("primer3_tm_valid"),
                    )
                )
                + ([row.get("screening_state", "UNKNOWN_LEGACY")] if has_screening_state else [])
            )
            for row in rows
        ],
    )


def _insert_display_candidate_subset_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    # Validate the whole batch before SQLite can coerce NaN to NULL.
    _validate_unique_score_rows(rows, require_rank=True)
    for row in rows:
        _validate_selected_candidate(row, require_rank=True)
        _writer_identity(
            conn, row, candidate=True, require_anchor=False, standalone=standalone,
        )
        if not isinstance(row.get("selection_reason"), str) or not row["selection_reason"].strip():
            raise ScientificScoreError("Missing selected candidate selection_reason")
    _execute_score_batch(conn,
        """
        INSERT INTO display_candidate_subset (
            candidate_id,
            target_id,
            rank_index,
            tile_start_1based,
            tile_end_1based,
            primer3_penalty,
            selection_score,
            eligible_for_ranking,
            score_contract_version,
            selection_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["candidate_id"],
                row["target_id"],
                row["rank_index"],
                row["tile_start_1based"],
                row["tile_end_1based"],
                row["primer3_penalty"],
                row.get("selection_score"),
                row.get("eligible_for_ranking", 1),
                row.get("score_contract_version", SCORE_CONTRACT_VERSION),
                row["selection_reason"],
            )
            for row in rows
        ],
    )


# [P313/P314] begin
def _insert_candidate_score_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    _validate_unique_score_rows(rows)
    for row in rows:
        _validate_candidate_score(row)
        _writer_identity(
            conn, row, candidate=True, require_anchor=False, standalone=standalone,
        )
    _execute_score_batch(conn,
        """
        INSERT INTO candidate_score (
            candidate_id,
            target_id,
            eligible_for_ranking,
            selection_score,
            structure_adjusted_score,
            structure_status,
            tm_component_score,
            primer3_component_score,
            repeat_component_score,
            structure_component_score,
            component_weights_json,
            normalization_params_json,
            score_contract_version,
            stage
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["candidate_id"],
                row["target_id"],
                row.get("eligible_for_ranking", 0),
                row.get("selection_score"),
                row.get("structure_adjusted_score"),
                row.get("structure_status", "not_requested"),
                row.get("tm_component_score"),
                row.get("primer3_component_score"),
                row.get("repeat_component_score"),
                row.get("structure_component_score"),
                row.get("component_weights_json", "{}"),
                row.get("normalization_params_json", "{}"),
                row.get("score_contract_version", SCORE_CONTRACT_VERSION),
                row.get("stage", "pre_structure"),
            )
            for row in rows
        ],
    )


def _update_candidate_score_structure_result(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    structure_status: str,
    structure_component_score: float | None = None,
    structure_adjusted_score: float | None = None,
    component_weights_json: str | None = None,
    structure_status_reason: str | None = None,
) -> None:
    """[P314B/P314D/P317-2] Records the outcome of the post-selection
    structure QC attempt for one candidate. `structure_status` must be one
    of "completed", "engine_failed", or "skipped" (callers never call this for
    "not_requested" -- that's the row's value from insertion and is left
    alone). On engine_failed, structure_component_score/
    structure_adjusted_score are left NULL -- callers must NOT pass a
    Tm+Primer3+Repeat-only fallback value as if it were structure-adjusted;
    that would silently misrepresent a failure as success.

    `structure_status_reason` is an optional machine-readable reason string
    (e.g. "history_db_unavailable" for a runtime/configuration failure, as
    opposed to a per-candidate engine error) -- see the
    history_db_path-missing branch in main().
    """
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise ScientificScoreError("Missing structure score candidate_id")
    if structure_status not in ("completed", "engine_failed", "skipped"):
        raise ScientificScoreError("Invalid structure update status")
    values = {"structure_component_score": structure_component_score,
              "structure_adjusted_score": structure_adjusted_score}
    for key, maximum in (("structure_component_score", 1), ("structure_adjusted_score", 100)):
        if structure_status == "completed":
            _require_selected_number(values, key, minimum=0, maximum=maximum)
        elif values[key] is not None:
            raise ScientificScoreError("Unperformed structure QC must have NULL structure scores")
    if component_weights_json is not None:
        cursor = conn.execute(
            """
            UPDATE candidate_score
            SET structure_status = ?,
                structure_status_reason = ?,
                structure_component_score = ?,
                structure_adjusted_score = ?,
                component_weights_json = ?,
                stage = 'final'
            WHERE candidate_id = ?
            """,
            (
                structure_status,
                structure_status_reason,
                structure_component_score,
                structure_adjusted_score,
                component_weights_json,
                candidate_id,
            ),
        )
    else:
        cursor = conn.execute(
            """
            UPDATE candidate_score
            SET structure_status = ?,
                structure_status_reason = ?,
                structure_component_score = ?,
                structure_adjusted_score = ?,
                stage = 'final'
            WHERE candidate_id = ?
            """,
            (
                structure_status,
                structure_status_reason,
                structure_component_score,
                structure_adjusted_score,
                candidate_id,
            ),
        )
    if cursor.rowcount != 1:
        raise ScientificScoreError(
            f"Structure score update affected {cursor.rowcount} rows for candidate_id={candidate_id!r}"
        )
# [P313/P314] end



def _primer3_cfg_from_run_context(run_context: dict[str, object]) -> dict[str, float | None]:
    design_defaults_snapshot = dict((run_context or {}).get("design_defaults_snapshot") or {})
    primer3_cfg = dict(design_defaults_snapshot.get("primer3") or {})
    resolved = {
        "tm_min": _to_float_or_none(primer3_cfg.get("tm_min")),
        "tm_pref": _to_float_or_none(primer3_cfg.get("tm_pref")),
        "tm_max": _to_float_or_none(primer3_cfg.get("tm_max")),
    }
    resolved.update({key: primer3_cfg.get(key, value) for key, value in PRIMER3_CHEMISTRY.items()})
    return resolved


def _value_or_default(raw: dict[str, object], key: str, default: object) -> object:
    value = raw.get(key, default)
    return default if value is None or value == "" else value


def _int_config_value(raw: dict[str, object], key: str, default: int, *, min_value: int | None = None) -> int:
    value = int(_value_or_default(raw, key, default))
    if min_value is not None and value < min_value:
        raise ValueError(f"{key} must be >= {min_value}; got {value}.")
    return value


def _float_config_value(raw: dict[str, object], key: str, default: float, *, min_value: float | None = None) -> float:
    value = float(_value_or_default(raw, key, default))
    if min_value is not None and value < min_value:
        raise ValueError(f"{key} must be >= {min_value}; got {value}.")
    return value


def _to_float_or_none(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_float(mapping: dict[str, object] | None, *keys: str) -> float | None:
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        value = _to_float_or_none(mapping.get(key))
        if value is not None:
            return value
    return None


def _extract_primer3_tm_metrics(
    base_result: dict[str, object] | None,
    pair_result: dict[str, object] | None,
) -> tuple[float | None, float | None, float | None]:
    left_tm = _first_float(
        base_result,
        "left_tm",
        "PRIMER_LEFT_0_TM",
        "primer_left_tm",
        "left_primer_tm",
    )
    right_tm = _first_float(
        base_result,
        "right_tm",
        "PRIMER_RIGHT_0_TM",
        "primer_right_tm",
        "right_primer_tm",
    )
    pair_tm = _first_float(
        pair_result,
        "pair_tm",
        "PRIMER_PAIR_0_PRODUCT_TM",
        "product_tm",
    )
    return left_tm, right_tm, pair_tm



def _tm_group_key(row: dict[str, object]) -> tuple[str, str, int]:
    candidate_id = str(row.get("candidate_id") or "")
    if not candidate_id:
        raise ValueError("Tm filtering requires candidate_id for every row.")
    return (
        str(row.get("target_id") or ""),
        str(row.get("anchor_id") or ""),
        int(row.get("gap_nt") or 0),
    )


def _tm_left_key(row: dict[str, object]) -> tuple[object, ...]:
    candidate_id = str(row.get("candidate_id") or "")
    if not candidate_id:
        raise ValueError("Tm filtering requires candidate_id for every row.")
    return (
        candidate_id,
        str(row.get("target_id") or ""),
        str(row.get("anchor_id") or ""),
        int(row.get("gap_nt") or 0),
        int(row.get("left_len_nt") or 0),
        int(row.get("left_start_1based") or 0),
        int(row.get("left_end_1based") or 0),
        str(row.get("left_seq") or ""),
    )


def _tm_right_key(row: dict[str, object]) -> tuple[object, ...]:
    candidate_id = str(row.get("candidate_id") or "")
    if not candidate_id:
        raise ValueError("Tm filtering requires candidate_id for every row.")
    return (
        candidate_id,
        str(row.get("target_id") or ""),
        str(row.get("anchor_id") or ""),
        int(row.get("gap_nt") or 0),
        int(row.get("right_len_nt") or 0),
        int(row.get("right_start_1based") or 0),
        int(row.get("right_end_1based") or 0),
        str(row.get("right_seq") or ""),
    )


def _rank_tm_candidates(
    candidates: dict[tuple[object, ...], dict[str, object]],
    *,
    tm_pref: float | None,
) -> tuple[set[tuple[object, ...]], dict[tuple[object, ...], int]]:
    ranked_items: list[tuple[tuple[object, ...], tuple[object, ...]]] = []
    for candidate_key, candidate in candidates.items():
        tm_value = _to_float_or_none(candidate.get("tm"))
        if tm_value is None:
            continue
        distance = abs(tm_value - tm_pref) if tm_pref is not None else 0.0
        ranked_items.append((candidate_key, (distance, tm_value, candidate_key)))

    ranked_items.sort(key=lambda item: item[1])

    allowed_keys: set[tuple[object, ...]] = set()
    rank_map: dict[tuple[object, ...], int] = {}
    for rank_idx, (candidate_key, _sort_key) in enumerate(ranked_items, start=1):
        allowed_keys.add(candidate_key)
        rank_map[candidate_key] = rank_idx
    return allowed_keys, rank_map


def _tm_first_reject_reason(
    *,
    left_tm: object,
    right_tm: object,
    tm_min: float | None,
    tm_max: float | None,
) -> str | None:
    """Conservative pre-BLAST Tm predicate for experimental evaluation.

    Only finite Primer3 Tm values outside an explicitly configured inclusive
    range are prunable. Missing, non-numeric, or non-finite values return None
    so the caller falls through to the existing full pipeline.
    """
    if tm_min is None or tm_max is None:
        return None
    try:
        minimum = float(tm_min)
        maximum = float(tm_max)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(minimum) or not math.isfinite(maximum) or minimum > maximum:
        return None

    values: list[tuple[str, float]] = []
    for label, value in (("left", left_tm), ("right", right_tm)):
        if not _is_valid_primer3_metric(value):
            return None
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(numeric):
            return None
        values.append((label, numeric))

    rejected = [label for label, value in values if value < minimum or value > maximum]
    if not rejected:
        return None
    return "tm_first_" + "_".join(rejected) + "_out_of_range"


def _experimental_tm_first_enabled(run_context: dict[str, object] | None = None) -> bool:
    return bool(_optimization_flags(run_context)["tm_first_preblast"])


def _primer3_direct_tm_settings(primer3_cfg: dict[str, float | None]) -> dict[str, object]:
    tm_formula = primer3_cfg.get("tm_formula", PRIMER3_CHEMISTRY["tm_formula"])
    salt_corrections = primer3_cfg.get("salt_corrections", PRIMER3_CHEMISTRY["salt_corrections"])
    if int(tm_formula) != 1 or int(salt_corrections) != 1:
        raise ValueError(
            "Stage A direct Tm is only qualified for Primer3 tm_formula=1 and salt_corrections=1."
        )
    return {
        "mv_conc": float(primer3_cfg.get("salt_monovalent_mM", PRIMER3_CHEMISTRY["salt_monovalent_mM"])),
        "dv_conc": float(primer3_cfg.get("salt_divalent_mM", PRIMER3_CHEMISTRY["salt_divalent_mM"])),
        "dntp_conc": float(primer3_cfg.get("dntp_mM", PRIMER3_CHEMISTRY["dntp_mM"])),
        "dna_conc": float(primer3_cfg.get("dna_concentration_nM", PRIMER3_CHEMISTRY["dna_concentration_nM"])),
        "tm_method": "santalucia",
        "salt_corrections_method": "santalucia",
    }


def _primer3_python_version() -> str:
    try:
        return importlib.metadata.version("primer3-py")
    except importlib.metadata.PackageNotFoundError:
        return "UNKNOWN"


def _calculate_direct_arm_tms(
    sequences: set[str],
    primer3_cfg: dict[str, float | None],
) -> tuple[dict[str, float | None], dict[str, str], dict[str, object]]:
    settings = _primer3_direct_tm_settings(primer3_cfg)
    try:
        import primer3  # type: ignore[import-not-found]
    except Exception as exc:
        raise RuntimeError(
            "primer3-py is required in the active Split Probe Designer Python environment "
            "for experimental Stage A direct Tm calculation. Install the declared "
            "primer3-py>=2.3,<3 dependency or disable tm_first_preblast."
        ) from exc

    tms: dict[str, float | None] = {}
    errors: dict[str, str] = {}
    for seq in sorted(sequences):
        try:
            value = primer3.calc_tm(seq, **settings)
        except Exception as exc:
            tms[seq] = None
            errors[seq] = f"{type(exc).__name__}: {exc}"
            continue
        tms[seq] = float(value)

    metadata = {
        "primer3_py_version": _primer3_python_version(),
        "settings": settings,
        "unique_arm_sequence_count": len(sequences),
        "tm_error_count": len(errors),
        "direct_tm_runner": sys.executable,
    }
    return tms, errors, metadata


def _build_preblast_tm_first_rows(
    *,
    run_context: dict[str, object],
    child_rows: list[dict[str, object]],
    tile_pass_anchor_ids: set[str],
    emit,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Stage-A experimental direct target-arm Tm screen.

    This gate uses Primer3's direct sequence Tm API on target-binding arm
    sequences only. Full Primer3 pair/structure evaluation remains downstream
    after BLAST. A candidate is rejected only when both arm Tm values are valid
    finite numbers and at least one is definitely outside the configured
    inclusive range; any calculation error or invalid value falls through.
    """
    enabled = _experimental_tm_first_enabled(run_context)
    primer3_cfg = _primer3_cfg_from_run_context(run_context)
    tm_min = primer3_cfg.get("tm_min")
    tm_max = primer3_cfg.get("tm_max")
    candidate_rows = [
        row
        for row in child_rows
        if int(row.get("pass_pair", 0) or 0) == 1 and str(row.get("anchor_id") or "") in tile_pass_anchor_ids
    ]
    summary: dict[str, object] = {
        "enabled": enabled,
        "policy": "CONSERVATIVE_PRIMER3_ARM_TM_V1" if enabled else "DISABLED_EXPERIMENTAL_BASELINE",
        "tm_min": tm_min,
        "tm_max": tm_max,
        "candidate_count": len(candidate_rows),
        "primer3_record_count": 0,
        "direct_tm_arm_sequence_count": 0,
        "direct_tm_error_count": 0,
        "rejected_count": 0,
        "fallthrough_count": len(candidate_rows),
        "ambiguous_count": 0,
        "missing_result_count": 0,
        "primer3_error_count": 0,
        "invalid_or_missing_tm_count": 0,
        "rejected_candidate_ids": [],
    }
    if not enabled or not candidate_rows:
        return [], summary

    arm_sequences = {
        str(row.get(key) or "")
        for row in candidate_rows
        for key in ("left_seq", "right_seq")
        if str(row.get(key) or "")
    }
    arm_tms, arm_errors, direct_tm_metadata = _calculate_direct_arm_tms(arm_sequences, primer3_cfg)
    summary.update(direct_tm_metadata)
    summary["direct_tm_arm_sequence_count"] = direct_tm_metadata["unique_arm_sequence_count"]
    summary["direct_tm_error_count"] = direct_tm_metadata["tm_error_count"]
    emit(
        "[design-run][tm-first] "
        f"direct_tm_arm_sequence_count={summary['direct_tm_arm_sequence_count']} "
        f"direct_tm_error_count={summary['direct_tm_error_count']}"
    )

    rows: list[dict[str, object]] = []
    rejected_ids: list[str] = []
    ambiguous_count = 0
    missing_result_count = 0
    primer3_error_count = 0
    invalid_or_missing_tm_count = 0

    for child in candidate_rows:
        candidate_id = str(child["candidate_id"])
        left_tm: float | None = None
        right_tm: float | None = None
        decision = "FALLTHROUGH"
        reason = "tm_first_not_rejected"
        primer3_error = ""
        warning = ""
        left_seq = str(child.get("left_seq") or "")
        right_seq = str(child.get("right_seq") or "")
        left_tm = arm_tms.get(left_seq)
        right_tm = arm_tms.get(right_seq)
        left_error = arm_errors.get(left_seq, "")
        right_error = arm_errors.get(right_seq, "")

        if not left_seq or not right_seq:
            decision = "FALLTHROUGH_AMBIGUOUS"
            reason = "missing_arm_sequence"
            missing_result_count += 1
            ambiguous_count += 1
        elif left_error or right_error:
            decision = "FALLTHROUGH_AMBIGUOUS"
            reason = "direct_tm_error"
            primer3_error = "; ".join(part for part in (left_error, right_error) if part)
            primer3_error_count += 1
            ambiguous_count += 1
        elif not (_is_valid_primer3_metric(left_tm) and _is_valid_primer3_metric(right_tm)):
            decision = "FALLTHROUGH_AMBIGUOUS"
            reason = "invalid_or_missing_direct_tm"
            invalid_or_missing_tm_count += 1
            ambiguous_count += 1
        else:
            reject_reason = _tm_first_reject_reason(
                left_tm=left_tm,
                right_tm=right_tm,
                tm_min=tm_min,
                tm_max=tm_max,
            )
            if reject_reason is not None:
                decision = "REJECT"
                reason = reject_reason
                rejected_ids.append(candidate_id)

        rows.append(
            {
                "candidate_id": candidate_id,
                "target_id": str(child["target_id"]),
                "anchor_id": str(child["anchor_id"]),
                "left_len_nt": int(child["left_len_nt"]),
                "right_len_nt": int(child["right_len_nt"]),
                "left_tm": left_tm,
                "right_tm": right_tm,
                "decision": decision,
                "reason": reason,
                "primer3_error": primer3_error,
                "primer3_warning": warning,
            }
        )

    summary.update(
        {
            "rejected_count": len(rejected_ids),
            "fallthrough_count": len(candidate_rows) - len(rejected_ids),
            "ambiguous_count": ambiguous_count,
            "missing_result_count": missing_result_count,
            "primer3_error_count": primer3_error_count,
            "invalid_or_missing_tm_count": invalid_or_missing_tm_count,
            "rejected_candidate_ids": rejected_ids,
        }
    )
    emit(
        f"[design-run][tm-first] rejected_count={len(rejected_ids)} "
        f"fallthrough_count={summary['fallthrough_count']} ambiguous_count={ambiguous_count}"
    )
    return rows, summary


def _write_preblast_tm_first_tsv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "candidate_id",
                "target_id",
                "anchor_id",
                "left_len_nt",
                "right_len_nt",
                "left_tm",
                "right_tm",
                "decision",
                "reason",
                "primer3_error",
                "primer3_warning",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["candidate_id"],
                    row["target_id"],
                    row["anchor_id"],
                    row["left_len_nt"],
                    row["right_len_nt"],
                    row["left_tm"],
                    row["right_tm"],
                    row["decision"],
                    row["reason"],
                    row["primer3_error"],
                    row["primer3_warning"],
                ]
            )


def _apply_tm_filters_and_preference(
    run_context: dict[str, object],
    candidate_primer3_rows: list[dict[str, object]],
    emit,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    primer3_cfg = _primer3_cfg_from_run_context(run_context)
    tm_min = primer3_cfg.get("tm_min")
    tm_pref = primer3_cfg.get("tm_pref")
    tm_max = primer3_cfg.get("tm_max")

    summary: dict[str, object] = {
        "tm_filter_enabled": bool(tm_min is not None and tm_max is not None),
        "tm_pref_enabled": bool(tm_pref is not None),
        "tm_min": tm_min,
        "tm_pref": tm_pref,
        "tm_max": tm_max,
        "group_count": 0,
        "rows_before": len(candidate_primer3_rows),
        "rows_after": 0,
        "rejected_group_count": 0,
        "rejected_groups": [],
    }

    if not candidate_primer3_rows:
        return candidate_primer3_rows, summary

    grouped_rows: dict[tuple[str, str, int], list[dict[str, object]]] = {}
    for row in candidate_primer3_rows:
        grouped_rows.setdefault(_tm_group_key(row), []).append(row)

    summary["group_count"] = len(grouped_rows)
    filtered_rows: list[dict[str, object]] = []

    for group_key, group_rows in grouped_rows.items():
        left_candidates: dict[tuple[object, ...], dict[str, object]] = {}
        right_candidates: dict[tuple[object, ...], dict[str, object]] = {}

        for row in group_rows:
            left_key = _tm_left_key(row)
            if left_key not in left_candidates:
                left_candidates[left_key] = {
                    "tm": _to_float_or_none(row.get("left_tm")),
                    "row": row,
                }

            right_key = _tm_right_key(row)
            if right_key not in right_candidates:
                right_candidates[right_key] = {
                    "tm": _to_float_or_none(row.get("right_tm")),
                    "row": row,
                }

        left_before = len(left_candidates)
        right_before = len(right_candidates)

        if tm_min is not None and tm_max is not None:
            left_candidates = {
                key: candidate
                for key, candidate in left_candidates.items()
                if candidate.get("tm") is not None and tm_min <= float(candidate["tm"]) <= tm_max
            }
            right_candidates = {
                key: candidate
                for key, candidate in right_candidates.items()
                if candidate.get("tm") is not None and tm_min <= float(candidate["tm"]) <= tm_max
            }

        left_after = len(left_candidates)
        right_after = len(right_candidates)

        target_id, anchor_id, gap_nt = group_key
        emit(
            f"[design-run][tm-filter] anchor={anchor_id} gap_nt={gap_nt} "
            f"left_before={left_before} left_after={left_after} "
            f"right_before={right_before} right_after={right_after}"
        )

        if left_after == 0 or right_after == 0:
            reject_reason = "left_empty" if left_after == 0 else "right_empty"
            emit(
                f"[design-run][tm-filter] anchor={anchor_id} gap_nt={gap_nt} "
                f"rejected_by_tm={reject_reason}"
            )
            rejected_groups = list(summary["rejected_groups"])
            rejected_groups.append(
                {
                    "target_id": target_id,
                    "anchor_id": anchor_id,
                    "gap_nt": gap_nt,
                    "reason": reject_reason,
                    "left_before": left_before,
                    "left_after": left_after,
                    "right_before": right_before,
                    "right_after": right_after,
                }
            )
            summary["rejected_groups"] = rejected_groups
            summary["rejected_group_count"] = int(summary["rejected_group_count"]) + 1
            continue

        left_allowed_keys, left_rank_map = _rank_tm_candidates(left_candidates, tm_pref=tm_pref)
        right_allowed_keys, right_rank_map = _rank_tm_candidates(right_candidates, tm_pref=tm_pref)

        for row in group_rows:
            left_key = _tm_left_key(row)
            right_key = _tm_right_key(row)
            if left_key not in left_allowed_keys or right_key not in right_allowed_keys:
                continue

            ranked_row = dict(row)
            ranked_row["left_tm_pref_rank"] = int(left_rank_map.get(left_key, 10**9))
            ranked_row["right_tm_pref_rank"] = int(right_rank_map.get(right_key, 10**9))
            ranked_row["tm_pref_rank"] = int(
                ranked_row["left_tm_pref_rank"] + ranked_row["right_tm_pref_rank"]
            )
            filtered_rows.append(ranked_row)

    summary["rows_after"] = len(filtered_rows)
    return filtered_rows, summary



def _weighted_interval_schedule_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    if not rows:
        return []
    for row in rows:
        _require_finite_scores(**{key: row.get(key) for key in
                                 ('selection_score', 'subset_weight', 'subset_penalty')})

    ordered_rows = sorted(
        (dict(row) for row in rows),
        key=lambda row: (
            int(row.get("tile_end_1based") or 0),
            int(row.get("tile_start_1based") or 0),
            float(row.get("subset_penalty") or 0.0),
            str(row.get("candidate_id") or ""),
        ),
    )

    ends = [int(row.get("tile_end_1based") or 0) for row in ordered_rows]
    prev_compatible: list[int] = [-1] * len(ordered_rows)

    for idx, row in enumerate(ordered_rows):
        start = int(row.get("tile_start_1based") or 0)
        lo = 0
        hi = idx - 1
        best = -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if ends[mid] < start:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        prev_compatible[idx] = best

    dp: list[float] = [0.0] * (len(ordered_rows) + 1)

    for idx in range(1, len(ordered_rows) + 1):
        row = ordered_rows[idx - 1]
        include_weight = float(row.get("subset_weight") or 0.0) + dp[prev_compatible[idx - 1] + 1]
        exclude_weight = dp[idx - 1]
        _require_finite_scores(schedule_total=include_weight)
        dp[idx] = include_weight if include_weight > exclude_weight else exclude_weight

    selected_reversed: list[dict[str, object]] = []
    idx = len(ordered_rows)
    while idx > 0:
        row = ordered_rows[idx - 1]
        include_weight = float(row.get("subset_weight") or 0.0) + dp[prev_compatible[idx - 1] + 1]
        exclude_weight = dp[idx - 1]
        if include_weight > exclude_weight:
            selected_reversed.append(row)
            idx = prev_compatible[idx - 1] + 1
        else:
            idx -= 1

    selected_rows = list(reversed(selected_reversed))
    selected_rows.sort(
        key=lambda row: (
            str(row.get("target_id") or ""),
            int(row.get("tile_start_1based") or 0),
            int(row.get("tile_end_1based") or 0),
            float(row.get("subset_penalty") or 0.0),
            str(row.get("candidate_id") or ""),
        )
    )
    return selected_rows


def _select_qc_candidate_subset(
    *,
    run_context: dict,
    child_rows: list[dict[str, object]],
    candidate_primer3_rows: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]], dict[str, object], list[dict[str, object]]]:
    """[P313/P314] Computes `selection_score` from Tm + Primer3 +
    Repeat/complexity only (all cheap to compute for every eligible
    candidate). This is the single source of truth for non-overlap subset
    selection, rank_index, and (in results_tab.py) default Results ordering
    and the "Rank" column.

    Structure QC is intentionally excluded from selection_score -- it only
    runs on the already-selected subset (external RNAfold/RNAstructure
    process per candidate; a P314B cost estimate against a real run
    measured ~15ms/call and found that running it on the full eligible
    population instead of the ~50-candidate subset would take on the order
    of 13 hours for this user's largest real run, vs. ~1.5s today -- see
    docs/phase1_audit_P314A_P314D.md). Structure quality is folded in
    afterward as a separate `structure_adjusted_score` (main()'s stage-2
    update, after full-probe QC runs) that is purely a supplementary
    display value: it never changes which candidates were selected or
    their rank_index/Rank.
    """
    child_by_id = {str(row["candidate_id"]): row for row in child_rows}
    from .structure_selection import enabled as structure_aware_enabled
    subset_limit = None if structure_aware_enabled(run_context) else _resolve_subset_candidate_limit(run_context)
    score_cfg = _score_contract_config(run_context)
    primer3_cfg = _primer3_cfg_from_run_context(run_context)
    candidate_gen_cfg = _candidate_generation_config(run_context)
    entropy_min = float(candidate_gen_cfg.get("low_complexity_entropy_min"))

    component_weights = {
        "tm": float(score_cfg["tm_quality_weight"]),
        "primer3": float(score_cfg["primer3_quality_weight"]),
        "repeat": float(score_cfg["repeat_quality_weight"]),
    }

    ranked_candidates: list[dict[str, object]] = []
    ineligible_count = 0
    for row in candidate_primer3_rows:
        if str(row.get("eval_status") or "") != "completed":
            continue
        child = child_by_id.get(str(row.get("candidate_id") or ""))
        if child is None:
            continue

        left_start = int(child.get("left_start_1based") or 0)
        left_end = int(child.get("left_end_1based") or 0)
        right_start = int(child.get("right_start_1based") or 0)
        right_end = int(child.get("right_end_1based") or 0)

        tile_start = min(left_start, right_start)
        tile_end = max(left_end, right_end)

        try:
            primer3_penalty = float(row.get("primer3_penalty") or 0.0)
        except Exception:
            primer3_penalty = 0.0

        tm_quality = _tm_component_quality(
            _to_float_or_none(row.get("left_tm")),
            _to_float_or_none(row.get("right_tm")),
            tm_min=primer3_cfg.get("tm_min"),
            tm_pref=primer3_cfg.get("tm_pref"),
            tm_max=primer3_cfg.get("tm_max"),
        )
        primer3_quality = _primer3_component_quality(
            primer3_penalty, reference_max=float(score_cfg["primer3_penalty_reference_max"])
        )
        repeat_quality = _repeat_component_quality(
            _to_float_or_none(child.get("left_low_complexity_score")),
            _to_float_or_none(child.get("right_low_complexity_score")),
            entropy_min=entropy_min,
        )

        component_qualities = {"tm": tm_quality, "primer3": primer3_quality, "repeat": repeat_quality}
        eligible, selection_score, active_weights = _weighted_final_score(
            component_qualities,
            component_weights,
            mandatory_components=("tm", "primer3", "repeat"),
        )
        _require_finite_scores(selection_score=selection_score)

        ranked = dict(row)
        ranked["tile_start_1based"] = tile_start
        ranked["tile_end_1based"] = tile_end
        ranked["eligible_for_ranking"] = 1 if eligible else 0
        ranked["tm_component_score"] = tm_quality
        ranked["primer3_component_score"] = primer3_quality
        ranked["repeat_component_score"] = repeat_quality
        # [P314B] structure_adjusted_score/structure_status are only ever
        # set by main()'s stage-2 update (after full-probe QC actually runs,
        # if it does at all) -- never computed or guessed here.
        ranked["structure_component_score"] = None
        ranked["structure_adjusted_score"] = None
        ranked["structure_status"] = "not_requested"
        ranked["selection_score"] = selection_score
        ranked["score_contract_version"] = SCORE_CONTRACT_VERSION
        ranked["component_weights_json"] = json.dumps(active_weights, sort_keys=True)
        ranked["normalization_params_json"] = json.dumps(
            {
                "tm_min": primer3_cfg.get("tm_min"),
                "tm_pref": primer3_cfg.get("tm_pref"),
                "tm_max": primer3_cfg.get("tm_max"),
                "primer3_penalty_reference_max": score_cfg["primer3_penalty_reference_max"],
                "primer3_normalization_method": score_cfg["primer3_normalization_method"],
                "primer3_reference_basis": score_cfg["primer3_reference_basis"],
                "low_complexity_entropy_min": entropy_min,
                "dinucleotide_entropy_max_bits": _DINUCLEOTIDE_ENTROPY_MAX_BITS,
                "structure_score_reference": score_cfg["structure_score_reference"],
            },
            sort_keys=True,
        )
        if not eligible:
            ineligible_count += 1
            continue

        # subset_weight/subset_penalty feed _weighted_interval_schedule_rows,
        # which maximizes total subset_weight among non-overlapping
        # intervals; subset_penalty is only used there as an ascending
        # tie-break, so lower-must-mean-better is preserved via 100-score.
        ranked["subset_weight"] = float(selection_score)
        ranked["subset_penalty"] = round(100.0 - float(selection_score), 4)
        ranked_candidates.append(ranked)

    dp_selected_rows: list[dict[str, object]] = []
    grouped_by_target: dict[str, list[dict[str, object]]] = {}
    for row in ranked_candidates:
        target_id = str(row.get("target_id") or "")
        grouped_by_target.setdefault(target_id, []).append(row)

    for target_id in sorted(grouped_by_target):
        dp_selected_rows.extend(_weighted_interval_schedule_rows(grouped_by_target[target_id]))

    _validate_unique_score_rows(dp_selected_rows)
    for row in dp_selected_rows:
        _validate_selected_candidate(row, require_rank=False)
        for key in ("subset_weight", "subset_penalty"):
            _require_selected_number(row, key, minimum=0, maximum=100)
        for key in ("tm_component_score", "primer3_component_score", "repeat_component_score"):
            _require_selected_number(row, key, minimum=0, maximum=1)

    # [P313/P314] Rank purely by selection_score (eligible-only population,
    # DESC, candidate_id ASC tie-break) -- this determines both which
    # candidates survive the subset_limit truncation and the rank_index
    # each gets. Non-overlap membership itself was already decided by the
    # DP pass above; this only orders/limits the DP's output. rank_index
    # here is the sole source of truth for Results' "Rank" column --
    # structure_adjusted_score (computed later, if at all) never
    # re-orders this.
    dp_selected_rows.sort(
        key=lambda row: (
            -(float(row.get("selection_score") or 0.0)),
            str(row.get("candidate_id") or ""),
        )
    )

    if subset_limit is not None and subset_limit > 0:
        selected_rows = dp_selected_rows[:subset_limit]
    else:
        selected_rows = dp_selected_rows

    selected_subset_rows: list[dict[str, object]] = []
    for rank_index, row in enumerate(selected_rows, start=1):
        target_id = str(row.get("target_id") or "")
        tile_start = int(row["tile_start_1based"])
        tile_end = int(row["tile_end_1based"])
        selected_subset_rows.append(
            {
                "candidate_id": str(row.get("candidate_id") or ""),
                "target_id": target_id,
                "rank_index": rank_index,
                "tile_start_1based": tile_start,
                "tile_end_1based": tile_end,
                "primer3_penalty": float(row.get("primer3_penalty") or 0.0),
                "selection_score": float(row.get("selection_score") or 0.0),
                "eligible_for_ranking": int(row.get("eligible_for_ranking") or 0),
                "score_contract_version": str(row.get("score_contract_version") or SCORE_CONTRACT_VERSION),
                "selection_reason": "weighted_interval_scheduling_selection_score_v1",
            }
        )

    summary = {
        "selection_mode": "weighted_interval_scheduling_selection_score_v1",
        "score_contract_version": SCORE_CONTRACT_VERSION,
        "subset_limit": subset_limit,
        "raw_completed_candidate_count": len(ranked_candidates) + ineligible_count,
        "eligible_for_ranking_count": len(ranked_candidates),
        "ineligible_for_ranking_count": ineligible_count,
        "subset_candidate_count": len(selected_rows),
        "subset_target_count": len({str(row["target_id"]) for row in selected_subset_rows}),
    }
    # ranked_candidates (pre-DP, pre-truncation) carries the full component
    # breakdown for every eligible candidate and is returned separately for
    # candidate_score persistence -- selected_rows (first return value)
    # remains just the DP-selected + subset_limit-truncated population, since
    # that's what the (expensive, external-process-driven) full-probe
    # structure QC loop iterates over.
    return selected_rows, selected_subset_rows, summary, ranked_candidates


def _write_candidate_primer3_tsv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow([
            "candidate_id","target_id","anchor_id","pair_scope","screen_pass","eval_status","eval_message",
            "primer3_profile_id","adaptor_5p_asset_id","adaptor_3p_asset_id",
            "left_probe_seq","right_probe_seq","left_augmented_seq","right_augmented_seq",
            "base_left_tm","base_right_tm","base_left_self_any_th","base_left_self_end_th","base_left_hairpin_th",
            "base_right_self_any_th","base_right_self_end_th","base_right_hairpin_th","base_pair_compl_any_th","base_pair_compl_end_th",
            "primer3_penalty",
        ])
        for row in rows:
            writer.writerow([
                row["candidate_id"], row["target_id"], row["anchor_id"], row["pair_scope"], row["screen_pass"], row["eval_status"], row["eval_message"],
                row["primer3_profile_id"], row["adaptor_5p_asset_id"], row["adaptor_3p_asset_id"],
                row["left_probe_seq"], row["right_probe_seq"], row["left_augmented_seq"], row["right_augmented_seq"],
                row["base_left_tm"], row["base_right_tm"], row["base_left_self_any_th"], row["base_left_self_end_th"], row["base_left_hairpin_th"],
                row["base_right_self_any_th"], row["base_right_self_end_th"], row["base_right_hairpin_th"], row["base_pair_compl_any_th"], row["base_pair_compl_end_th"],
                row["primer3_penalty"],
            ])
# [P0060a-r2] end


# [P0052] begin
def _collect_tile_screen_rows(child_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped: dict[str, dict[str, object]] = {}
    for row in child_rows:
        if int(row.get("pass_pair", 0) or 0) != 1:
            continue
        anchor_id = str(row["anchor_id"])
        target_id = str(row["target_id"])
        rank_key = (
            int(row["left_len_nt"]) + int(row["right_len_nt"]),
            int(row["left_len_nt"]),
            int(row["right_len_nt"]),
            str(row["candidate_id"]),
        )
        current = grouped.get(anchor_id)
        if current is None or rank_key > current["_rank_key"]:
            gap_nt = int(row["gap_end_1based"]) - int(row["gap_start_1based"]) + 1
            grouped[anchor_id] = {
                "_rank_key": rank_key,
                "tile_group_id": f"{anchor_id}__TILE",
                "target_id": target_id,
                "anchor_id": anchor_id,
                "candidate_id": str(row["candidate_id"]),
                "left_len_nt": int(row["left_len_nt"]),
                "right_len_nt": int(row["right_len_nt"]),
                "gap_nt": gap_nt,
                "tile_sequence": f"{row['right_seq']}{'N' * gap_nt}{row['left_seq']}",
            }

    rows: list[dict[str, object]] = []
    for group in grouped.values():
        tile_sequence = str(group["tile_sequence"])
        rows.append(
            {
                "tile_group_id": str(group["tile_group_id"]),
                "target_id": str(group["target_id"]),
                "anchor_id": str(group["anchor_id"]),
                "candidate_id": str(group["candidate_id"]),
                "left_len_nt": int(group["left_len_nt"]),
                "right_len_nt": int(group["right_len_nt"]),
                "gap_nt": int(group["gap_nt"]),
                "tile_len_nt": len(tile_sequence),
                "tile_sequence": tile_sequence,
                "tile_hit_count": -1,
                "tile_pass": 0,
                "screening_status": "pending",
            }
        )
    rows.sort(key=lambda row: (str(row["target_id"]), str(row["anchor_id"])))
    return rows


def _write_tile_bowtie_screen_tsv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "tile_group_id",
                "target_id",
                "anchor_id",
                "candidate_id",
                "left_len_nt",
                "right_len_nt",
                "gap_nt",
                "tile_len_nt",
                "tile_hit_count",
                "tile_pass",
                "screening_status",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["tile_group_id"],
                    row["target_id"],
                    row["anchor_id"],
                    row["candidate_id"],
                    row["left_len_nt"],
                    row["right_len_nt"],
                    row["gap_nt"],
                    row["tile_len_nt"],
                    row["tile_hit_count"],
                    row["tile_pass"],
                    row["screening_status"],
                ]
            )


def _insert_tile_bowtie_screen_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    for row in rows:
        _writer_text(row, 'tile_group_id', 'target_id', 'anchor_id', 'candidate_id')
        _writer_identity(conn, row, candidate=True, standalone=standalone)
        for key in ('left_len_nt', 'right_len_nt', 'tile_len_nt'):
            _writer_int(row, key, minimum=1)
        _writer_int(row, 'gap_nt')
        _writer_int(row, 'tile_pass', maximum=1)
        _writer_int(row, 'tile_hit_count', minimum=-1)
        if row['tile_len_nt'] != row['left_len_nt'] + row['right_len_nt'] + row['gap_nt']:
            raise ValueError('Inconsistent tile length')
        if row['screening_status'] == 'pending':
            valid = row['tile_hit_count'] == -1 and row['tile_pass'] == 0
        else:
            expected = int(row['tile_hit_count'] <= 1)
            valid = (row['tile_hit_count'] >= 0 and row['tile_pass'] == expected
                     and row['screening_status'] == ('accept_tile' if expected else 'reject_tile'))
        if not valid:
            raise ValueError('Inconsistent tile screening status/count/decision')
    _execute_score_batch(conn,
        """
        INSERT OR REPLACE INTO tile_bowtie_screen (
            tile_group_id,
            target_id,
            anchor_id,
            candidate_id,
            left_len_nt,
            right_len_nt,
            gap_nt,
            tile_len_nt,
            tile_hit_count,
            tile_pass,
            screening_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["tile_group_id"],
                row["target_id"],
                row["anchor_id"],
                row["candidate_id"],
                row["left_len_nt"],
                row["right_len_nt"],
                row["gap_nt"],
                row["tile_len_nt"],
                row["tile_hit_count"],
                row["tile_pass"],
                row["screening_status"],
            )
            for row in rows
        ],
    )
# [P0052] end


def _collect_half_screen_groups(child_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped: dict[str, dict[str, object]] = {}
    for row in child_rows:
        if int(row.get("pass_pair", 0) or 0) != 1:
            continue
        anchor_id = str(row["anchor_id"])
        target_id = str(row["target_id"])

        for query_side, len_key, seq_key in (
            ("L", "left_len_nt", "left_seq"),
            ("R", "right_len_nt", "right_seq"),
        ):
            half_group_id = f"{anchor_id}__{query_side}"
            length_nt = int(row[len_key])
            seq = str(row[seq_key])

            group = grouped.setdefault(
                half_group_id,
                {
                    "half_group_id": half_group_id,
                    "target_id": target_id,
                    "anchor_id": anchor_id,
                    "query_side": query_side,
                    "length_to_seq": {},
                },
            )
            existing = group["length_to_seq"].get(length_nt)
            if existing is None:
                group["length_to_seq"][length_nt] = seq
            elif existing != seq:
                raise ValueError(
                    f"Inconsistent half sequence for {half_group_id} length {length_nt}"
                )

    rows: list[dict[str, object]] = []
    for group in grouped.values():
        lengths = sorted(group["length_to_seq"].keys())
        rows.append(
            {
                "half_group_id": group["half_group_id"],
                "target_id": group["target_id"],
                "anchor_id": group["anchor_id"],
                "query_side": group["query_side"],
                "length_to_seq": dict(sorted(group["length_to_seq"].items())),
                "shortest_len_nt": lengths[0],
                "longest_len_nt": lengths[-1],
                "shortest_hit_count": -1,
                "shortest_pass": 0,
                "longest_hit_count": -1,
                "longest_pass": 0,
                "safe_max_len_nt": 0,
                "backoff_test_count": 0,
                "screening_stage": "pending",
                "screening_status": "pending",
            }
        )

    rows.sort(key=lambda row: (str(row["target_id"]), str(row["anchor_id"]), str(row["query_side"])))
    return rows


def _make_half_screen_query_id(half_group_id: str, length_nt: int) -> str:
    return f"{half_group_id}__LEN{int(length_nt)}"


def _parse_half_screen_query_id(query_id: str) -> tuple[str, int]:
    match = re.match(r"^(.*__(?:L|R))__LEN(\d+)$", str(query_id))
    if not match:
        raise ValueError(f"Invalid half screen query id: {query_id}")
    return match.group(1), int(match.group(2))


def _write_fasta_records(path: Path, records: list[tuple[str, str]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for record_id, seq in records:
            fh.write(f">{record_id}\n{seq}\n")


def _deduplicate_exact_blast_query_records(
    records: list[tuple[str, str]],
) -> tuple[list[tuple[str, str]], dict[str, str], dict[str, object]]:
    """Return exact-sequence representatives while preserving query identities.

    This is intentionally sequence-exact only. It does not collapse reverse
    complements, prefixes, or percentage-equivalent queries, because BLAST locus
    decisions are assessed per query under the configured returned-HSP policy.
    """
    unique_records: list[tuple[str, str]] = []
    representative_by_sequence: dict[str, str] = {}
    representative_by_query: dict[str, str] = {}
    duplicate_query_count = 0

    for query_id, sequence in records:
        query = str(query_id)
        seq = str(sequence)
        representative = representative_by_sequence.get(seq)
        if representative is None:
            representative_by_sequence[seq] = query
            representative = query
            unique_records.append((query, seq))
        else:
            duplicate_query_count += 1
        representative_by_query[query] = representative

    summary = {
        "policy": "EXACT_SEQUENCE_ONLY_V1",
        "input_query_count": len(records),
        "unique_query_count": len(unique_records),
        "duplicate_query_count": duplicate_query_count,
        "deduplicated": duplicate_query_count > 0,
        "sequence_by_query": {str(query): str(sequence) for query, sequence in records},
    }
    return unique_records, representative_by_query, summary


def _experimental_blast_dedup_enabled(
    run_context: dict[str, object] | None = None,
    *,
    isolated_development_baseline: bool = False,
) -> bool:
    flags = _development_baseline_optimization_flags() if isolated_development_baseline else _optimization_flags(run_context)
    return bool(flags["blast_query_dedup"])


def _expand_blast_hits_to_deduplicated_queries(
    hits: list[dict[str, object]],
    representative_by_query: dict[str, str],
) -> list[dict[str, object]]:
    aliases_by_representative: dict[str, list[str]] = {}
    for query, representative in representative_by_query.items():
        aliases_by_representative.setdefault(str(representative), []).append(str(query))

    expanded: list[dict[str, object]] = []
    for hit in hits:
        representative = str(hit["target_id"])
        aliases = aliases_by_representative.get(representative)
        if aliases is None:
            raise ValueError(f"Unexpected BLAST representative query: {representative}")
        for query in aliases:
            clone = dict(hit)
            clone["target_id"] = query
            expanded.append(clone)
    return expanded


def _write_blast_hits_raw_tsv(path: Path, hits: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t", lineterminator="\n")
        for row in hits:
            writer.writerow(
                [
                    row["target_id"],
                    row["reference_name"],
                    row["start_1based"],
                    row["end_1based"],
                    row["strand"],
                    row["alignment_length"],
                    row["percent_identity"],
                    row["mismatch_count"],
                    row["gapopen_count"],
                    row["query_start_1based"],
                    row["query_end_1based"],
                    row["evalue"],
                    row["bitscore"],
                ]
            )


# [P0051] begin
def _is_full_length_exact_half_screen_hit(row: dict[str, object]) -> bool:
    query_id = str(row.get("target_id", "") or "")
    try:
        _, query_len_nt = _parse_half_screen_query_id(query_id)
    except Exception:
        return False

    query_start = int(row.get("query_start_1based", 0) or 0)
    query_end = int(row.get("query_end_1based", 0) or 0)
    alignment_length = int(row.get("alignment_length", 0) or 0)
    mismatch_count = int(row.get("mismatch_count", 0) or 0)
    gapopen_count = int(row.get("gapopen_count", 0) or 0)

    return (
        query_start == 1
        and query_end == int(query_len_nt)
        and alignment_length == int(query_len_nt)
        and mismatch_count == 0
        and gapopen_count == 0
    )


def _blast_hit_count_by_query(hits: list[dict[str, object]]) -> dict[str, int]:
    """Legacy exact-HSP comparison helper; new screening uses assess_blast_loci."""
    counts: dict[str, int] = {}
    for row in hits:
        if not _is_full_length_exact_half_screen_hit(row):
            continue
        query_id = str(row.get("target_id", "") or "")
        counts[query_id] = counts.get(query_id, 0) + 1
    return counts
# [P0051] end


def _build_half_screen_blast_hit_rows(
    *,
    hits: list[dict[str, object]],
    screen_stage: str,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in hits:
        query_id = str(row["target_id"])
        half_group_id, query_len_nt = _parse_half_screen_query_id(query_id)
        rows.append(
            {
                "query_id": query_id,
                "screen_stage": screen_stage,
                "half_group_id": half_group_id,
                "query_side": half_group_id.rsplit("__", 1)[-1],
                "query_len_nt": query_len_nt,
                "reference_name": str(row["reference_name"]),
                "start_1based": int(row["start_1based"]),
                "end_1based": int(row["end_1based"]),
                "strand": str(row["strand"]),
                "alignment_length": int(row["alignment_length"]),
                "percent_identity": float(row["percent_identity"]),
                "mismatch_count": int(row["mismatch_count"]),
                "gapopen_count": int(row["gapopen_count"]),
                "evalue": row["evalue"],
                "bitscore": float(row["bitscore"]),
            }
        )
    return rows


def _write_half_screen_blast_hits_tsv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "query_id",
                "screen_stage",
                "half_group_id",
                "query_side",
                "query_len_nt",
                "reference_name",
                "start_1based",
                "end_1based",
                "strand",
                "alignment_length",
                "percent_identity",
                "mismatch_count",
                "gapopen_count",
                "evalue",
                "bitscore",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["query_id"],
                    row["screen_stage"],
                    row["half_group_id"],
                    row["query_side"],
                    row["query_len_nt"],
                    row["reference_name"],
                    row["start_1based"],
                    row["end_1based"],
                    row["strand"],
                    row["alignment_length"],
                    row["percent_identity"],
                    row["mismatch_count"],
                    row["gapopen_count"],
                    row["evalue"],
                    row["bitscore"],
                ]
            )


def _write_half_blast_screen_tsv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "half_group_id",
                "target_id",
                "anchor_id",
                "query_side",
                "shortest_len_nt",
                "longest_len_nt",
                "shortest_hit_count",
                "shortest_pass",
                "longest_hit_count",
                "longest_pass",
                "safe_max_len_nt",
                "backoff_test_count",
                "screening_stage",
                "screening_status",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["half_group_id"],
                    row["target_id"],
                    row["anchor_id"],
                    row["query_side"],
                    row["shortest_len_nt"],
                    row["longest_len_nt"],
                    row["shortest_hit_count"],
                    row["shortest_pass"],
                    row["longest_hit_count"],
                    row["longest_pass"],
                    row["safe_max_len_nt"],
                    row["backoff_test_count"],
                    row["screening_stage"],
                    row["screening_status"],
                ]
            )


def _insert_half_blast_screen_rows(
    conn: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    standalone: bool = False,
) -> None:
    for row in rows:
        _writer_text(row, 'half_group_id', 'target_id', 'anchor_id')
        _writer_identity(conn, row, standalone=standalone)
        if row['query_side'] not in ('L', 'R'):
            raise ValueError('Invalid half query side')
        for key in ('shortest_len_nt', 'longest_len_nt'):
            _writer_int(row, key, minimum=1)
        for key in ('shortest_pass', 'longest_pass'):
            _writer_int(row, key, maximum=1)
        for key in ('shortest_hit_count', 'longest_hit_count'):
            _writer_int(row, key, minimum=-1)
        for key in ('safe_max_len_nt', 'backoff_test_count'):
            _writer_int(row, key)
        shortest, longest, safe = (row[key] for key in ('shortest_len_nt', 'longest_len_nt', 'safe_max_len_nt'))
        if shortest > longest or (safe != 0 and not shortest <= safe <= longest):
            raise ValueError('Inconsistent half lengths')
        state = (row['screening_stage'], row['screening_status'])
        if state == ('pending', 'pending'):
            valid = (row['shortest_hit_count'] == row['longest_hit_count'] == -1
                     and row['shortest_pass'] == row['longest_pass'] == safe == 0)
        elif state == ('direct_all_lengths', 'direct_assessed'):
            valid = row['shortest_hit_count'] >= 0 and row['longest_hit_count'] >= 0
        else:
            valid = False
        if not valid:
            raise ValueError('Invalid half screening status/count')
        # A persisted summary lacks the configured locus limit and per-length
        # ledger: never infer PASS from hit_count <= 1 or safe_max here.
    _execute_score_batch(conn,
        """
        INSERT OR REPLACE INTO half_blast_screen (
            half_group_id,
            target_id,
            anchor_id,
            query_side,
            shortest_len_nt,
            longest_len_nt,
            shortest_hit_count,
            shortest_pass,
            longest_hit_count,
            longest_pass,
            safe_max_len_nt,
            backoff_test_count,
            screening_stage,
            screening_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["half_group_id"],
                row["target_id"],
                row["anchor_id"],
                row["query_side"],
                row["shortest_len_nt"],
                row["longest_len_nt"],
                row["shortest_hit_count"],
                row["shortest_pass"],
                row["longest_hit_count"],
                row["longest_pass"],
                row["safe_max_len_nt"],
                row["backoff_test_count"],
                row["screening_stage"],
                row["screening_status"],
            )
            for row in rows
        ],
    )


def _representative_blast_screen(
    *,
    blastn_executable: str,
    blast_db_prefix: str,
    blast_defaults: dict[str, object],
    output_dir: Path,
    half_screen_rows: list[dict[str, object]],
    run_context: dict[str, object] | None = None,
    isolated_development_baseline: bool = False,
) -> tuple[list[dict[str, object]], list[dict[str, object]], dict[str, object]]:
    # Every nested arm length is assessed directly; percentage gates are not monotone.
    records = [
        (_make_half_screen_query_id(str(row["half_group_id"]), int(length)), str(sequence))
        for row in half_screen_rows
        for length, sequence in sorted(row["length_to_seq"].items())
    ]
    unique_records, representative_by_query, dedup_summary = _deduplicate_exact_blast_query_records(records)
    if not _experimental_blast_dedup_enabled(
        run_context,
        isolated_development_baseline=isolated_development_baseline,
    ):
        unique_records = list(records)
        representative_by_query = {query: query for query, _sequence in records}
        dedup_summary = {
            "policy": "DISABLED_EXPERIMENTAL_BASELINE",
            "input_query_count": len(records),
            "unique_query_count": len(records),
            "duplicate_query_count": 0,
            "deduplicated": False,
            "sequence_by_query": {str(query): str(sequence) for query, sequence in records},
        }
    query_path = output_dir / "blast_short_shortest_screen.fasta"
    raw_path = output_dir / "blast_short_shortest_raw.tsv"
    expanded_path = output_dir / "blast_short_shortest_expanded.tsv"
    stderr_path = output_dir / "blast_short_shortest_stderr.log"
    _write_fasta_records(query_path, unique_records)
    command = []
    derived_expanded_artifact = ""
    representative_parse_summary: dict[str, object] | None = None
    if unique_records:
        completed = _run_blast_short(
            blastn_executable=blastn_executable, blast_db_prefix=blast_db_prefix,
            targets_fasta=query_path, out_path=raw_path, stderr_path=stderr_path,
            search_defaults=blast_defaults,
        )
        command = list(getattr(completed, "spd_command", []))
        if completed.returncode != 0:
            raise RuntimeError(f"BLAST half screening failed with returncode={completed.returncode}")
        hits, parse_summary = _parse_blast_hits_tsv(raw_path)
    else:
        _write_text(raw_path, "")
        _write_text(expanded_path, "")
        _write_text(stderr_path, "")
        hits, parse_summary = [], {"total_hits": 0}
    expanded_hits = _expand_blast_hits_to_deduplicated_queries(hits, representative_by_query)
    if dedup_summary["deduplicated"]:
        representative_parse_summary = parse_summary
        derived_expanded_artifact = expanded_path.name
        _write_blast_hits_raw_tsv(expanded_path, expanded_hits)
        parse_summary = {
            **parse_summary,
            "total_hits": len(expanded_hits),
            "representative_total_hits": len(hits),
            "parser_policy": parse_summary.get("parser_policy", "strict_13_field_outfmt6_v1"),
        }
    elif not expanded_path.exists():
        _write_blast_hits_raw_tsv(expanded_path, expanded_hits)
    decisions = assess_blast_loci(expanded_hits, {query: len(seq) for query, seq in records}, blast_defaults)
    evidence = {
        "policy_version": BLAST_LOCUS_POLICY_VERSION,
        "effective_settings": blast_locus_settings(blast_defaults),
        "command": command,
        "tool_identity": _tool_version_capture(blastn_executable, ["-version"]),
        "raw_artifact": raw_path.name, "raw_sha256": _file_sha256(raw_path),
        "raw_retention_status": "PERSISTED", "queries": decisions,
        "query_deduplication": {
            **dedup_summary,
            "representative_by_query": representative_by_query,
        },
        "derived_expanded_artifact": derived_expanded_artifact,
        "derived_expanded_sha256": _file_sha256(expanded_path) if derived_expanded_artifact else "",
        "legacy_max_hsps_ignored": blast_defaults.get("max_hsps", 1),
        "subject_report_limit": BLAST_SUBJECT_REPORT_LIMIT,
        "on_target_assigned": False,
    }
    _write_json(output_dir / "blast_locus_decisions.json", evidence)
    if any(item["decision"] == "INDETERMINATE" for item in decisions.values()):
        raise ValueError("BLAST locus decision INDETERMINATE; see blast_locus_decisions.json")
    for row in half_screen_rows:
        per_length = {
            int(length): decisions[_make_half_screen_query_id(str(row["half_group_id"]), int(length))]
            for length in row["length_to_seq"]
        }
        row["length_decisions"] = per_length
        for label in ("shortest", "longest"):
            item = per_length[int(row[f"{label}_len_nt"])]
            row[f"{label}_hit_count"] = item["qualifying_genomic_locus_count"]
            row[f"{label}_pass"] = int(item["decision"] == "PASS")
        accepted = [length for length, item in per_length.items() if item["decision"] == "PASS"]
        row["safe_max_len_nt"] = max(accepted, default=0)  # Compatibility summary only.
        row["backoff_test_count"] = 0
        row["screening_stage"] = "direct_all_lengths"
        row["screening_status"] = "direct_assessed"
    combined = _build_half_screen_blast_hit_rows(hits=expanded_hits, screen_stage="direct_all_lengths")
    _write_half_screen_blast_hits_tsv(output_dir / "blast_short_hits.tsv", combined)
    _write_half_blast_screen_tsv(output_dir / "half_blast_screen.tsv", half_screen_rows)
    summary = {
        "half_group_count": len(half_screen_rows), "query_count": len(decisions),
        "unique_blast_query_count": len(unique_records),
        "duplicate_blast_query_count": int(dedup_summary["duplicate_query_count"]),
        "combined_hit_row_count": len(combined), "f5_policy_version": BLAST_LOCUS_POLICY_VERSION,
        "effective_settings": blast_locus_settings(blast_defaults),
        "on_target_attribution": "NOT_REQUIRED_NOT_ASSIGNED",
        "query_deduplication": dedup_summary,
        "decision_evidence": "blast_locus_decisions.json",
        "stage_evidence": [{"stage": "direct_all_lengths", "command": command,
                            "raw_artifact": raw_path.name, "parsed_row_count": len(hits),
                            "parsed_replay_row_count": len(expanded_hits),
                            "derived_expanded_artifact": derived_expanded_artifact,
                            "derived_expanded_sha256": _file_sha256(expanded_path) if derived_expanded_artifact else "",
                            "representative_parse_summary": representative_parse_summary,
                            "parse_summary": parse_summary}],
        "artifacts": [query_path.name, raw_path.name, stderr_path.name, expanded_path.name, "blast_short_hits.tsv",
                      "half_blast_screen.tsv", "blast_locus_decisions.json"],
    }
    return half_screen_rows, combined, summary


def _read_fasta_records(path: Path) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current_id = ""
    current_desc = ""
    seq_lines: list[str] = []

    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(">"):
                if current_id:
                    records.append(
                        {
                            "record_id": current_id,
                            "description": current_desc,
                            "sequence": "".join(seq_lines).upper(),
                        }
                    )
                header = line[1:].strip()
                if not header:
                    raise ValueError(f"Empty FASTA header in {path}")
                parts = header.split(maxsplit=1)
                current_id = parts[0]
                current_desc = parts[1] if len(parts) > 1 else ""
                seq_lines = []
            else:
                seq_lines.append(line)

    if current_id:
        records.append(
            {
                "record_id": current_id,
                "description": current_desc,
                "sequence": "".join(seq_lines).upper(),
            }
        )

    if not records:
        raise ValueError(f"No FASTA records found in {path}")
    return records


def _gc_fraction(sequence: str) -> float:
    if not sequence:
        return 0.0
    gc_count = sum(1 for base in sequence if base in {"G", "C"})
    return gc_count / len(sequence)


def _max_homopolymer_run(sequence: str) -> int:
    if not sequence:
        return 0
    best = 1
    current = 1
    for prev, curr in zip(sequence, sequence[1:]):
        if curr == prev:
            current += 1
            if current > best:
                best = current
        else:
            current = 1
    return best


def _is_canonical_dna(sequence: str) -> bool:
    return all(base in {"A", "C", "G", "T"} for base in sequence)


# [P0053] begin
_RC_TABLE = str.maketrans("ACGTacgt", "TGCAtgca")


def _reverse_complement(sequence: str) -> str:
    return str(sequence or "").translate(_RC_TABLE)[::-1].upper()
# [P0053] end


# [P0053b] begin
def _extract_lowercase_spacer(sequence: str) -> str:
    sequence = str(sequence or "")
    matches = re.findall(r"[acgt]+", sequence)
    if not matches:
        raise ValueError("Adaptor sequence is missing lowercase spacer notation.")
    if len(matches) != 1:
        raise ValueError("Adaptor sequence must contain exactly one lowercase spacer block.")
    spacer = matches[0]
    if len(spacer) != 2:
        raise ValueError(f"Adaptor spacer must be exactly 2 nt, got {len(spacer)} nt.")
    return spacer.upper()


def _infer_adaptor_side(record: dict[str, object]) -> str:
    explicit = str(
        record.get("probe_side")
        or record.get("side")
        or record.get("role")
        or record.get("adaptor_side")
        or ""
    ).strip().lower()
    if explicit in {"5p", "left", "five", "five_prime", "5prime"}:
        return "5p"
    if explicit in {"3p", "right", "three", "three_prime", "3prime"}:
        return "3p"

    record_id = str(record.get("record_id") or record.get("id") or record.get("name") or "").strip().lower()
    if any(token in record_id for token in ["5p", "5-prime", "5prime", "left"]):
        return "5p"
    if any(token in record_id for token in ["3p", "3-prime", "3prime", "right"]):
        return "3p"
    return ""


def _optional_gap_spacer_filter_context(run_context: dict) -> dict[str, object]:
    five_seq = str(run_context.get("adaptor_5p_sequence") or run_context.get("adapter_5p_sequence") or "").strip()
    three_seq = str(run_context.get("adaptor_3p_sequence") or run_context.get("adapter_3p_sequence") or "").strip()

    if five_seq or three_seq:
        return {
            "applied": True,
            "spacer_5p": _extract_lowercase_spacer(five_seq) if five_seq else "",
            "spacer_3p": _extract_lowercase_spacer(three_seq) if three_seq else "",
        }

    records = list(
        run_context.get("adaptor_records")
        or run_context.get("adapter_records")
        or run_context.get("adaptor_fasta_records")
        or run_context.get("adapter_fasta_records")
        or []
    )
    if not records:
        return {
            "applied": False,
            "spacer_5p": "",
            "spacer_3p": "",
        }

    spacers: dict[str, str] = {"5p": "", "3p": ""}
    for record in records:
        side = _infer_adaptor_side(record)
        if not side:
            raise ValueError(f"Could not infer adaptor side from record: {record!r}")
        raw_sequence = str(record.get("sequence") or record.get("seq") or "")
        spacers[side] = _extract_lowercase_spacer(raw_sequence)

    if not spacers["5p"] and not spacers["3p"]:
        return {
            "applied": False,
            "spacer_5p": "",
            "spacer_3p": "",
        }

    return {
        "applied": True,
        "spacer_5p": spacers["5p"],
        "spacer_3p": spacers["3p"],
    }


def _gap_spacer_filter_result(gap_seq: str, filter_ctx: dict[str, object]) -> dict[str, object]:
    applied = bool(filter_ctx.get("applied", False))
    spacer_5p = str(filter_ctx.get("spacer_5p") or "").upper()
    spacer_3p = str(filter_ctx.get("spacer_3p") or "").upper()

    if not applied:
        return {
            "applied": 0,
            "pass": 1,
            "reason": "skipped_no_adaptor",
            "spacer_5p": "",
            "spacer_3p": "",
        }

    conflict_sides: list[str] = []
    gap_rc = _reverse_complement(gap_seq)
    if spacer_5p and gap_rc == spacer_5p:
        conflict_sides.append("5p")
    if spacer_3p and gap_rc == spacer_3p:
        conflict_sides.append("3p")

    if conflict_sides:
        return {
            "applied": 1,
            "pass": 0,
            "reason": f"reject_gap_spacer_exact_complement:{','.join(conflict_sides)}",
            "spacer_5p": spacer_5p,
            "spacer_3p": spacer_3p,
        }

    return {
        "applied": 1,
        "pass": 1,
        "reason": "pass_gap_spacer_filter",
        "spacer_5p": spacer_5p,
        "spacer_3p": spacer_3p,
    }
# [P0053b] end


# [P0050] begin
def _dinucleotide_entropy(sequence: str) -> float:
    sequence = str(sequence or "").upper()
    if len(sequence) < 2:
        return 0.0

    counts: dict[str, int] = {}
    total = 0
    for idx in range(len(sequence) - 1):
        dinuc = sequence[idx:idx + 2]
        counts[dinuc] = counts.get(dinuc, 0) + 1
        total += 1

    if total <= 0:
        return 0.0

    entropy = 0.0
    for count in counts.values():
        p = count / total
        entropy -= p * math.log2(p)
    return entropy


def _detect_repeat_motif(
    sequence: str,
    *,
    motif_lengths: tuple[int, ...] = (2, 3, 4),
    min_repeats_by_len: dict[int, int] | None = None,
) -> tuple[str, int]:
    sequence = str(sequence or "").upper()
    if min_repeats_by_len is None:
        min_repeats_by_len = {2: 4, 3: 3, 4: 3}

    best_motif = ""
    best_copy_count = 0

    for motif_len in motif_lengths:
        min_copy_count = int(min_repeats_by_len.get(motif_len, 10**9))
        if motif_len <= 0 or len(sequence) < motif_len * min_copy_count:
            continue

        for start in range(0, len(sequence) - motif_len + 1):
            motif = sequence[start:start + motif_len]
            copy_count = 1
            pos = start + motif_len
            while pos + motif_len <= len(sequence) and sequence[pos:pos + motif_len] == motif:
                copy_count += 1
                pos += motif_len

            if copy_count >= min_copy_count:
                if copy_count > best_copy_count or (copy_count == best_copy_count and (not best_motif or motif_len < len(best_motif))):
                    best_motif = motif
                    best_copy_count = copy_count

    return best_motif, best_copy_count
# [P0050] end



def _candidate_generation_config(run_context: dict) -> dict[str, object]:
    raw = dict((run_context.get("design_defaults_snapshot") or {}).get("candidate_generation") or run_context.get("candidate_generation") or {})
    return {
        "gap_nt": _int_config_value(raw, "gap_nt", 2, min_value=1),
        "anchor_step_nt": _int_config_value(raw, "anchor_step_nt", 1, min_value=1),
        "half_len_min_nt": _int_config_value(raw, "half_len_min_nt", 23, min_value=1),
        "half_len_max_nt": _int_config_value(raw, "half_len_max_nt", 27, min_value=1),
        "gc_min_fraction": _float_config_value(raw, "gc_min_fraction", 0.40, min_value=0.0),
        "gc_max_fraction": _float_config_value(raw, "gc_max_fraction", 0.65, min_value=0.0),
        "max_homopolymer_nt": _int_config_value(raw, "max_homopolymer_nt", 4, min_value=1),
        "low_complexity_entropy_min": _float_config_value(raw, "low_complexity_entropy_min", 1.50, min_value=0.0),
        "repeat_motif_min_repeats_2mer": _int_config_value(raw, "repeat_motif_min_repeats_2mer", 4, min_value=1),
        "repeat_motif_min_repeats_3mer": _int_config_value(raw, "repeat_motif_min_repeats_3mer", 3, min_value=1),
        "repeat_motif_min_repeats_4mer": _int_config_value(raw, "repeat_motif_min_repeats_4mer", 3, min_value=1),
    }


def _validate_run_context_preflight(
    run_context: dict,
    *,
    target_lengths: dict[str, int] | None = None,
) -> None:
    if not isinstance(run_context, dict):
        raise ValueError("run_context.json must contain a JSON object.")

    validate_snapshot(
        run_context,
        max_arm_length=PRIMER3_MAX_ARM_LENGTH_NT,
        target_lengths=target_lengths,
    )

# [P313] begin
SCORE_CONTRACT_VERSION = "weighted_score_v1"


def _score_contract_config(run_context: dict) -> dict[str, object]:
    scoring = dict((run_context.get("design_defaults_snapshot") or {}).get("scoring") or {})

    # [P314] begin: fixed_reference normalization for primer3_penalty,
    # empirically grounded in a read-only audit of 132 real run_db.sqlite3
    # files (see docs/phase1_audit_P314A_P314D.md): clean (sentinel-excluded)
    # per-run p95 ranged 127.32-157.31 across the 20 largest runs, average
    # 147.92. 150.0 is fixed as the multi-run empirical p95 reference --
    # run-relative min-max normalization was evaluated and rejected (a
    # single sentinel-valued candidate, present in 13% of audited runs,
    # would compress the rest of that run's population to ~1.0 under
    # min-max scaling). This is not user-adjustable via a "reference_max"
    # framing anymore; the provenance fields below make the fixed choice
    # and its basis explicit and reproducible.
    primer3_reference_max = float(
        scoring.get("primer3_penalty_reference_max", 150.0) or 150.0
    )
    primer3_normalization_method = str(
        scoring.get("primer3_normalization_method", "fixed_reference") or "fixed_reference"
    )
    primer3_reference_basis = str(
        scoring.get("primer3_reference_basis", "empirical_multi_run_p95_v1")
        or "empirical_multi_run_p95_v1"
    )

    # structure_score_reference remains the legacy post-selection quality
    # ceiling, and is also the R5 structure-aware selection reject boundary.
    # The legacy key is still honored so old snapshots retain their value.
    structure_score_reference = scoring.get("structure_score_reference")
    if structure_score_reference is None:
        structure_score_reference = scoring.get("structure_reject_threshold", 8.0)
    # [P314] end

    return {
        "tm_quality_weight": float(_value_or_default(scoring, "tm_quality_weight", 1.0)),
        "primer3_quality_weight": float(_value_or_default(scoring, "primer3_quality_weight", 1.0)),
        "repeat_quality_weight": float(_value_or_default(scoring, "repeat_quality_weight", 1.0)),
        "structure_quality_weight": float(_value_or_default(scoring, "structure_quality_weight", 1.0)),
        "primer3_penalty_reference_max": primer3_reference_max,
        "primer3_normalization_method": primer3_normalization_method,
        "primer3_reference_basis": primer3_reference_basis,
        # These match the values that were previously hardcoded inside
        # viennarna_adapter.py / rnastructure_adapter.py (_single_alert_level)
        # and never actually reachable from run_context. Now sourced from here
        # and passed through to the adapter config (see call site in main()).
        "structure_alert_threshold": float(_value_or_default(scoring, "structure_alert_threshold", 3.0)),
        "structure_score_reference": float(8.0 if structure_score_reference is None or structure_score_reference == "" else structure_score_reference),
    }


class ScientificScoreError(ValueError):
    """A calculated score is invalid; do not downgrade this to an engine warning."""


def _validate_unique_score_rows(rows, *, require_rank=False):
    identities = set()
    ranks = set()
    for row in rows:
        for key in ("candidate_id", "target_id"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ScientificScoreError(f"Missing score row identity: {key}")
        if row["candidate_id"] in identities:
            raise ScientificScoreError("Duplicate candidate_id in score batch")
        identities.add(row["candidate_id"])
        if require_rank:
            rank = row.get("rank_index")
            if type(rank) is not int or rank < 1 or rank in ranks:
                raise ScientificScoreError("Invalid or duplicate selected rank_index")
            ranks.add(rank)


def _validate_candidate_score(row):
    eligible = row.get("eligible_for_ranking")
    if type(eligible) is not int or eligible not in (0, 1):
        raise ScientificScoreError("Score row requires eligible_for_ranking=0 or 1")
    if eligible:
        _require_selected_number(row, "selection_score", minimum=0, maximum=100)
    elif row.get("selection_score") is not None:
        raise ScientificScoreError("Ineligible candidate must have NULL selection_score")
    for key in ("tm_component_score", "primer3_component_score", "repeat_component_score"):
        if eligible or row.get(key) is not None:
            _require_selected_number(row, key, minimum=0, maximum=1)
    status = row.get("structure_status", "not_requested")
    if status not in ("not_requested", "completed", "engine_failed", "skipped"):
        raise ScientificScoreError("Invalid structure_status")
    for key, maximum in (("structure_component_score", 1), ("structure_adjusted_score", 100)):
        if row.get(key) is not None:
            _require_selected_number(row, key, minimum=0, maximum=maximum)
            if not eligible or status != "completed":
                raise ScientificScoreError("Structure scores require completed eligible QC")
        elif status == "completed":
            raise ScientificScoreError("Completed structure QC requires both structure scores")
    for key, default in (("score_contract_version", SCORE_CONTRACT_VERSION), ("stage", "pre_structure")):
        value = row.get(key, default)
        if not isinstance(value, str) or not value.strip():
            raise ScientificScoreError(f"Invalid score metadata: {key}")
    for key in ("component_weights_json", "normalization_params_json"):
        value = row.get(key, "{}")
        def reject_constant(constant):
            raise ValueError(f"Non-finite JSON constant {constant}")
        try:
            parsed = json.loads(value, parse_constant=reject_constant) if isinstance(value, str) else None
        except (ValueError, TypeError) as exc:
            raise ScientificScoreError(f"Invalid score metadata: {key}") from exc
        if not isinstance(parsed, dict):
            raise ScientificScoreError(f"Invalid score metadata: {key}")


def _execute_score_batch(conn, sql, parameters):
    if not parameters:
        return
    # An outer transaction prevents RELEASE from committing a direct helper call.
    if not conn.in_transaction:
        conn.execute("BEGIN")
    conn.execute("SAVEPOINT score_batch")
    try:
        conn.executemany(sql, parameters)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK TO score_batch")
            conn.execute("RELEASE score_batch")
        raise
    conn.execute("RELEASE score_batch")


def _require_selected_number(row, key, *, minimum=None, maximum=None):
    value = row.get(key)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or (minimum is not None and value < minimum)
            or (maximum is not None and value > maximum)):
        raise ScientificScoreError(f"Invalid selected candidate {key}={value!r}")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ScientificScoreError(f"Non-finite selected candidate {key}={value!r}")
    return value


def _validate_selected_candidate(row, *, require_rank):
    for key in ("candidate_id", "target_id"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ScientificScoreError(f"Missing selected candidate identity: {key}")
    if type(row.get("eligible_for_ranking")) is not int or row["eligible_for_ranking"] != 1:
        raise ScientificScoreError("Selected candidate must be eligible_for_ranking=1")
    _require_selected_number(row, "selection_score", minimum=0, maximum=100)
    # Primer3 penalty is a sum of validated TH metrics, not a percentage.
    _require_selected_number(row, "primer3_penalty")
    for key in ("tile_start_1based", "tile_end_1based"):
        if type(row.get(key)) is not int or row[key] < 1:
            raise ScientificScoreError(f"Invalid selected candidate coordinate: {key}")
    if row["tile_end_1based"] < row["tile_start_1based"]:
        raise ScientificScoreError("Selected candidate interval is reversed")
    # The selector assigns ranks after scheduling; a supplied rank must still be valid.
    if require_rank or "rank_index" in row:
        if type(row.get("rank_index")) is not int or row["rank_index"] < 1:
            raise ScientificScoreError("Invalid selected candidate rank_index")


def _require_finite_scores(**values: float | None) -> None:
    for name, value in values.items():
        if value is not None and not math.isfinite(value):
            raise ScientificScoreError(f'Non-finite scientific score: {name}={value!r}')


def _clamp01(value: float) -> float:
    _require_finite_scores(normalized_component=value)
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _tm_arm_quality(
    tm: float | None,
    *,
    tm_min: float | None,
    tm_pref: float | None,
    tm_max: float | None,
) -> float | None:
    """1.0 at tm_pref, degrading linearly to 0.0 at tm_min/tm_max (the same
    boundaries already enforced as a hard filter by
    _apply_tm_filters_and_preference). Grounded entirely in the existing
    tm_min/tm_pref/tm_max parameters -- no invented range.
    """
    _require_finite_scores(tm=tm, tm_min=tm_min, tm_pref=tm_pref, tm_max=tm_max)
    if tm is None or tm_min is None or tm_pref is None or tm_max is None:
        return None
    if tm <= tm_pref:
        span = tm_pref - tm_min
        quality = 1.0 if span <= 0 else 1.0 - (tm_pref - tm) / span
    else:
        span = tm_max - tm_pref
        quality = 1.0 if span <= 0 else 1.0 - (tm - tm_pref) / span
    return _clamp01(quality)


def _tm_component_quality(
    left_tm: float | None,
    right_tm: float | None,
    *,
    tm_min: float | None,
    tm_pref: float | None,
    tm_max: float | None,
) -> float | None:
    left_quality = _tm_arm_quality(left_tm, tm_min=tm_min, tm_pref=tm_pref, tm_max=tm_max)
    right_quality = _tm_arm_quality(right_tm, tm_min=tm_min, tm_pref=tm_pref, tm_max=tm_max)
    if left_quality is None or right_quality is None:
        return None
    return round((left_quality + right_quality) / 2.0, 6)


def _primer3_component_quality(primer3_penalty: float | None, *, reference_max: float) -> float | None:
    _require_finite_scores(primer3_penalty=primer3_penalty, reference_max=reference_max)
    if primer3_penalty is None or reference_max <= 0:
        return None
    return round(_clamp01(1.0 - float(primer3_penalty) / reference_max), 6)


# log2(16): the Shannon-entropy maximum for a uniform distribution over the 16
# possible dinucleotides, matching the base-2 log used by _dinucleotide_entropy.
# This is a mathematical fact, not a tuned/invented constant.
_DINUCLEOTIDE_ENTROPY_MAX_BITS = 4.0


def _repeat_arm_quality(entropy: float | None, *, entropy_min: float | None) -> float | None:
    _require_finite_scores(entropy=entropy, entropy_min=entropy_min)
    if entropy is None or entropy_min is None:
        return None
    span = _DINUCLEOTIDE_ENTROPY_MAX_BITS - entropy_min
    if span <= 0:
        return None
    return _clamp01((entropy - entropy_min) / span)


def _repeat_component_quality(
    left_entropy: float | None,
    right_entropy: float | None,
    *,
    entropy_min: float | None,
) -> float | None:
    left_quality = _repeat_arm_quality(left_entropy, entropy_min=entropy_min)
    right_quality = _repeat_arm_quality(right_entropy, entropy_min=entropy_min)
    if left_quality is None or right_quality is None:
        return None
    return round((left_quality + right_quality) / 2.0, 6)


def _structure_component_quality(score_raw: float | None, *, reject_threshold: float) -> float | None:
    _require_finite_scores(structure_raw=score_raw, structure_reference=reject_threshold)
    if score_raw is None or reject_threshold <= 0:
        return None
    return round(_clamp01(1.0 - float(score_raw) / reject_threshold), 6)


def _weighted_final_score(
    component_qualities: dict[str, float | None],
    component_weights: dict[str, float],
    *,
    mandatory_components: tuple[str, ...],
) -> tuple[bool, float | None, dict[str, float]]:
    """Combine normalized [0,1] component qualities into a 0-100 final_score.

    A missing mandatory component makes the candidate ineligible for ranking
    entirely (it must not be silently scored as 0). A missing optional
    component is simply excluded from the weighted average's denominator --
    it does not drag the score down. Returns
    (eligible_for_ranking, final_score_or_None, active_weights_used).
    """
    _require_finite_scores(**component_qualities)
    _require_finite_scores(**component_weights)
    for name in mandatory_components:
        if component_qualities.get(name) is None:
            return False, None, {}

    active_components: list[tuple[str, float, float]] = []
    for name, quality in component_qualities.items():
        if quality is None:
            continue
        weight = float(component_weights.get(name, 0.0) or 0.0)
        if weight <= 0.0:
            continue
        active_components.append((name, float(quality), weight))

    if not active_components:
        return False, None, {}

    # Dividing by the largest active weight preserves weighted-mean semantics
    # while keeping finite subnormal or very large common scales numerically
    # representable. The configured values remain in active_weights for the
    # persisted scoring contract.
    max_weight = max(weight for _name, _quality, weight in active_components)
    weighted_sum = 0.0
    weight_total = 0.0
    active_weights: dict[str, float] = {}
    for name, quality, weight in active_components:
        normalized_weight = weight / max_weight
        weighted_sum += normalized_weight * quality
        weight_total += normalized_weight
        _require_finite_scores(weighted_sum=weighted_sum, weight_total=weight_total)
        active_weights[name] = weight

    final_score = round(100.0 * (weighted_sum / weight_total), 4)
    _require_finite_scores(final_score=final_score)
    return True, final_score, active_weights
# [P313] end


# [P312] begin
def _exclude_design_intervals_by_target(run_context: dict) -> dict[str, list[tuple[int, int]]]:
    """Build {target_id: [(start_1based, end_1based), ...]} from the
    run_context.json annotation snapshot, restricted to annotations flagged
    exclude_design=true. The snapshot is frozen at run-creation time
    (run_setup_tab.py:_write_design_run_files) so this reflects exactly what
    the user had marked when the run was launched, independent of later
    edits in the annotation editor.
    """
    intervals_by_target: dict[str, list[tuple[int, int]]] = {}
    for row in run_context.get("target_annotations") or []:
        if not bool(row.get("exclude_design")):
            continue
        target_id = str(row.get("target_id") or "").strip()
        if not target_id:
            continue
        try:
            start_1based = int(row.get("start_1based") or 0)
            end_1based = int(row.get("end_1based") or 0)
        except (TypeError, ValueError):
            continue
        if start_1based < 1 or end_1based < start_1based:
            continue
        intervals_by_target.setdefault(target_id, []).append((start_1based, end_1based))
    return intervals_by_target


def _overlaps_any_interval(
    intervals: list[tuple[int, int]] | tuple[tuple[int, int], ...],
    start_1based: int,
    end_1based: int,
) -> bool:
    """1-based, inclusive-inclusive closed-interval overlap check."""
    for interval_start, interval_end in intervals:
        if start_1based <= interval_end and end_1based >= interval_start:
            return True
    return False
# [P312] end


def _generate_split_probe_candidates(
    *,
    targets_fasta: Path,
    run_context: dict,
    anchor_groups_path: Path,
    child_candidates_path: Path,
    candidates_fasta_path: Path,
    candidate_summary_path: Path,
) -> dict[str, object]:
    config = _candidate_generation_config(run_context)
    targets = _read_fasta_records(targets_fasta)

    gap_nt = int(config["gap_nt"])
    anchor_step_nt = int(config["anchor_step_nt"])
    half_len_min_nt = int(config["half_len_min_nt"])
    half_len_max_nt = int(config["half_len_max_nt"])
    gc_min_fraction = float(config["gc_min_fraction"])
    gc_max_fraction = float(config["gc_max_fraction"])
    max_homopolymer_nt = int(config["max_homopolymer_nt"])
    low_complexity_entropy_min = float(config["low_complexity_entropy_min"])
    repeat_min_repeats_by_len = {
        2: int(config["repeat_motif_min_repeats_2mer"]),
        3: int(config["repeat_motif_min_repeats_3mer"]),
        4: int(config["repeat_motif_min_repeats_4mer"]),
    }
    gap_spacer_filter_ctx = _optional_gap_spacer_filter_context(run_context)
    exclude_intervals_by_target = _exclude_design_intervals_by_target(run_context)  # [P312]

    anchor_rows: list[dict[str, object]] = []
    child_rows: list[dict[str, object]] = []
    fasta_records: list[tuple[str, str]] = []

    total_anchor_count = 0
    total_child_generated = 0
    total_child_pass_cheap = 0
    total_child_pass_pair = 0
    total_anchor_gap_spacer_reject = 0
    total_child_excluded_annotation = 0  # [P312]

    for target in targets:
        target_id = str(target["record_id"])
        sequence = str(target["sequence"]).upper()
        seq_len = len(sequence)

        if seq_len < (half_len_min_nt * 2 + gap_nt):
            continue

        anchor_index = 0
        for gap_start_0based in range(half_len_min_nt, seq_len - gap_nt - half_len_min_nt + 1, anchor_step_nt):
            gap_end_0based = gap_start_0based + gap_nt - 1
            anchor_index += 1
            total_anchor_count += 1
            anchor_id = f"{target_id}__A{anchor_index:06d}"
            gap_seq = sequence[gap_start_0based:gap_end_0based + 1]
            gap_spacer_filter = _gap_spacer_filter_result(gap_seq, gap_spacer_filter_ctx)

            n_generated = 0
            n_pass_cheap = 0
            n_pass_pair = 0

            if int(gap_spacer_filter["pass"]) != 1:
                total_anchor_gap_spacer_reject += 1
                anchor_rows.append(
                    {
                        "target_id": target_id,
                        "anchor_id": anchor_id,
                        "gap_start_1based": gap_start_0based + 1,
                        "gap_end_1based": gap_end_0based + 1,
                        "gap_seq": gap_seq,
                        "adaptor_gap_filter_applied": int(gap_spacer_filter["applied"]),
                        "adaptor_gap_filter_pass": int(gap_spacer_filter["pass"]),
                        "adaptor_gap_filter_reason": str(gap_spacer_filter["reason"]),
                        "adaptor_5p_spacer_seq": str(gap_spacer_filter["spacer_5p"]),
                        "adaptor_3p_spacer_seq": str(gap_spacer_filter["spacer_3p"]),
                        "n_children_generated": 0,
                        "n_children_pass_cheap": 0,
                        "n_children_pass_pair": 0,
                    }
                )
                continue

            # [P0072a] begin: side-local half-probe candidate buffers
            left_half_candidates = []
            right_half_candidates = []
            right_seen_lengths = set()
            # [P0072a] end

            for left_len in range(half_len_min_nt, half_len_max_nt + 1):
                left_start_0based = gap_start_0based - left_len
                left_end_0based = gap_start_0based - 1
                if left_start_0based < 0:
                    continue

                left_target_seq = sequence[left_start_0based:gap_start_0based]
                left_seq = _reverse_complement(left_target_seq)

                left_gc = _gc_fraction(left_seq)
                left_homopolymer = _max_homopolymer_run(left_seq)
                left_pass_gc = gc_min_fraction <= left_gc <= gc_max_fraction
                left_pass_homopolymer = left_homopolymer <= max_homopolymer_nt
                left_pass_canonical = _is_canonical_dna(left_seq)
                left_low_complexity_score = _dinucleotide_entropy(left_seq)
                left_pass_low_complexity = left_low_complexity_score >= low_complexity_entropy_min
                left_repeat_motif, left_repeat_copy_count = _detect_repeat_motif(
                    left_seq,
                    min_repeats_by_len=repeat_min_repeats_by_len,
                )
                left_pass_repeat_motif = left_repeat_copy_count == 0
                left_pass_cheap = (
                    left_pass_gc
                    and left_pass_homopolymer
                    and left_pass_canonical
                    and left_pass_low_complexity
                    and left_pass_repeat_motif
                )

                left_half_candidates.append(
                    {
                        "side": "left",
                        "len_nt": left_len,
                        "start_0based": left_start_0based,
                        "end_0based": left_end_0based,
                        "start_1based": left_start_0based + 1,
                        "end_1based": left_end_0based + 1,
                        "target_seq": left_target_seq,
                        "seq": left_seq,
                        "gc_fraction": round(left_gc, 4),
                        "max_homopolymer_nt": left_homopolymer,
                        "pass_gc": 1 if left_pass_gc else 0,
                        "pass_homopolymer": 1 if left_pass_homopolymer else 0,
                        "pass_canonical": 1 if left_pass_canonical else 0,
                        "low_complexity_score": round(left_low_complexity_score, 4),
                        "pass_low_complexity": 1 if left_pass_low_complexity else 0,
                        "repeat_motif": left_repeat_motif,
                        "repeat_copy_count": left_repeat_copy_count,
                        "pass_repeat_motif": 1 if left_pass_repeat_motif else 0,
                        "pass_cheap": 1 if left_pass_cheap else 0,
                    }
                )

                for right_len in range(half_len_min_nt, half_len_max_nt + 1):
                    right_start_0based = gap_end_0based + 1
                    right_end_exclusive = right_start_0based + right_len
                    if right_end_exclusive > seq_len:
                        continue

                    right_end_0based = right_end_exclusive - 1
                    right_target_seq = sequence[right_start_0based:right_end_exclusive]
                    right_seq = _reverse_complement(right_target_seq)

                    right_gc = _gc_fraction(right_seq)
                    right_homopolymer = _max_homopolymer_run(right_seq)
                    right_pass_gc = gc_min_fraction <= right_gc <= gc_max_fraction
                    right_pass_homopolymer = right_homopolymer <= max_homopolymer_nt
                    right_pass_canonical = _is_canonical_dna(right_seq)
                    right_low_complexity_score = _dinucleotide_entropy(right_seq)
                    right_pass_low_complexity = right_low_complexity_score >= low_complexity_entropy_min
                    right_repeat_motif, right_repeat_copy_count = _detect_repeat_motif(
                        right_seq,
                        min_repeats_by_len=repeat_min_repeats_by_len,
                    )
                    right_pass_repeat_motif = right_repeat_copy_count == 0
                    right_pass_cheap = (
                        right_pass_gc
                        and right_pass_homopolymer
                        and right_pass_canonical
                        and right_pass_low_complexity
                        and right_pass_repeat_motif
                    )

                    if right_len not in right_seen_lengths:
                        right_seen_lengths.add(right_len)
                        right_half_candidates.append(
                            {
                                "side": "right",
                                "len_nt": right_len,
                                "start_0based": right_start_0based,
                                "end_0based": right_end_0based,
                                "start_1based": right_start_0based + 1,
                                "end_1based": right_end_0based + 1,
                                "target_seq": right_target_seq,
                                "seq": right_seq,
                                "gc_fraction": round(right_gc, 4),
                                "max_homopolymer_nt": right_homopolymer,
                                "pass_gc": 1 if right_pass_gc else 0,
                                "pass_homopolymer": 1 if right_pass_homopolymer else 0,
                                "pass_canonical": 1 if right_pass_canonical else 0,
                                "low_complexity_score": round(right_low_complexity_score, 4),
                                "pass_low_complexity": 1 if right_pass_low_complexity else 0,
                                "repeat_motif": right_repeat_motif,
                                "repeat_copy_count": right_repeat_copy_count,
                                "pass_repeat_motif": 1 if right_pass_repeat_motif else 0,
                                "pass_cheap": 1 if right_pass_cheap else 0,
                            }
                        )

                    n_generated += 1
                    total_child_generated += 1

                    pair_pass_cheap = left_pass_cheap and right_pass_cheap
                    if left_pass_cheap:
                        pass
                    if pair_pass_cheap or left_pass_cheap or right_pass_cheap:
                        pass
                    if left_pass_cheap and right_pass_cheap:
                        n_pass_cheap += 1
                        total_child_pass_cheap += 1

                    # [P312] Reject candidates whose full genomic span
                    # (left arm start .. right arm end) overlaps a target
                    # region the user flagged exclude_design=true. Checked
                    # here, before the candidate is written to the
                    # BLAST/Bowtie2 FASTA input, so excluded candidates never
                    # reach the expensive downstream screening/Primer3 steps.
                    excluded_by_annotation = _overlaps_any_interval(
                        exclude_intervals_by_target.get(target_id, ()),
                        left_start_0based + 1,
                        right_end_0based + 1,
                    )
                    reject_reason = "excluded_annotation" if excluded_by_annotation else ""
                    effective_pass_pair = pair_pass_cheap and not excluded_by_annotation
                    if excluded_by_annotation:
                        total_child_excluded_annotation += 1
                    if effective_pass_pair:
                        total_child_pass_pair += 1
                        n_pass_pair += 1

                    candidate_id = f"{anchor_id}__L{left_len}_R{right_len}"
                    child_row = {
                        "target_id": target_id,
                        "anchor_id": anchor_id,
                        "candidate_id": candidate_id,
                        "gap_start_1based": gap_start_0based + 1,
                        "gap_end_1based": gap_end_0based + 1,
                        "left_len_nt": left_len,
                        "right_len_nt": right_len,
                        "left_start_1based": left_start_0based + 1,
                        "left_end_1based": left_end_0based + 1,
                        "right_start_1based": right_start_0based + 1,
                        "right_end_1based": right_end_0based + 1,
                        "left_target_seq": left_target_seq,
                        "right_target_seq": right_target_seq,
                        "left_seq": left_seq,
                        "right_seq": right_seq,
                        "left_gc_fraction": round(left_gc, 4),
                        "right_gc_fraction": round(right_gc, 4),
                        "left_max_homopolymer_nt": left_homopolymer,
                        "right_max_homopolymer_nt": right_homopolymer,
                        "left_pass_gc": 1 if left_pass_gc else 0,
                        "right_pass_gc": 1 if right_pass_gc else 0,
                        "left_pass_homopolymer": 1 if left_pass_homopolymer else 0,
                        "right_pass_homopolymer": 1 if right_pass_homopolymer else 0,
                        "left_pass_canonical": 1 if left_pass_canonical else 0,
                        "right_pass_canonical": 1 if right_pass_canonical else 0,
                        "left_low_complexity_score": round(left_low_complexity_score, 4),
                        "right_low_complexity_score": round(right_low_complexity_score, 4),
                        "left_pass_low_complexity": 1 if left_pass_low_complexity else 0,
                        "right_pass_low_complexity": 1 if right_pass_low_complexity else 0,
                        "left_repeat_motif": left_repeat_motif,
                        "right_repeat_motif": right_repeat_motif,
                        "left_repeat_copy_count": left_repeat_copy_count,
                        "right_repeat_copy_count": right_repeat_copy_count,
                        "left_pass_repeat_motif": 1 if left_pass_repeat_motif else 0,
                        "right_pass_repeat_motif": 1 if right_pass_repeat_motif else 0,
                        "pass_cheap": 1 if pair_pass_cheap else 0,
                        "pass_pair": 1 if effective_pass_pair else 0,
                        "reject_reason": reject_reason,
                    }
                    child_rows.append(child_row)

                    if effective_pass_pair:
                        fasta_records.append((f"{candidate_id}__L", left_seq))
                        fasta_records.append((f"{candidate_id}__R", right_seq))

            anchor_rows.append(
                {
                    "target_id": target_id,
                    "anchor_id": anchor_id,
                    "gap_start_1based": gap_start_0based + 1,
                    "gap_end_1based": gap_end_0based + 1,
                    "gap_seq": gap_seq,
                    "adaptor_gap_filter_applied": int(gap_spacer_filter["applied"]),
                    "adaptor_gap_filter_pass": int(gap_spacer_filter["pass"]),
                    "adaptor_gap_filter_reason": str(gap_spacer_filter["reason"]),
                    "adaptor_5p_spacer_seq": str(gap_spacer_filter["spacer_5p"]),
                    "adaptor_3p_spacer_seq": str(gap_spacer_filter["spacer_3p"]),
                    "n_children_generated": n_generated,
                    "n_children_pass_cheap": n_pass_cheap,
                    "n_children_pass_pair": n_pass_pair,
                }
            )

    with anchor_groups_path.open("w", encoding="utf-8", newline="") as fh:
        import csv
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "target_id",
                "anchor_id",
                "gap_start_1based",
                "gap_end_1based",
                "gap_seq",
                "adaptor_gap_filter_applied",
                "adaptor_gap_filter_pass",
                "adaptor_gap_filter_reason",
                "adaptor_5p_spacer_seq",
                "adaptor_3p_spacer_seq",
                "n_children_generated",
                "n_children_pass_cheap",
                "n_children_pass_pair",
            ]
        )
        for row in anchor_rows:
            writer.writerow(
                [
                    row["target_id"],
                    row["anchor_id"],
                    row["gap_start_1based"],
                    row["gap_end_1based"],
                    row["gap_seq"],
                    row["adaptor_gap_filter_applied"],
                    row["adaptor_gap_filter_pass"],
                    row["adaptor_gap_filter_reason"],
                    row["adaptor_5p_spacer_seq"],
                    row["adaptor_3p_spacer_seq"],
                    row["n_children_generated"],
                    row["n_children_pass_cheap"],
                    row["n_children_pass_pair"],
                ]
            )

    with child_candidates_path.open("w", encoding="utf-8", newline="") as fh:
        import csv
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "target_id",
                "anchor_id",
                "candidate_id",
                "gap_start_1based",
                "gap_end_1based",
                "left_len_nt",
                "right_len_nt",
                "left_start_1based",
                "left_end_1based",
                "right_start_1based",
                "right_end_1based",
                "left_target_seq",
                "right_target_seq",
                "left_seq",
                "right_seq",
                "left_gc_fraction",
                "right_gc_fraction",
                "left_max_homopolymer_nt",
                "right_max_homopolymer_nt",
                "left_pass_gc",
                "right_pass_gc",
                "left_pass_homopolymer",
                "right_pass_homopolymer",
                "left_pass_canonical",
                "right_pass_canonical",
                "left_low_complexity_score",
                "right_low_complexity_score",
                "left_pass_low_complexity",
                "right_pass_low_complexity",
                "left_repeat_motif",
                "right_repeat_motif",
                "left_repeat_copy_count",
                "right_repeat_copy_count",
                "left_pass_repeat_motif",
                "right_pass_repeat_motif",
                "pass_cheap",
                "pass_pair",
                "reject_reason",
            ]
        )
        for row in child_rows:
            writer.writerow(
                [
                    row["target_id"],
                    row["anchor_id"],
                    row["candidate_id"],
                    row["gap_start_1based"],
                    row["gap_end_1based"],
                    row["left_len_nt"],
                    row["right_len_nt"],
                    row["left_start_1based"],
                    row["left_end_1based"],
                    row["right_start_1based"],
                    row["right_end_1based"],
                    row["left_target_seq"],
                    row["right_target_seq"],
                    row["left_seq"],
                    row["right_seq"],
                    row["left_gc_fraction"],
                    row["right_gc_fraction"],
                    row["left_max_homopolymer_nt"],
                    row["right_max_homopolymer_nt"],
                    row["left_pass_gc"],
                    row["right_pass_gc"],
                    row["left_pass_homopolymer"],
                    row["right_pass_homopolymer"],
                    row["left_pass_canonical"],
                    row["right_pass_canonical"],
                    row["left_low_complexity_score"],
                    row["right_low_complexity_score"],
                    row["left_pass_low_complexity"],
                    row["right_pass_low_complexity"],
                    row["left_repeat_motif"],
                    row["right_repeat_motif"],
                    row["left_repeat_copy_count"],
                    row["right_repeat_copy_count"],
                    row["left_pass_repeat_motif"],
                    row["right_pass_repeat_motif"],
                    row["pass_cheap"],
                    row["pass_pair"],
                    row.get("reject_reason", ""),
                ]
            )

    with candidates_fasta_path.open("w", encoding="utf-8") as fh:
        for record_id, seq in fasta_records:
            fh.write(f">{record_id}\n{seq}\n")

    summary = {
        "probe_sequence_orientation": "antisense_to_input_target",
        "target_count": len(targets),
        "anchor_group_count": len(anchor_rows),
        "adaptor_gap_filter_applied": bool(gap_spacer_filter_ctx.get("applied", False)),
        "adaptor_5p_spacer_seq": str(gap_spacer_filter_ctx.get("spacer_5p") or ""),
        "adaptor_3p_spacer_seq": str(gap_spacer_filter_ctx.get("spacer_3p") or ""),
        "adaptor_gap_filter_reject_count": total_anchor_gap_spacer_reject,
        "annotation_exclusion_reject_count": total_child_excluded_annotation,
        "child_candidate_count": len(child_rows),
        "pass_pair_candidate_count": sum(1 for row in child_rows if row["pass_pair"] == 1),
        "query_sequence_count": len(fasta_records),
        "config": config,
    }
    _write_json(candidate_summary_path, summary)
    return {
        "summary": summary,
        "anchor_rows": anchor_rows,
        "child_rows": child_rows,
    }


def _resolve_bowtie2_executable() -> str:
    found = shutil.which("bowtie2")
    if not found:
        raise FileNotFoundError("bowtie2 executable was not found on PATH.")
    return found


def _resolve_blastn_executable() -> str:
    found = shutil.which("blastn")
    if not found:
        raise FileNotFoundError("blastn executable was not found on PATH.")
    return found


def _execute_search(command: list[str], raw_path: Path, stderr_path: Path) -> subprocess.CompletedProcess:
    # Journal before execution so a missing executable or partial output is not
    # confused with successfully parsed evidence. No raw-retention policy change.
    journal = raw_path.with_suffix(raw_path.suffix + ".execution.json")
    payload = {"schema": "F6_SEARCH_EXECUTION_V1", "command": command,
               "raw_path": raw_path.name, "status": "INCOMPLETE",
               "evidence_kind": "original_search_output", "parameter_source": "command",
               "run_context": "run_context.json", "reference_source": "command"}
    atomic_json(journal, payload)
    try:
        completed = run_owned(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        payload.update(status="UNAVAILABLE", error=str(exc))
        atomic_json(journal, payload)
        raise
    stderr_path.write_text(completed.stderr or "", encoding="utf-8")
    payload.update(status="EXECUTED_UNPARSED" if completed.returncode == 0 else "TOOL_FAILED",
                   returncode=completed.returncode, raw_identity=_safe_file_identity(raw_path))
    atomic_json(journal, payload)
    setattr(completed, "spd_command", list(command))
    return completed


def _run_blast_short(
    *,
    blastn_executable: str,
    blast_db_prefix: str,
    targets_fasta: Path,
    out_path: Path,
    stderr_path: Path,
    search_defaults: dict[str, object],
) -> subprocess.CompletedProcess:
    validate_blast_outfmt(search_defaults.get('outfmt'))
    command = [
        blastn_executable,
        "-task",
        str(search_defaults.get("task", "blastn-short") or "blastn-short"),
        "-db",
        str(blast_db_prefix),
        "-query",
        str(targets_fasta),
        "-out",
        str(out_path),
        "-outfmt",
        BLAST_OUTFMT,
        "-dust",
        str(search_defaults.get("dust", "no") or "no"),
        "-soft_masking",
        str(search_defaults.get("soft_masking", "false") or "false"),
        "-perc_identity",
        str(_value_or_default(search_defaults, "perc_identity", 100)),
        "-qcov_hsp_perc",
        str(_value_or_default(search_defaults, "qcov_hsp_perc", 100)),
        "-max_target_seqs",
        str(BLAST_SUBJECT_REPORT_LIMIT),
        "-num_threads",
        str(_resolved_thread_count(search_defaults, "threads")),
    ]
    return _execute_search(command, out_path, stderr_path)



def _parse_blast_hits_tsv(path: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    hits: list[dict[str, object]] = []
    target_hit_counts: Counter[str] = Counter()

    if not path.exists():
        raise FileNotFoundError(f"BLAST output is missing: {path}")

    with path.open("r", encoding="utf-8") as fh:
        for line_number, raw_line in enumerate(fh, start=1):
            line = raw_line.rstrip("\n")
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != len(BLAST_FIELDS):
                raise ValueError(
                    f"Malformed BLAST outfmt6 row in {path} at line {line_number}: "
                    f"expected 13 tab-delimited fields, observed {len(fields)}"
                )

            values = dict(zip(BLAST_FIELDS, fields))
            try:
                candidate_id, query_side = _split_query_id(values['qseqid'])
                evalue_number = float(values['evalue'])
                row = {
                    "target_id": values['qseqid'],
                    "candidate_id": candidate_id,
                    "query_side": query_side,
                    "reference_name": values['sseqid'],
                    "start_1based": int(values['sstart']),
                    "end_1based": int(values['send']),
                    "strand": values['sstrand'],
                    "alignment_length": int(values['length']),
                    "percent_identity": float(values['pident']),
                    "mismatch_count": int(values['mismatch']),
                    "gapopen_count": int(values['gapopen']),
                    "query_start_1based": int(values['qstart']),
                    "query_end_1based": int(values['qend']),
                    "evalue": values['evalue'],
                    "bitscore": float(values['bitscore']),
                }
            except ValueError as exc:
                raise ValueError(
                    f"Malformed BLAST numeric field in {path} at line {line_number}: {exc}"
                ) from exc
            numeric_values = (row["percent_identity"], row["bitscore"], evalue_number)
            if (not fields[0] or not fields[1] or row["strand"] not in {"plus", "minus"}
                    or not all(math.isfinite(value) and value >= 0 for value in numeric_values)
                    or row["percent_identity"] > 100
                    or any(row[key] <= 0 for key in ("start_1based", "end_1based", "alignment_length", "query_start_1based", "query_end_1based"))
                    or row["mismatch_count"] < 0 or row["gapopen_count"] < 0):
                raise ValueError(f"Malformed BLAST field domain in {path} at line {line_number}")
            hits.append(row)
            target_hit_counts[row["target_id"]] += 1

    summary = {
        "total_hits": len(hits),
        "aligned_target_count": len(target_hit_counts),
        "target_hit_counts": dict(sorted(target_hit_counts.items())),
        "malformed_row_count": 0,
        "parser_policy": "strict_13_field_outfmt6_v1",
    }
    return hits, summary


def _write_blast_hits_tsv(path: Path, hits: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "target_id",
                "reference_name",
                "start_1based",
                "end_1based",
                "strand",
                "alignment_length",
                "percent_identity",
                "mismatch_count",
                "gapopen_count",
                "query_start_1based",
                "query_end_1based",
                "evalue",
                "bitscore",
            ]
        )
        for row in hits:
            writer.writerow(
                [
                    row["target_id"],
                    row["reference_name"],
                    row["start_1based"],
                    row["end_1based"],
                    row["strand"],
                    row["alignment_length"],
                    row["percent_identity"],
                    row["mismatch_count"],
                    row["gapopen_count"],
                    row["query_start_1based"],
                    row["query_end_1based"],
                    row["evalue"],
                    row["bitscore"],
                ]
            )


def _run_bowtie2(
    *,
    bowtie2_executable: str,
    bowtie2_index_prefix: str,
    targets_fasta: Path,
    sam_path: Path,
    stderr_path: Path,
    search_defaults: dict[str, object],
) -> subprocess.CompletedProcess:
    command = [
        bowtie2_executable,
        "-x",
        str(bowtie2_index_prefix),
        "-f",
        "-U",
        str(targets_fasta),
        "-S",
        str(sam_path),
        "-p",
        str(_resolved_thread_count(search_defaults, "threads")),
        "-k",
        str(_resolved_max_alignments_for_tile_screen(search_defaults)),
    ]

    alignment_mode = str(search_defaults.get("alignment_mode", "end-to-end") or "end-to-end").strip()
    if alignment_mode == "local":
        command.append("--local")
    else:
        command.append("--end-to-end")

    sensitivity_preset = str(search_defaults.get("sensitivity_preset", "very-sensitive") or "very-sensitive").strip()
    if sensitivity_preset:
        command.append(f"--{sensitivity_preset}")

    if bool(search_defaults.get("no_unaligned", True)):
        command.append("--no-unal")

    return _execute_search(command, sam_path, stderr_path)



def _parse_bowtie2_sam(sam_path: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    hits: list[dict[str, object]] = []
    target_hit_counts: Counter[str] = Counter()

    if not sam_path.exists():
        raise FileNotFoundError(f"SAM output is missing: {sam_path}")

    with sam_path.open("r", encoding="utf-8") as fh:
        for line_number, line in enumerate(fh, start=1):
            if not line or line.startswith("@"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 11:
                raise ValueError(f"Malformed SAM row in {sam_path} at line {line_number}: expected at least 11 fields")

            qname = fields[0]
            flag = int(fields[1])
            rname = fields[2]
            pos_1based = int(fields[3])
            mapq = int(fields[4])
            cigar = fields[5]
            seq = fields[9] if len(fields) > 9 else ""
            query_length = len(seq) if seq != "*" else 0
            mismatch_count = _sam_optional_nm(fields)

            # SAM v1.6 section 1.4: validate mandatory field domains before
            # interpreting 0x4. Reserved FLAG bits are ignored, not rejected.
            # An unmapped read may retain its mate's reference/coordinate.
            reference_name = r'[0-9A-Za-z!#$%&+./:;?@^_|~-][0-9A-Za-z!#$%&*+./:;=?@^_|~-]*'
            if (not re.fullmatch(r'[!-?A-~]{1,254}', qname)
                    or not 0 <= flag <= 65535
                    or not 0 <= pos_1based <= 2147483647
                    or not 0 <= mapq <= 255
                    or not 0 <= int(fields[7]) <= 2147483647
                    or not -2147483647 <= int(fields[8]) <= 2147483647
                    or not re.fullmatch(r'\*|' + reference_name, rname)
                    or not re.fullmatch(r'\*|=|' + reference_name, fields[6])
                    or not re.fullmatch(r'\*|(?:[0-9]+[MIDNSHP=X])+', cigar)
                    or not re.fullmatch(r'\*|[A-Za-z=.]+', seq)
                    or not re.fullmatch(r'[!-~]+', fields[10])
                    or (fields[10] != '*' and (seq == '*' or len(fields[10]) != query_length))):
                raise ValueError(f'Malformed SAM mandatory field at line {line_number}')
            if flag & 4:
                continue
            # Bowtie2 hit evidence needs a usable location when 0x4 is unset.
            if rname == '*' or pos_1based == 0:
                raise ValueError(f'Mapped Bowtie2 SAM row lacks a location at line {line_number}')
            query_consumed_length, reference_consumed_length = _cigar_consumption(cigar)
            if seq != '*' and query_length != query_consumed_length:
                raise ValueError(f'SAM sequence/CIGAR query length mismatch at line {line_number}')
            if fields[10] != '*' and len(fields[10]) != query_length:
                raise ValueError(f'SAM quality/sequence length mismatch at line {line_number}')
            candidate_id, query_side = _split_query_id(qname)
            strand = "-" if (flag & 16) else "+"
            end_1based = pos_1based + reference_consumed_length - 1
            if end_1based > 2147483647:
                raise ValueError('SAM reference endpoint out of range')
            row = {
                "target_id": qname,
                "candidate_id": candidate_id,
                "query_side": query_side,
                "flag": flag,
                "reference_name": rname,
                "position_1based": pos_1based,
                "position_0based": pos_1based - 1,
                "end_1based": end_1based,
                "mapq": mapq,
                "cigar": cigar,
                "strand": strand,
                "query_length": query_length,
                "query_consumed_length": query_consumed_length,
                "mismatch_count": mismatch_count,
            }
            hits.append(row)
            target_hit_counts[qname] += 1

    summary = {
        "total_hits": len(hits),
        "aligned_target_count": len(target_hit_counts),
        "target_hit_counts": dict(sorted(target_hit_counts.items())),
    }
    return hits, summary


def _write_hits_tsv(path: Path, hits: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(
            [
                "target_id",
                "flag",
                "reference_name",
                "position_1based",
                "position_0based",
                "mapq",
                "cigar",
                "strand",
            ]
        )
        for row in hits:
            writer.writerow(
                [
                    row["target_id"],
                    row["flag"],
                    row["reference_name"],
                    row["position_1based"],
                    row["position_0based"],
                    row["mapq"],
                    row["cigar"],
                    row["strand"],
                ]
            )



def main() -> int:
    install_worker_signal_handlers()
    parser = argparse.ArgumentParser(description="split-probe-designer async Design Run stub")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    run_id = str(args.run_id).strip()
    output_dir = Path(args.output_dir).expanduser().resolve()
    require_current_source_qualified()
    output_dir.mkdir(parents=True, exist_ok=True)
    from .structure_selection import existing_run_guard
    replay = existing_run_guard(output_dir, run_id)
    if replay is not None:
        return replay

    status_path = output_dir / "worker_status.json"
    phase_path = output_dir / "worker_phase.json"
    stdout_log_path = output_dir / "worker_stdout.log"
    error_traceback_path = output_dir / "worker_error_traceback.txt"
    anchor_groups_path = output_dir / "split_probe_anchor_groups.tsv"
    child_candidates_path = output_dir / "split_probe_children.tsv"
    candidates_fasta_path = output_dir / "split_probe_candidates.fasta"
    candidate_summary_path = output_dir / "split_probe_candidate_summary.json"
    candidate_eval_summary_path = output_dir / "candidate_eval_summary.json"
    half_blast_screen_summary_path = output_dir / "half_blast_screen_summary.json"
    run_db_path = output_dir / "run_db.sqlite3"
    candidate_eval_tsv_path = output_dir / "candidate_eval.tsv"
    candidate_primer3_tsv_path = output_dir / "candidate_primer3_eval.tsv"
    candidate_primer3_summary_path = output_dir / "candidate_primer3_summary.json"
    preblast_tm_first_tsv_path = output_dir / "preblast_tm_first.tsv"
    preblast_tm_first_summary_path = output_dir / "preblast_tm_first_summary.json"
    bowtie2_summary_path = output_dir / "bowtie2_result_summary.json"
    tile_bowtie_summary_path = output_dir / "tile_bowtie_screen_summary.json"
    tile_fasta_path = output_dir / "bowtie2_tile_screen.fasta"
    sam_path = output_dir / "bowtie2_tile_alignments.sam"
    hits_tsv_path = output_dir / "bowtie2_tile_hits.tsv"
    tile_screen_tsv_path = output_dir / "tile_bowtie_screen.tsv"
    stderr_path = output_dir / "bowtie2_stderr.log"
    blast_summary_path = output_dir / "blast_short_result_summary.json"
    result_stub_path = output_dir / "result_stub.json"

    current_phase = "startup"

    def write_status(status: str, message: str, *, phase: str | None = None, extra: dict[str, object] | None = None) -> None:
        payload = {
            "run_id": run_id,
            "status": status,
            "message": message,
            "phase": phase or current_phase,
            "updated_at_utc": _utc_now(),
        }
        if extra:
            payload.update(extra)
        _write_json(status_path, payload)

    def write_phase(phase: str, message: str, *, status: str = "running", extra: dict[str, object] | None = None) -> None:
        nonlocal current_phase
        current_phase = phase
        phase_payload = {
            "run_id": run_id,
            "phase": phase,
            "message": message,
            "updated_at_utc": _utc_now(),
        }
        if extra:
            phase_payload.update(extra)
        _write_json(phase_path, phase_payload)
        write_status(status, message, phase=phase, extra=extra)

    def emit(message: str) -> None:
        line = message.rstrip()
        with stdout_log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        print(line, flush=True)

    conn: sqlite3.Connection | None = None
    run_context: dict = {}
    candidate_eval_rows: list[dict[str, object]] = []
    removed_artifacts: set[str] = set()
    begin_finalization(output_dir)
    capture_token = TOOL_CAPTURE_ROOT.set(output_dir)

    try:
        atomic_json(output_dir / "run_identity.json", {
            "schema": PROVENANCE_SCHEMA_VERSION, "run_id": run_id,
            "primer3_diagnostic_contract": PRIMER3_DIAGNOSTIC_SCHEMA,
            "primer3_parent_contract": PRIMER3_PARENT_SCHEMA,
            "primer3_chemistry": PRIMER3_CHEMISTRY,
            "f5_raw_evidence_contract": F5_RAW_EVIDENCE_CONTRACT,
            "app_version": _read_package_version(), "package_version": _installed_package_version(),
            "python_version": sys.version, "platform": platform.platform(),
            "executed_source_digest": _executed_source_digest(),
            "optimization_flags": _optimization_flags(),
            "f5_policy_status": "AUTHOR_APPROVED_RETURNED_HSP_COUNT_ONLY", "search_evidence_status": "NOT_COLLECTED",
            "tools": {name: {"resolved_path": shutil.which(name), "capture_status": "NOT_RUN_PREFLIGHT"}
                      for name in ("bowtie2", "blastn", "primer3_core")},
            **_runtime_source_identity(),
        })
        write_phase("load_run_context", "Loading run context.")
        emit(f"[design-run] {run_id} loading run context")
        run_context = _load_run_context(output_dir)
        identity_path = output_dir / "run_identity.json"
        identity = json.loads(identity_path.read_text())
        identity["optimization_flags"] = _optimization_flags(run_context)
        identity["reference_snapshot"] = _capture_reference_snapshot(run_context, output_dir)
        atomic_json(identity_path, identity)
        _validate_run_context_preflight(run_context)
        from .structure_selection import enabled as r5_enabled
        if r5_enabled(run_context):
            from .scientific_identity import capture
            scientific_input = capture(output_dir, run_context, run_id)
            identity['scientific_identity_contract'] = scientific_input['schema']
            atomic_json(identity_path, identity)
        targets_fasta = output_dir / "targets.fasta"
        if not targets_fasta.exists():
            raise FileNotFoundError(f"targets.fasta is missing: {targets_fasta}")
        target_records = _read_fasta_records(targets_fasta)
        target_lengths = {
            str(row["record_id"]): len(str(row["sequence"])) for row in target_records
        }
        _validate_run_context_preflight(run_context, target_lengths=target_lengths)
        write_phase("reference_preflight", "Verifying declared genome FASTA checksum.")
        _validate_reference_checksum(run_context)
        identity["tools"] = {
            name: (_tool_version_capture(executable, args) if executable else {"capture_status": "UNAVAILABLE"})
            for name, args in (("bowtie2", ["--version"]), ("blastn", ["-version"]), ("primer3_core", ["--about"]))
            for executable in [shutil.which(name)]
        }
        atomic_json(identity_path, identity)

        bowtie2_index_prefix = str(run_context.get("resolved_bowtie2_index_prefix", "") or "").strip()
        if not bowtie2_index_prefix:
            raise ValueError("resolved_bowtie2_index_prefix is missing from run_context.json")

        blast_db_prefix = str(run_context.get("resolved_blast_db_prefix", "") or "").strip()
        if not blast_db_prefix:
            raise ValueError("resolved_blast_db_prefix is missing from run_context.json")

        design_defaults = dict(run_context.get("design_defaults_snapshot") or {})
        candidate_defaults = dict(design_defaults.get("candidate_generation") or {})
        search_defaults = dict(design_defaults.get("search_defaults") or {})
        bowtie2_defaults = dict(search_defaults.get("bowtie2") or {})
        blast_defaults = dict(search_defaults.get("blast_short") or {})

        write_phase("candidate_generation", "Generating split-probe anchor groups and sweep child candidates.")
        emit("[design-run] generating split-probe anchor groups and sweep child candidates")
        candidate_result = _generate_split_probe_candidates(
            targets_fasta=targets_fasta,
            run_context=run_context,
            anchor_groups_path=anchor_groups_path,
            child_candidates_path=child_candidates_path,
            candidates_fasta_path=candidates_fasta_path,
            candidate_summary_path=candidate_summary_path,
        )
        candidate_summary = dict(candidate_result["summary"])
        anchor_rows = list(candidate_result["anchor_rows"])
        child_rows = list(candidate_result["child_rows"])

        split_probe_generation_started_at = time.perf_counter()
        emit(f"[design-run] anchor_group_count={candidate_summary['anchor_group_count']}")
        emit(f"[design-run] child_candidate_count={candidate_summary['child_candidate_count']}")
        emit(f"[design-run] pass_pair_candidate_count={candidate_summary['pass_pair_candidate_count']}")
        emit(f"[design-run] query_sequence_count={candidate_summary['query_sequence_count']}")
        emit(
            f"[design-run][timing] split_probe_generation done "
            f"elapsed_sec={time.perf_counter() - split_probe_generation_started_at:.3f}"
        )

        if int(candidate_summary["query_sequence_count"]) <= 0:
            raise ValueError("No split-probe candidate half sequences passed cheap filters.")

        target_rows = _read_tsv_rows(output_dir / "targets.tsv")

        write_phase(
            "run_db_init",
            "Initializing run aggregate database.",
            extra={
                "anchor_group_count": int(candidate_summary["anchor_group_count"]),
                "child_candidate_count": int(candidate_summary["child_candidate_count"]),
                "query_sequence_count": int(candidate_summary["query_sequence_count"]),
            },
        )
        conn = _initialize_run_db(run_db_path)
        _seed_target_input_rows(conn, target_rows)
        _seed_run_db_candidates(
            conn,
            anchor_rows=anchor_rows,
            child_rows=child_rows,
        )
        _record_run_identity_provenance(conn, run_id=run_id, run_context=run_context)
        _record_reference_identity_provenance(
            conn,
            run_id=run_id,
            run_context=run_context,
            targets_fasta=targets_fasta,
            bowtie2_index_prefix=bowtie2_index_prefix,
            blast_db_prefix=blast_db_prefix,
            reference_snapshot=identity["reference_snapshot"],
        )
        _record_file_manifest(
            conn,
            run_id=run_id,
            output_dir=output_dir,
            artifact_role="run_context",
            path=output_dir / "run_context.json",
        )
        _record_file_manifest(
            conn,
            run_id=run_id,
            output_dir=output_dir,
            artifact_role="target_input_fasta",
            path=targets_fasta,
        )
        conn.commit()

        bowtie2_executable = _resolve_bowtie2_executable()
        blastn_executable = _resolve_blastn_executable()
        _record_tool_identity_provenance(
            conn,
            run_id=run_id,
            tool_name="bowtie2",
            tool_role="tile_screen",
            executable=bowtie2_executable,
            version_args=["--version"],
        )
        _record_tool_identity_provenance(
            conn,
            run_id=run_id,
            tool_name="blastn",
            tool_role="half_screen",
            executable=blastn_executable,
            version_args=["-version"],
        )
        conn.commit()

        bowtie2_started_at = time.perf_counter()
        emit(f"[design-run] using bowtie2={bowtie2_executable}")
        emit(f"[design-run] using blastn={blastn_executable}")
        emit(f"[design-run] using bowtie2 index prefix={bowtie2_index_prefix}")
        emit(f"[design-run] using blast db prefix={blast_db_prefix}")

        tile_screen_rows = _collect_tile_screen_rows(child_rows)
        tile_records = [
            (str(row["tile_group_id"]), str(row["tile_sequence"]))
            for row in tile_screen_rows
        ]
        _write_fasta_records(tile_fasta_path, tile_records)

        write_phase("bowtie2_run", "Running Bowtie2 tile screening on longest tile set.")
        completed = _run_bowtie2(
            bowtie2_executable=bowtie2_executable,
            bowtie2_index_prefix=bowtie2_index_prefix,
            targets_fasta=tile_fasta_path,
            sam_path=sam_path,
            stderr_path=stderr_path,
            search_defaults=bowtie2_defaults,
        )

        emit(f"[design-run] bowtie2 returncode={completed.returncode}")
        emit(
            f"[design-run][timing] bowtie2 done "
            f"elapsed_sec={time.perf_counter() - bowtie2_started_at:.3f}"
        )
        if completed.returncode != 0:
            write_phase("bowtie2_failed", "Bowtie2 tile screening failed.", status="failed")
            emit("[design-run] bowtie2 failed; see bowtie2_stderr.log")
            result_payload = {
                "run_id": run_id,
                "status": "failed",
                "completed_at_utc": _utc_now(),
                "message": "P0052 Bowtie2 tile screening failed.",
                "bowtie2_executable": bowtie2_executable,
                "bowtie2_index_prefix": bowtie2_index_prefix,
                "candidate_summary": candidate_summary,
                "returncode": int(completed.returncode),
                "artifacts": [
                    "run_context.json",
                    "run_db.sqlite3",
                    "targets.tsv",
                    "targets.fasta",
                    "setup_preview.txt",
                    "worker_status.json",
                    "worker_phase.json",
                    "worker_stdout.log",
                    "split_probe_anchor_groups.tsv",
                    "split_probe_children.tsv",
                    "split_probe_candidates.fasta",
                    "split_probe_candidate_summary.json",
                    "bowtie2_tile_screen.fasta",
                    "bowtie2_stderr.log",
                ],
            }
            _write_json(bowtie2_summary_path, result_payload)
            _write_json(result_stub_path, result_payload)
            return int(completed.returncode)

        write_phase("bowtie2_parse", "Parsing Bowtie2 tile SAM output.")
        emit("[design-run] parsing Bowtie2 tile SAM output")
        bowtie2_hits, bowtie2_hit_summary = _parse_bowtie2_sam(sam_path)
        _write_hits_tsv(hits_tsv_path, bowtie2_hits)
        _record_search_evidence(
            conn,
            run_id=run_id,
            phase="bowtie2_tile",
            tool_name="bowtie2",
            query_class="tile",
            command=getattr(completed, "spd_command", []),
            parameters=bowtie2_defaults,
            raw_artifact_role="bowtie2_tile_alignments.sam",
            raw_artifact_path=sam_path,
            parsed_row_count=len(bowtie2_hits),
            capture_status=_retention_policy_status(),
            omission_reason="raw SAM is removed after parse unless SPLIT_PROBE_KEEP_INTERMEDIATES is enabled",
        )
        _record_file_manifest(
            conn,
            run_id=run_id,
            output_dir=output_dir,
            artifact_role="bowtie2_tile_hits",
            path=hits_tsv_path,
            retention_policy=_retention_policy_status(),
            capture_status=_retention_policy_status(),
        )

        tile_hit_counts = {str(k): int(v) for k, v in bowtie2_hit_summary["target_hit_counts"].items()}
        for row in tile_screen_rows:
            hit_count = int(tile_hit_counts.get(str(row["tile_group_id"]), 0))
            row["tile_hit_count"] = hit_count
            row["tile_pass"] = 1 if hit_count <= 1 else 0
            row["screening_status"] = "accept_tile" if row["tile_pass"] == 1 else "reject_tile"

        _insert_tile_bowtie_screen_rows(conn, tile_screen_rows)
        conn.commit()
        _write_tile_bowtie_screen_tsv(tile_screen_tsv_path, tile_screen_rows)

        tile_bowtie_screen_summary = {
            "tile_group_count": len(tile_screen_rows),
            "tile_pass_count": sum(1 for row in tile_screen_rows if int(row["tile_pass"]) == 1),
            "tile_reject_count": sum(1 for row in tile_screen_rows if int(row["tile_pass"]) == 0),
            "aligned_tile_count": int(bowtie2_hit_summary["aligned_target_count"]),
            "total_hits": int(bowtie2_hit_summary["total_hits"]),
            "artifacts": [
                "bowtie2_tile_screen.fasta",
                "bowtie2_tile_alignments.sam",
                "bowtie2_tile_hits.tsv",
                "tile_bowtie_screen.tsv",
            ],
        }
        _write_json(tile_bowtie_summary_path, tile_bowtie_screen_summary)

        bowtie2_result_payload = {
            "run_id": run_id,
            "status": "completed",
            "completed_at_utc": _utc_now(),
            "message": "P0052 Bowtie2 tile screening completed.",
            "bowtie2_executable": bowtie2_executable,
            "bowtie2_index_prefix": bowtie2_index_prefix,
            "search_defaults_snapshot": bowtie2_defaults,
            "candidate_generation_snapshot": candidate_defaults,
            "tile_bowtie_screen_summary": tile_bowtie_screen_summary,
            "aligned_target_count": int(bowtie2_hit_summary["aligned_target_count"]),
            "total_hits": int(bowtie2_hit_summary["total_hits"]),
            "target_hit_counts": bowtie2_hit_summary["target_hit_counts"],
            "candidate_summary": candidate_summary,
            "artifacts": [
                "run_context.json",
                "run_db.sqlite3",
                "targets.tsv",
                "targets.fasta",
                "setup_preview.txt",
                "worker_status.json",
                "worker_phase.json",
                "worker_stdout.log",
                "split_probe_anchor_groups.tsv",
                "split_probe_children.tsv",
                "split_probe_candidates.fasta",
                "split_probe_candidate_summary.json",
                "bowtie2_tile_screen.fasta",
                "bowtie2_stderr.log",
                "bowtie2_tile_alignments.sam",
                "bowtie2_tile_hits.tsv",
                "tile_bowtie_screen.tsv",
                "tile_bowtie_screen_summary.json",
                "bowtie2_result_summary.json",
            ],
        }
        _write_json(bowtie2_summary_path, bowtie2_result_payload)
        emit(f"[design-run] bowtie2 total_hits={bowtie2_result_payload['total_hits']}")
        emit(f"[design-run] bowtie2 aligned_target_count={bowtie2_result_payload['aligned_target_count']}")

        tile_pass_anchor_ids = {
            str(row["anchor_id"])
            for row in tile_screen_rows
            if int(row["tile_pass"]) == 1
        }

        tm_first_started_at = time.perf_counter()
        write_phase("preblast_tm_first", "Running experimental pre-BLAST Primer3 Tm assessment.")
        emit("[design-run][timing] preblast_tm_first start")
        preblast_tm_first_rows, preblast_tm_first_summary = _build_preblast_tm_first_rows(
            run_context=run_context,
            child_rows=child_rows,
            tile_pass_anchor_ids=tile_pass_anchor_ids,
            emit=emit,
        )
        _write_preblast_tm_first_tsv(preblast_tm_first_tsv_path, preblast_tm_first_rows)
        _write_json(preblast_tm_first_summary_path, preblast_tm_first_summary)
        tm_first_rejected_candidate_ids = {
            str(candidate_id)
            for candidate_id in list(preblast_tm_first_summary.get("rejected_candidate_ids", []))
        }
        emit(
            f"[design-run][timing] preblast_tm_first done "
            f"rejected_count={preblast_tm_first_summary.get('rejected_count', 0)} "
            f"elapsed_sec={time.perf_counter() - tm_first_started_at:.3f}"
        )

        blast_screen_started_at = time.perf_counter()
        write_phase("blast_screen", "Running direct BLAST half-probe screening.")
        emit("[design-run][timing] blast_screen start")
        blast_child_rows = [
            row for row in child_rows if str(row.get("candidate_id") or "") not in tm_first_rejected_candidate_ids
        ]
        half_screen_rows = [
            row for row in _collect_half_screen_groups(blast_child_rows)
            if str(row["anchor_id"]) in tile_pass_anchor_ids
        ]
        half_screen_rows, half_blast_hit_rows, half_blast_screen_summary = _representative_blast_screen(
            blastn_executable=blastn_executable,
            blast_db_prefix=blast_db_prefix,
            blast_defaults=blast_defaults,
            output_dir=output_dir,
            half_screen_rows=half_screen_rows,
            run_context=run_context,
        )
        _insert_half_blast_screen_rows(conn, half_screen_rows)
        for stage_info in list(half_blast_screen_summary.get("stage_evidence", [])):
            raw_artifact = str(stage_info.get("raw_artifact", ""))
            raw_path = output_dir / raw_artifact
            _record_search_evidence(
                conn,
                run_id=run_id,
                phase=f"blast_{stage_info.get('stage', 'unknown')}",
                tool_name="blastn",
                query_class="half_probe",
                command=list(stage_info.get("command") or []),
                parameters=blast_defaults,
                raw_artifact_role=raw_artifact,
                raw_artifact_path=raw_path,
                parsed_row_count=int(stage_info.get("parsed_row_count", 0) or 0),
                capture_status=_retention_policy_status(),
                omission_reason="raw BLAST output is removed after parse unless SPLIT_PROBE_KEEP_INTERMEDIATES is enabled",
            )
        _record_file_manifest(
            conn,
            run_id=run_id,
            output_dir=output_dir,
            artifact_role="blast_short_hits",
            path=output_dir / "blast_short_hits.tsv",
            retention_policy=_retention_policy_status(),
            capture_status=_retention_policy_status(),
        )
        conn.commit()
        _write_json(half_blast_screen_summary_path, half_blast_screen_summary)
        emit(
            f"[design-run][timing] blast_screen done "
            f"half_rows={len(half_screen_rows)} "
            f"raw_hit_rows={len(half_blast_hit_rows)} "
            f"screen_pass_count={half_blast_screen_summary.get('screen_pass_count', 'na')} "
            f"elapsed_sec={time.perf_counter() - blast_screen_started_at:.3f}"
        )

        blast_result_payload = {
            "run_id": run_id,
            "status": "completed",
            "completed_at_utc": _utc_now(),
            "message": "BLAST returned-HSP locus screening completed.",
            "blastn_executable": blastn_executable,
            "blast_db_prefix": blast_db_prefix,
            "search_defaults_snapshot": blast_defaults,
            "candidate_generation_snapshot": candidate_defaults,
            "half_blast_screen_summary": half_blast_screen_summary,
            "artifacts": [
                "run_context.json",
                "run_db.sqlite3",
                "targets.tsv",
                "targets.fasta",
                "setup_preview.txt",
                "worker_status.json",
                "worker_phase.json",
                "worker_stdout.log",
                "split_probe_anchor_groups.tsv",
                "split_probe_children.tsv",
                "split_probe_candidates.fasta",
                "split_probe_candidate_summary.json",
                "blast_short_shortest_screen.fasta",
                "blast_short_shortest_raw.tsv",
                "blast_short_shortest_expanded.tsv",
                "blast_short_shortest_stderr.log",
                "blast_short_longest_screen.fasta",
                "blast_short_longest_raw.tsv",
                "blast_short_longest_stderr.log",
                "blast_short_backoff_screen.fasta",
                "blast_short_backoff_raw.tsv",
                "blast_short_backoff_stderr.log",
                "blast_short_hits.tsv",
                "half_blast_screen.tsv",
                "half_blast_screen_summary.json",
                "blast_short_result_summary.json",
            ],
        }
        _write_json(blast_summary_path, blast_result_payload)

        candidate_eval_started_at = time.perf_counter()
        write_phase("candidate_eval", "Building candidate_eval aggregate rows.")
        emit("[design-run][timing] candidate_eval start")
        candidate_eval_rows = _build_candidate_eval_rows(
            child_rows=child_rows,
            tile_screen_rows=tile_screen_rows,
            half_screen_rows=half_screen_rows,
            tm_first_rejected_candidate_ids=tm_first_rejected_candidate_ids,
        )
        _insert_candidate_eval_rows(conn, candidate_eval_rows)
        conn.commit()
        _write_candidate_eval_tsv(candidate_eval_tsv_path, candidate_eval_rows)

        candidate_eval_summary = {
            "candidate_count": len(candidate_eval_rows),
            "pass_pair_count": sum(int(row["pass_pair"]) for row in candidate_eval_rows),
            "screening_eligible_count": sum(int(row["screening_eligible"]) for row in candidate_eval_rows),
            "screening_complete_count": sum(int(row["screening_complete"]) for row in candidate_eval_rows),
            "tile_screen_pass_count": sum(int(row["tile_screen_pass"]) for row in candidate_eval_rows),
            "screen_pass_count": sum(int(row["blast_screen_pass"]) for row in candidate_eval_rows),
            "off_target_risk_count": sum(int(row["off_target_risk_flag"]) for row in candidate_eval_rows),
            "preblast_tm_first_reject_count": len(tm_first_rejected_candidate_ids),
            "not_screened_tm_ineligible_count": sum(
                1 for row in candidate_eval_rows if row.get("blast_screen_status") == "NOT_SCREENED_TM_INELIGIBLE"
            ),
            "top_candidate_id": candidate_eval_rows[0]["candidate_id"] if candidate_eval_rows else "",
        }
        _write_json(candidate_eval_summary_path, candidate_eval_summary)
        emit(
            f"[design-run][timing] candidate_eval done "
            f"candidate_count={len(candidate_eval_rows)} "
            f"screen_pass_count={candidate_eval_summary.get('screen_pass_count', 'na')} "
            f"elapsed_sec={time.perf_counter() - candidate_eval_started_at:.3f}"
        )

        primer3_eval_started_at = time.perf_counter()
        write_phase("primer3_eval", "Running Primer3 single/pair/adapter candidate evaluation.")
        emit("[design-run][timing] primer3_eval start")
        candidate_primer3_rows, candidate_primer3_summary = _build_candidate_primer3_rows(
            run_context=run_context,
            child_rows=child_rows,
            candidate_eval_rows=candidate_eval_rows,
            emit=emit,
        )
        emit(
            f"[design-run][timing] primer3_eval done "
            f"candidate_rows={len(candidate_primer3_rows)} "
            f"elapsed_sec={time.perf_counter() - primer3_eval_started_at:.3f}"
        )
        _insert_candidate_primer3_rows(conn, candidate_primer3_rows, run_id=run_id)
        conn.commit()
        _write_candidate_primer3_tsv(candidate_primer3_tsv_path, candidate_primer3_rows)
        _write_json(candidate_primer3_summary_path, candidate_primer3_summary)

        tm_filtered_candidate_rows, tm_filter_summary = _apply_tm_filters_and_preference(
            run_context=run_context,
            candidate_primer3_rows=candidate_primer3_rows,
            emit=emit,
        )

        subset_candidate_rows, subset_table_rows, subset_candidate_summary, scored_candidate_rows = (
            _select_qc_candidate_subset(
                run_context=run_context,
                child_rows=child_rows,
                candidate_primer3_rows=tm_filtered_candidate_rows,
            )
        )
        from .structure_selection import enabled as structure_aware_enabled, production_select
        structure_aware = structure_aware_enabled(run_context)
        if structure_aware:
            _insert_candidate_score_rows(conn, scored_candidate_rows)
            conn.commit()
            subset_candidate_rows, subset_table_rows, subset_candidate_summary, saved_full_probe_stub_rows = production_select(
                conn=conn, context=run_context, ranked=scored_candidate_rows,
                output_dir=output_dir, run_id=run_id, emit=emit,
            )
            _record_candidate_trace_provenance(conn, run_id=run_id,
                candidate_eval_rows=candidate_eval_rows, subset_table_rows=subset_table_rows,
                design_defaults=design_defaults)
            _write_json(output_dir / "display_candidate_subset_summary.json", subset_candidate_summary)
            full_probe_qc_summary_path = output_dir / "full_probe_qc_summary.json"
            from split_probe_designer.application.structure_qc_contract import (
                effective_r5_structure_qc_settings,
            )
            requested_full_probe_qc_engine = str(
                effective_r5_structure_qc_settings(run_context)["engine"]
            )
            executed_full_probe_qc_engines = (
                [] if requested_full_probe_qc_engine == "none" else [requested_full_probe_qc_engine]
            )
            history_db_path = run_context["history_db_path"]
            asset_db_path = str(run_context.get("asset_db_path", ""))
            full_probe_qc_engine_results = ([{
                "engine": "none", "status": "SKIPPED", "saved_row_count": 0,
                "error_count": 0,
                "message": "R5 Structure QC, MFE calculation, rejection, and reselection were skipped.",
            }] if requested_full_probe_qc_engine == "none" else [{
                "engine":requested_full_probe_qc_engine, "status":"saved_to_history_db",
                "saved_row_count":saved_full_probe_stub_rows, "error_count":0,
                "message":"R5 candidate-local eligibility QC with uncapped reselection"
            }])
        else:
            _insert_display_candidate_subset_rows(conn, subset_table_rows)
            _insert_candidate_score_rows(conn, scored_candidate_rows)  # [P313]
            _record_candidate_trace_provenance(
                conn,
                run_id=run_id,
                candidate_eval_rows=candidate_eval_rows,
                subset_table_rows=subset_table_rows,
                design_defaults=design_defaults,
            )
            conn.commit()
            _write_json(output_dir / "display_candidate_subset_summary.json", subset_candidate_summary)
            emit(
                f"[design-run][timing] subset_qc_pipeline done "
                f"subset_candidate_count={subset_candidate_summary.get('subset_candidate_count', 0)} "
                f"subset_target_count={subset_candidate_summary.get('subset_target_count', 0)}"
            )

            # [P0060b-r5b-2] begin
            full_probe_qc_summary_path = output_dir / "full_probe_qc_summary.json"

            requested_full_probe_qc_engine, executed_full_probe_qc_engines = (
                _resolve_requested_full_probe_qc_engines(run_context)
            )

            history_db_path = ""
            for key in (
                "history_db_path",
                "history_db",
                "history_db_file",
                "history_store_db_path",
            ):
                value = str(run_context.get(key, "") or "").strip()
                if value:
                    history_db_path = value
                    break

            asset_db_path = str(run_context.get("asset_db_path", "") or "").strip()

            saved_full_probe_stub_rows = 0
            full_probe_qc_engine_results = []

            if executed_full_probe_qc_engines and history_db_path:
                import hashlib
                from split_probe_designer.db.history_db import (
                    delete_full_probe_single_structure_qc,
                    upsert_full_probe_single_structure_qc,
                )

                score_cfg = _score_contract_config(run_context)  # [P313]
                structure_score_reference = float(score_cfg["structure_score_reference"])  # [P314-5]

                for engine_name in executed_full_probe_qc_engines:
                    delete_full_probe_single_structure_qc(
                        history_db_path,
                        run_id=run_id,
                        engine=engine_name,
                    )

                    engine_saved_rows = 0
                    engine_errors = []
                    for row in subset_candidate_rows:
                        target_id = str(row.get("target_id", "") or "").strip()
                        candidate_id = str(row.get("candidate_id", "") or "").strip()
                        score_before = float(row.get("primer3_penalty", 0.0) or 0.0)
                        # [P314D] Track expected vs. succeeded strand outcomes
                        # explicitly so a partial/total failure can never be
                        # silently reinterpreted as "structure not requested".
                        strand_score_raws: list[float] = []
                        strand_any_failure = False

                        strand_rows = [
                            ("P1", str(row.get("left_augmented_seq", "") or "").strip()),
                            ("P2", str(row.get("right_augmented_seq", "") or "").strip()),
                        ]
                        expected_strand_count = sum(1 for _name, seq in strand_rows if seq)
                        for strand_name, probe_seq_full in strand_rows:
                            if not probe_seq_full:
                                continue

                            from split_probe_designer.full_probe_qc.adapter_dispatch import (
                                evaluate_full_probe_single_structure,
                            )

                            probe_id = f"{candidate_id}::{strand_name}"
                            probe_seq_full_sha256 = hashlib.sha256(
                                probe_seq_full.encode("utf-8")
                            ).hexdigest()

                            try:
                                single_result = evaluate_full_probe_single_structure(
                                    engine=engine_name,
                                    probe_id=probe_id,
                                    probe_seq_full=probe_seq_full,
                                    work_dir=output_dir / "tmp" / "full_probe_qc",
                                    config={
                                        "asset_db_path": str(asset_db_path),
                                        # [P313] previously hardcoded inside the adapter
                                        # and unreachable from run_context; now sourced
                                        # from design_defaults_snapshot.scoring.
                                        "single_warn_threshold": float(score_cfg["structure_alert_threshold"]),
                                        "single_reject_threshold": structure_score_reference,
                                    },
                                )
                                score_after = score_before + float(single_result["penalty"])
                                _require_finite_scores(
                                    structure_raw=float(single_result['score_raw']),
                                    structure_penalty=float(single_result['penalty']),
                                    score_before=score_before, score_after=score_after)
                                alert_level = str(single_result["alert_level"])
                                strand_score_raws.append(float(single_result["score_raw"]))
                                upsert_full_probe_single_structure_qc(
                                    history_db_path,
                                    run_id=run_id,
                                    probe_id=probe_id,
                                    engine=engine_name,
                                    target_id=target_id,
                                    probe_seq_full_sha256=probe_seq_full_sha256,
                                    self_structure_score_raw=float(single_result["score_raw"]),
                                    self_structure_penalty=float(single_result["penalty"]),
                                    self_structure_alert_level=alert_level,
                                    self_structure_summary=str(single_result["summary"]),
                                    score_before_self_structure=score_before,
                                    score_after_self_structure=score_after,
                                    mfe_kcal_mol=single_result.get("mfe_kcal_mol"),
                                    structure_dot_bracket=str(single_result.get("structure_dot_bracket", "") or ""),
                                    paired_count=int(single_result.get("paired_count", 0) or 0),
                                    unpaired_count=int(single_result.get("unpaired_count", 0) or 0),
                                    paired_fraction=single_result.get("paired_fraction"),
                                    max_stem_bp=int(single_result.get("max_stem_bp", 0) or 0),
                                    max_loop_nt=int(single_result.get("max_loop_nt", 0) or 0),
                                    is_rejected_by_self_structure=(alert_level in {"fail", "reject", "error"}),
                                    detail_json=dict(single_result["detail_json"]),
                                )
                                engine_saved_rows += 1
                                saved_full_probe_stub_rows += 1
                            except ScientificScoreError:
                                raise
                            except Exception as exc:
                                strand_any_failure = True
                                engine_errors.append(f"{probe_id}: {exc}")
                                emit(
                                    f"[design-run][full-probe-qc] engine={engine_name} probe_id={probe_id} failed: {exc}"
                                )

                        # [P314B/P314D] Stage-2: fold structure quality into a
                        # separate structure_adjusted_score now that it's known,
                        # without altering which candidates were selected into
                        # the subset or their rank_index (that was already
                        # decided using only Tm+Primer3+Repeat -- see
                        # _select_qc_candidate_subset's docstring). Three
                        # distinct, explicit outcomes -- never a silent
                        # fallback:
                        if expected_strand_count == 0:
                            # Nothing to evaluate for this candidate (e.g. no
                            # augmented sequence); leave the row's inserted
                            # default of structure_status="not_requested" alone.
                            pass
                        elif strand_any_failure or len(strand_score_raws) < expected_strand_count:
                            # [P314D] requested but failed: explicit engine_failed
                            # state, structure_adjusted_score stays NULL. This
                            # must NOT be computed as a Tm+Primer3+Repeat-only
                            # score under the "structure_adjusted" name -- that
                            # would misrepresent a failure as a real result.
                            emit(
                                f"[design-run][full-probe-qc][P314D] candidate={candidate_id} "
                                f"engine={engine_name} structure_status=engine_failed "
                                f"({len(strand_score_raws)}/{expected_strand_count} strands succeeded)"
                            )
                            _update_candidate_score_structure_result(
                                conn,
                                candidate_id=candidate_id,
                                structure_status="engine_failed",
                            )
                        else:
                            structure_quality = _structure_component_quality(
                                round(sum(strand_score_raws) / len(strand_score_raws), 4),
                                reject_threshold=structure_score_reference,
                            )
                            component_qualities = {
                                "tm": row.get("tm_component_score"),
                                "primer3": row.get("primer3_component_score"),
                                "repeat": row.get("repeat_component_score"),
                                "structure": structure_quality,
                            }
                            component_weights = {
                                "tm": float(score_cfg["tm_quality_weight"]),
                                "primer3": float(score_cfg["primer3_quality_weight"]),
                                "repeat": float(score_cfg["repeat_quality_weight"]),
                                "structure": float(score_cfg["structure_quality_weight"]),
                            }
                            _still_eligible, structure_adjusted_score, active_weights = _weighted_final_score(
                                component_qualities,
                                component_weights,
                                mandatory_components=("tm", "primer3", "repeat"),
                            )
                            _update_candidate_score_structure_result(
                                conn,
                                candidate_id=candidate_id,
                                structure_status="completed",
                                structure_component_score=structure_quality,
                                structure_adjusted_score=structure_adjusted_score,
                                component_weights_json=json.dumps(active_weights, sort_keys=True),
                            )

                    if engine_errors and engine_saved_rows == 0:
                        engine_status = "engine_failed"
                        engine_message = (
                            f"{engine_name} single-structure QC failed before any rows were saved."
                        )
                    elif engine_errors:
                        engine_status = "partial_save"
                        engine_message = (
                            f"{engine_name} single-structure QC saved some rows with errors."
                        )
                    else:
                        engine_status = "saved_to_history_db"
                        engine_message = (
                            f"{engine_name} single-structure QC rows were saved to history_db."
                        )

                    full_probe_qc_engine_results.append(
                        {
                            "engine": engine_name,
                            "status": engine_status,
                            "saved_row_count": engine_saved_rows,
                            "error_count": len(engine_errors),
                            "message": engine_message,
                            "errors": engine_errors[:20],
                        }
                    )
            elif executed_full_probe_qc_engines:
                for engine_name in executed_full_probe_qc_engines:
                    full_probe_qc_engine_results.append(
                        {
                            "engine": engine_name,
                            "status": "history_db_path_missing",
                            "saved_row_count": 0,
                            "error_count": 0,
                            "message": "history_db_path was missing; single-structure QC results were not saved.",
                        }
                    )
                # [P317-2] A requested engine that never ran because
                # history_db_path was missing/invalid is a runtime/configuration
                # failure, not a per-candidate biological outcome -- it must not
                # be left indistinguishable from "structure QC was never
                # requested" (candidate_score rows are inserted with
                # structure_status="not_requested" by default). Mark every
                # selected-subset candidate explicitly as engine_failed with a
                # machine-readable reason. selection_score/rank_index/subset
                # membership are untouched -- only structure_status(_reason)/
                # structure_component_score/structure_adjusted_score are
                # updated, via the same helper the normal per-candidate
                # engine_failed path uses.
                emit(
                    "[design-run][full-probe-qc][P317-2] full_probe_qc_engine requested "
                    f"({','.join(executed_full_probe_qc_engines)}) but history_db_path is "
                    "missing/invalid -- recording structure_status=engine_failed "
                    "(reason=history_db_unavailable) for the selected subset instead of "
                    "leaving it as not_requested."
                )
                for row in subset_candidate_rows:
                    candidate_id = str(row.get("candidate_id", "") or "").strip()
                    if not candidate_id:
                        continue
                    _update_candidate_score_structure_result(
                        conn,
                        candidate_id=candidate_id,
                        structure_status="engine_failed",
                        structure_status_reason="history_db_unavailable",
                    )

        conn.commit()  # [P313] persist stage-2 candidate_score structure-component updates

        if not executed_full_probe_qc_engines:
            full_probe_qc_status = "skipped"
            full_probe_qc_message = "Full-probe QC was skipped because engine mode='none'."
        elif not history_db_path:
            full_probe_qc_status = "history_db_path_missing"
            full_probe_qc_message = "Full-probe QC engines were requested, but history_db_path was missing."
        elif structure_aware:
            full_probe_qc_status = "completed_single_structure_qc"
            full_probe_qc_message = "R5 converged; zero final pairs is a legitimate completed outcome."
        elif saved_full_probe_stub_rows > 0:
            full_probe_qc_status = "completed_single_structure_qc"
            full_probe_qc_message = "Full-probe single-structure QC rows were saved to history_db."
        else:
            full_probe_qc_status = "engine_failed"
            full_probe_qc_message = "Full-probe single-structure QC did not save any rows."

        full_probe_qc_summary = {
            "requested_engine_mode": requested_full_probe_qc_engine,
            "executed_engines": executed_full_probe_qc_engines,
            "engine_results": full_probe_qc_engine_results,
            "saved_row_count": saved_full_probe_stub_rows,
            "saved_stub_row_count": saved_full_probe_stub_rows,
            "history_db_path": history_db_path,
            "asset_db_path": asset_db_path,
            "status": full_probe_qc_status,
            "message": full_probe_qc_message,
        }
        _write_json(full_probe_qc_summary_path, full_probe_qc_summary)
        emit(f"[design-run] full_probe_qc_engine_mode={requested_full_probe_qc_engine}")
        emit(
            "[design-run] full_probe_qc_executed_engines="
            + (",".join(executed_full_probe_qc_engines) if executed_full_probe_qc_engines else "none")
        )
        emit(f"[design-run] full_probe_qc_saved_stub_row_count={saved_full_probe_stub_rows}")
        # [P0060b-r5b-2] end
        result_payload = {
            "run_id": run_id,
            "status": "completed",
            "completed_at_utc": _utc_now(),
            "message": "P0060 split-probe candidate search and single-structure QC stage completed.",
            "query_sequence_count": int(candidate_summary.get("query_sequence_count", 0) or 0),
            "probe_sequence_orientation": "antisense_to_input_target",
            "candidate_summary": candidate_summary,
            "half_blast_screen_summary": half_blast_screen_summary,
            "candidate_eval_summary": candidate_eval_summary,
            "candidate_primer3_summary": candidate_primer3_summary,
            "preblast_tm_first_summary": preblast_tm_first_summary,
            "tm_filter_summary": tm_filter_summary,
            "display_candidate_subset_summary": subset_candidate_summary,
            "full_probe_qc_engine_mode": requested_full_probe_qc_engine,
            "full_probe_qc_executed_engines": executed_full_probe_qc_engines,
            "full_probe_qc_summary": full_probe_qc_summary,
            **_completed_run_outcome(
                selected_count=int(subset_candidate_summary.get("subset_candidate_count", 0) or 0),
                requested_structure_engine=requested_full_probe_qc_engine,
                full_probe_qc_status=full_probe_qc_status,
            ),
            "design_defaults_snapshot": design_defaults,
            "bowtie2": {
                "executable": bowtie2_executable,
                "index_prefix": bowtie2_index_prefix,
                "search_defaults_snapshot": bowtie2_defaults,
                "aligned_target_count": int(bowtie2_hit_summary["aligned_target_count"]),
                "total_hits": int(bowtie2_hit_summary["total_hits"]),
                "target_hit_counts": bowtie2_hit_summary["target_hit_counts"],
                **tile_bowtie_screen_summary,
            },
            "blast_screening": {
                "executable": blastn_executable,
                "db_prefix": blast_db_prefix,
                "search_defaults_snapshot": blast_defaults,
                **half_blast_screen_summary,
            },
            "artifacts": [
                "run_context.json",
                "run_db.sqlite3",
                "worker_status.json",
                "worker_phase.json",
                "worker_stdout.log",
                "result_stub.json",
            ],
        }
        _retain_raw_search_evidence(conn, run_id=run_id, output_dir=output_dir)
        cleanup_summary = _cleanup_success_intermediates(output_dir)
        removed_artifacts = set(cleanup_summary["removed_intermediate_artifacts"])
        _reconcile_retained_evidence(conn, output_dir, removed_artifacts)
        result_payload["cleanup_policy"] = "successful_run_remove_intermediates_keep_sql"
        result_payload.update(cleanup_summary)
        atomic_json(result_stub_path, result_payload)
        _record_file_manifest(
            conn, run_id=run_id, output_dir=output_dir,
            artifact_role="result_stub", path=result_stub_path,
        )
        conn.commit()

        emit(f"[design-run] removed_intermediate_count={len(cleanup_summary['removed_intermediate_artifacts'])}")
        emit(f"[design-run] retained_artifact_count={len(cleanup_summary['retained_artifacts'])}")
        emit(f"[design-run] tile_group_count={tile_bowtie_screen_summary['tile_group_count']}")
        emit(f"[design-run] tile_pass_count={tile_bowtie_screen_summary['tile_pass_count']}")
        emit(f"[design-run] tile_reject_count={tile_bowtie_screen_summary['tile_reject_count']}")
        emit(f"[design-run] half_group_count={half_blast_screen_summary['half_group_count']}")
        emit(f"[design-run] directly_assessed_query_count={half_blast_screen_summary['query_count']}")
        emit(f"[design-run] candidate_eval_count={len(candidate_eval_rows)}")
        emit(f"[design-run] primer3_evaluated_count={candidate_primer3_summary['evaluated_count']}")
        emit(f"[design-run] {run_id} split-probe candidate search completed")
        write_phase(
            "completed",
            "P0054 split-probe candidate + Primer3 search completed.",
            status="completed",
            extra={
                "candidate_eval_count": len(candidate_eval_rows),
                "primer3_evaluated_count": int(candidate_primer3_summary["evaluated_count"]),
                "removed_intermediate_count": len(cleanup_summary["removed_intermediate_artifacts"]),
            },
        )
        return 0

    except Exception as exc:  # noqa: BLE001
        trace_text = traceback.format_exc()
        if conn is not None:
            # Finalization commits its own manifest records, never failed stage writes.
            conn.rollback()
        identity_path = output_dir / "run_identity.json"
        if identity_path.exists():
            identity = json.loads(identity_path.read_text())
            identity["failure"] = {"stage": current_phase, "status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}
            atomic_json(identity_path, identity)
        if conn is not None and run_context.get("design_defaults_snapshot", {}).get("scientific_selection_mode") == "structure_aware_uncapped_v1":
            conn.rollback()
            conn.execute("DELETE FROM display_candidate_subset")
            if conn.execute("SELECT count(*) FROM sqlite_master WHERE name='r5_selection_contract'").fetchone()[0]:
                conn.execute("UPDATE r5_selection_contract SET completed=0")
            conn.commit()
        emit(f"[design-run] failed: {type(exc).__name__}: {exc}")
        _write_text(error_traceback_path, trace_text)
        write_phase(
            "failed",
            f"{type(exc).__name__}: {exc}",
            status="failed",
            extra={"traceback_path": str(error_traceback_path)},
        )
        # [P0060b-r5b-1] begin
        try:
            requested_full_probe_qc_engine, executed_full_probe_qc_engines = (
                _resolve_requested_full_probe_qc_engines(run_context)
            )
        except Exception:
            requested_full_probe_qc_engine = str(
                run_context.get("full_probe_qc_engine", "none") or "none"
            ).strip().lower()
            executed_full_probe_qc_engines = []
        # [P0060b-r5b-1] end
        result_payload = {
            "run_id": run_id,
            "status": "failed",
            "completed_at_utc": _utc_now(),
            "message": f"{type(exc).__name__}: {exc}",
            "full_probe_qc_engine_mode": requested_full_probe_qc_engine,
            "full_probe_qc_executed_engines": executed_full_probe_qc_engines,
            "full_probe_qc_summary": {
                "requested_engine_mode": requested_full_probe_qc_engine,
                "executed_engines": executed_full_probe_qc_engines,
                "status": "failed_before_engine_adapter" if executed_full_probe_qc_engines else "skipped",
                "message": f"{type(exc).__name__}: {exc}",
            },
            "traceback_file": "worker_error_traceback.txt",
            "artifacts": [
                "run_context.json",
                "run_db.sqlite3",
                "targets.tsv",
                "targets.fasta",
                "setup_preview.txt",
                "worker_status.json",
                "worker_phase.json",
                "worker_stdout.log",
                "worker_error_traceback.txt",
            ],
        }
        _write_json(bowtie2_summary_path, result_payload)
        _write_json(blast_summary_path, result_payload)
        _write_json(result_stub_path, result_payload)
        return 1
    finally:
        try:
            try:
                TOOL_CAPTURE_ROOT.reset(capture_token)
                _finalize_capture_metadata(output_dir, run_context, current_phase, removed_artifacts)
                if conn is not None:
                    _retain_raw_search_evidence(conn, run_id=run_id, output_dir=output_dir)
                    if (output_dir / "blast_locus_decisions.json").exists():
                        _record_file_manifest(
                            conn, run_id=run_id, output_dir=output_dir,
                            artifact_role="blast_locus_decisions", path=output_dir / "blast_locus_decisions.json",
                        )
                    _reconcile_retained_evidence(conn, output_dir, removed_artifacts)
                    if current_phase == "completed" and run_context and candidate_eval_rows:
                        execution_contract_path = _write_execution_contract(
                            output_dir,
                            run_id=run_id,
                            run_context=run_context,
                            candidate_eval_rows=candidate_eval_rows,
                        )
                        _record_file_manifest(
                            conn, run_id=run_id, output_dir=output_dir,
                            artifact_role="execution_contract", path=execution_contract_path,
                            storage_class="verification_contract", retention_policy="required",
                        )
                    _checkpoint_run_db(conn)
            finally:
                if conn is not None:
                    primary_error = sys.exc_info()[1]
                    try:
                        conn.close()
                    except BaseException as close_error:
                        if primary_error is not None:
                            raise primary_error from close_error
                        raise
            finalize_run(output_dir, run_id=run_id, status=current_phase)
        except BaseException as exc:
            try:
                begin_finalization(output_dir)
                write_phase('failed', f'Provenance finalization failed: {exc}', status='failed')
                identity_path = output_dir / 'run_identity.json'
                identity = json.loads(identity_path.read_text())
                identity.update(run_status='failed', failure=f'Provenance finalization failed: {exc}')
                atomic_json(identity_path, identity)
                _write_text(error_traceback_path, traceback.format_exc())
                _write_json(result_stub_path, {'run_id': run_id, 'status': 'failed', 'message': str(exc)})
            except BaseException as diagnostic_error:
                # Keep the primary failure (including its close-error chain)
                # visible even when the failure-reporting storage is unusable.
                traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
                raise exc from diagnostic_error
            raise


if __name__ == "__main__":
    raise SystemExit(main())
