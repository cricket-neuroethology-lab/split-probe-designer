from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import time
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import traceback


# [P0042] begin
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_run_context(output_dir: Path) -> dict:
    run_context_path = output_dir / "run_context.json"
    if run_context_path.exists():
        return json.loads(run_context_path.read_text(encoding="utf-8"))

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

    try:
        executed_engines = resolve_full_probe_qc_engines(requested_engine)
        normalized_engine = requested_engine
    except Exception:
        normalized_engine = "none"
        executed_engines = []
    return normalized_engine, list(executed_engines)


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
    try:
        conn.commit()
    except Exception:
        pass
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass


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
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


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


def _cigar_query_consumed(cigar: str) -> int:
    total = 0
    for length_text, op in re.findall(r"(\d+)([MIDNSHP=X])", str(cigar)):
        length = int(length_text)
        if op in {"M", "I", "S", "=", "X"}:
            total += length
    return total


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
            aggregate_hit_count INTEGER NOT NULL,
            min_mismatch_count INTEGER,
            off_target_risk_flag INTEGER NOT NULL,
            rank_score REAL NOT NULL,
            rank_order INTEGER NOT NULL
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

        CREATE INDEX IF NOT EXISTS idx_search_hit_raw_candidate_id
            ON search_hit_raw(candidate_id);

        CREATE INDEX IF NOT EXISTS idx_search_hit_raw_tool
            ON search_hit_raw(tool);
        """
    )
    return conn


def _seed_run_db_candidates(
    conn: sqlite3.Connection,
    *,
    anchor_rows: list[dict[str, object]],
    child_rows: list[dict[str, object]],
) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO anchor_group (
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
        INSERT OR REPLACE INTO child_candidate (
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


def _insert_search_hit_records(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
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



def _build_candidate_eval_rows(
    *,
    child_rows: list[dict[str, object]],
    tile_screen_rows: list[dict[str, object]],
    half_screen_rows: list[dict[str, object]],
) -> list[dict[str, object]]:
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

        if screening_eligible == 1 and tile_screen is not None:
            screening_complete = int(tile_screen_pass == 0 or (left_screen is not None and right_screen is not None))
        else:
            screening_complete = 0

        if left_screen is None:
            left_safe_max_len = 0
            left_shortest_hit_count = -1
            left_longest_hit_count = -1
            left_screen_pass = 0
        else:
            left_safe_max_len = int(left_screen["safe_max_len_nt"])
            left_shortest_hit_count = int(left_screen["shortest_hit_count"])
            left_longest_hit_count = int(left_screen["longest_hit_count"])
            left_screen_pass = int(int(child["left_len_nt"]) <= left_safe_max_len)

        if right_screen is None:
            right_safe_max_len = 0
            right_shortest_hit_count = -1
            right_longest_hit_count = -1
            right_screen_pass = 0
        else:
            right_safe_max_len = int(right_screen["safe_max_len_nt"])
            right_shortest_hit_count = int(right_screen["shortest_hit_count"])
            right_longest_hit_count = int(right_screen["longest_hit_count"])
            right_screen_pass = int(int(child["right_len_nt"]) <= right_safe_max_len)

        blast_screen_pass = int(
            screening_complete == 1
            and tile_screen_pass == 1
            and left_screen_pass == 1
            and right_screen_pass == 1
        )

        min_mismatch_count = None

        if screening_complete == 1:
            aggregate_hit_count = max(tile_hit_count, 0) + (0 if blast_screen_pass == 1 else 1)
            off_target_risk_flag = 1 if (tile_screen_pass == 0 or blast_screen_pass == 0) else 0
        else:
            aggregate_hit_count = max(tile_hit_count, 0)
            off_target_risk_flag = 0

        # [P313I] rank_score/rank_order below are legacy/informational only --
        # confirmed by audit (docs/phase1_audit_P313A_P313B.md) to never be
        # read by results_tab.py or anything else; the weighted_score_v1
        # contract (candidate_score table, see _select_qc_candidate_subset)
        # is the actual ranking source of truth. Left computed and stored
        # as-is (not dropped) for backward-compatible reads of historical
        # candidate_eval rows written before this change.
        rank_score = 1000.0
        if int(child["pass_cheap"]) == 0:
            rank_score -= 200.0
        if int(child["pass_pair"]) == 0:
            rank_score -= 400.0
        if screening_eligible == 1:
            rank_score -= float(max(tile_hit_count, 0)) * 10.0
        if screening_eligible == 1 and tile_screen_pass == 0:
            rank_score -= 250.0
        if screening_complete == 1 and blast_screen_pass == 0:
            rank_score -= 150.0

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
                "aggregate_hit_count": aggregate_hit_count,
                "min_mismatch_count": min_mismatch_count,
                "off_target_risk_flag": off_target_risk_flag,
                "rank_score": rank_score,
                "rank_order": 0,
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
            -float(row["rank_score"]),
            str(row["candidate_id"]),
        )
    )
    for idx, row in enumerate(eval_rows, start=1):
        row["rank_order"] = idx
    return eval_rows


def _insert_candidate_eval_rows(conn: sqlite3.Connection, eval_rows: list[dict[str, object]]) -> None:
    conn.executemany(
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
            aggregate_hit_count,
            min_mismatch_count,
            off_target_risk_flag,
            rank_score,
            rank_order
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                row["aggregate_hit_count"],
                row["min_mismatch_count"],
                row["off_target_risk_flag"],
                row["rank_score"],
                row["rank_order"],
            )
            for row in eval_rows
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
                "aggregate_hit_count",
                "min_mismatch_count",
                "off_target_risk_flag",
                "rank_score",
                "rank_order",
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
                    row["aggregate_hit_count"],
                    row["min_mismatch_count"],
                    row["off_target_risk_flag"],
                    row["rank_score"],
                    row["rank_order"],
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
        completed = subprocess.run(
            [primer3_executable],
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"primer3_core failed with returncode={completed.returncode}: {str(completed.stderr or '').strip()}"
            )
        for record in _parse_primer3_records(completed.stdout):
            record_id = str(record.get("SEQUENCE_ID") or "").strip()
            if record_id:
                results[record_id] = record
    return results


def _build_primer3_check_record(record_id: str, left_seq: str, right_seq: str) -> dict[str, str]:
    template = f"{left_seq}{'A' * 8}{_reverse_complement(right_seq)}"
    return {
        "SEQUENCE_ID": record_id,
        "SEQUENCE_TEMPLATE": template,
        "SEQUENCE_PRIMER": str(left_seq),
        "SEQUENCE_PRIMER_REVCOMP": str(right_seq),
        "PRIMER_TASK": "check_primers",
        "PRIMER_EXPLAIN_FLAG": "1",
        "PRIMER_THERMODYNAMIC_OLIGO_ALIGNMENT": "1",
        "PRIMER_THERMODYNAMIC_TEMPLATE_ALIGNMENT": "0",
    }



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
            "eval_status": "skipped_screen_fail",
            "eval_message": "Skipped Primer3 because candidate failed blast_screen_pass.",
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


def _insert_candidate_primer3_rows(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO candidate_primer3_eval (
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
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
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
            for row in rows
        ],
    )


def _insert_display_candidate_subset_rows(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO display_candidate_subset (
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
def _insert_candidate_score_rows(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO candidate_score (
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
    of "completed" or "engine_failed" (callers never call this for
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
    if component_weights_json is not None:
        conn.execute(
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
        conn.execute(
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
# [P313/P314] end



def _primer3_cfg_from_run_context(run_context: dict[str, object]) -> dict[str, float | None]:
    design_defaults_snapshot = dict((run_context or {}).get("design_defaults_snapshot") or {})
    primer3_cfg = dict(design_defaults_snapshot.get("primer3") or {})
    return {
        "tm_min": _to_float_or_none(primer3_cfg.get("tm_min")),
        "tm_pref": _to_float_or_none(primer3_cfg.get("tm_pref")),
        "tm_max": _to_float_or_none(primer3_cfg.get("tm_max")),
    }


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
    return (
        str(row.get("target_id") or ""),
        str(row.get("anchor_id") or ""),
        int(row.get("gap_nt") or 0),
    )


def _tm_left_key(row: dict[str, object]) -> tuple[object, ...]:
    return (
        str(row.get("target_id") or ""),
        str(row.get("anchor_id") or ""),
        int(row.get("gap_nt") or 0),
        int(row.get("left_len_nt") or 0),
        int(row.get("left_start_1based") or 0),
        int(row.get("left_end_1based") or 0),
        str(row.get("left_seq") or ""),
    )


def _tm_right_key(row: dict[str, object]) -> tuple[object, ...]:
    return (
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
            if ends[mid] <= start:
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
    subset_limit = _resolve_subset_candidate_limit(run_context)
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

    if subset_limit > 0:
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
                "tile_sequence": f"{row['left_seq']}{'N' * gap_nt}{row['right_seq']}",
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


def _insert_tile_bowtie_screen_rows(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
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


def _insert_half_blast_screen_rows(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
    conn.executemany(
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
) -> tuple[list[dict[str, object]], dict[str, object]]:
    shortest_fasta = output_dir / "blast_short_shortest_screen.fasta"
    shortest_raw = output_dir / "blast_short_shortest_raw.tsv"
    shortest_stderr = output_dir / "blast_short_shortest_stderr.log"

    longest_fasta = output_dir / "blast_short_longest_screen.fasta"
    longest_raw = output_dir / "blast_short_longest_raw.tsv"
    longest_stderr = output_dir / "blast_short_longest_stderr.log"

    backoff_fasta = output_dir / "blast_short_backoff_screen.fasta"
    backoff_raw = output_dir / "blast_short_backoff_raw.tsv"
    backoff_stderr = output_dir / "blast_short_backoff_stderr.log"

    combined_hits_path = output_dir / "blast_short_hits.tsv"
    half_summary_path = output_dir / "half_blast_screen.tsv"

    combined_hit_rows: list[dict[str, object]] = []

    # stage 1: shortest
    shortest_records = [
        (_make_half_screen_query_id(str(row["half_group_id"]), int(row["shortest_len_nt"])),
         str(row["length_to_seq"][int(row["shortest_len_nt"])]))
        for row in half_screen_rows
    ]
    _write_fasta_records(shortest_fasta, shortest_records)
    shortest_completed = _run_blast_short(
        blastn_executable=blastn_executable,
        blast_db_prefix=blast_db_prefix,
        targets_fasta=shortest_fasta,
        out_path=shortest_raw,
        stderr_path=shortest_stderr,
        search_defaults=blast_defaults,
    )
    if shortest_completed.returncode != 0:
        raise RuntimeError(f"BLAST shortest screening failed with returncode={shortest_completed.returncode}")

    shortest_hits, _ = _parse_blast_hits_tsv(shortest_raw)
    shortest_counts = _blast_hit_count_by_query(shortest_hits)
    combined_hit_rows.extend(_build_half_screen_blast_hit_rows(hits=shortest_hits, screen_stage="shortest"))

    pending_longest: list[dict[str, object]] = []
    for row in half_screen_rows:
        query_id = _make_half_screen_query_id(str(row["half_group_id"]), int(row["shortest_len_nt"]))
        hit_count = int(shortest_counts.get(query_id, 0))
        row["shortest_hit_count"] = hit_count
        row["shortest_pass"] = 1 if hit_count <= 1 else 0
        if row["shortest_pass"] == 0:
            row["safe_max_len_nt"] = 0
            row["screening_stage"] = "shortest"
            row["screening_status"] = "reject_shortest"
            row["longest_hit_count"] = -1
            row["longest_pass"] = 0
        else:
            pending_longest.append(row)

    # stage 2: longest
    pending_backoff: list[dict[str, object]] = []
    if pending_longest:
        longest_records = [
            (_make_half_screen_query_id(str(row["half_group_id"]), int(row["longest_len_nt"])),
             str(row["length_to_seq"][int(row["longest_len_nt"])]))
            for row in pending_longest
        ]
        _write_fasta_records(longest_fasta, longest_records)
        longest_completed = _run_blast_short(
            blastn_executable=blastn_executable,
            blast_db_prefix=blast_db_prefix,
            targets_fasta=longest_fasta,
            out_path=longest_raw,
            stderr_path=longest_stderr,
            search_defaults=blast_defaults,
        )
        if longest_completed.returncode != 0:
            raise RuntimeError(f"BLAST longest screening failed with returncode={longest_completed.returncode}")

        longest_hits, _ = _parse_blast_hits_tsv(longest_raw)
        longest_counts = _blast_hit_count_by_query(longest_hits)
        combined_hit_rows.extend(_build_half_screen_blast_hit_rows(hits=longest_hits, screen_stage="longest"))

        for row in pending_longest:
            query_id = _make_half_screen_query_id(str(row["half_group_id"]), int(row["longest_len_nt"]))
            hit_count = int(longest_counts.get(query_id, 0))
            row["longest_hit_count"] = hit_count
            row["longest_pass"] = 1 if hit_count <= 1 else 0
            if row["longest_pass"] == 1:
                row["safe_max_len_nt"] = int(row["longest_len_nt"])
                row["screening_stage"] = "longest"
                row["screening_status"] = "accept_longest"
            else:
                row["screening_stage"] = "backoff"
                row["screening_status"] = "backoff_pending"
                pending_backoff.append(row)
    else:
        _write_fasta_records(longest_fasta, [])
        _write_text(longest_raw, "")
        _write_text(longest_stderr, "")

    # stage 3: backoff on failed longest only
    if pending_backoff:
        backoff_records: list[tuple[str, str]] = []
        for row in pending_backoff:
            lengths = sorted(int(k) for k in row["length_to_seq"].keys())
            query_lengths = [length for length in lengths if int(row["shortest_len_nt"]) < length < int(row["longest_len_nt"])]
            row["backoff_test_count"] = len(query_lengths)
            for length in query_lengths:
                backoff_records.append(
                    (
                        _make_half_screen_query_id(str(row["half_group_id"]), int(length)),
                        str(row["length_to_seq"][int(length)]),
                    )
                )

        _write_fasta_records(backoff_fasta, backoff_records)
        backoff_completed = _run_blast_short(
            blastn_executable=blastn_executable,
            blast_db_prefix=blast_db_prefix,
            targets_fasta=backoff_fasta,
            out_path=backoff_raw,
            stderr_path=backoff_stderr,
            search_defaults=blast_defaults,
        )
        if backoff_completed.returncode != 0:
            raise RuntimeError(f"BLAST backoff screening failed with returncode={backoff_completed.returncode}")

        backoff_hits, _ = _parse_blast_hits_tsv(backoff_raw)
        backoff_counts = _blast_hit_count_by_query(backoff_hits)
        combined_hit_rows.extend(_build_half_screen_blast_hit_rows(hits=backoff_hits, screen_stage="backoff"))

        for row in pending_backoff:
            lengths = sorted(int(k) for k in row["length_to_seq"].keys())
            safe_lengths = [int(row["shortest_len_nt"])]
            for length in lengths:
                if length <= int(row["shortest_len_nt"]):
                    continue
                if length >= int(row["longest_len_nt"]):
                    continue
                query_id = _make_half_screen_query_id(str(row["half_group_id"]), int(length))
                hit_count = int(backoff_counts.get(query_id, 0))
                if hit_count <= 1:
                    safe_lengths.append(int(length))
            row["safe_max_len_nt"] = max(safe_lengths) if safe_lengths else int(row["shortest_len_nt"])
            row["screening_status"] = "accept_backoff"
    else:
        _write_fasta_records(backoff_fasta, [])
        _write_text(backoff_raw, "")
        _write_text(backoff_stderr, "")

    _write_half_screen_blast_hits_tsv(combined_hits_path, combined_hit_rows)
    _write_half_blast_screen_tsv(half_summary_path, half_screen_rows)

    summary = {
        "half_group_count": len(half_screen_rows),
        "shortest_reject_count": sum(1 for row in half_screen_rows if row["screening_status"] == "reject_shortest"),
        "longest_accept_count": sum(1 for row in half_screen_rows if row["screening_status"] == "accept_longest"),
        "backoff_accept_count": sum(1 for row in half_screen_rows if row["screening_status"] == "accept_backoff"),
        "combined_hit_row_count": len(combined_hit_rows),
        "artifacts": [
            "blast_short_shortest_screen.fasta",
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
        ],
    }
    return half_screen_rows, combined_hit_rows, summary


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
        "gap_nt": int(raw.get("gap_nt", 2) or 2),
        "anchor_step_nt": int(raw.get("anchor_step_nt", 1) or 1),
        "half_len_min_nt": int(raw.get("half_len_min_nt", 18) or 18),
        "half_len_max_nt": int(raw.get("half_len_max_nt", 23) or 23),
        "gc_min_fraction": float(raw.get("gc_min_fraction", 0.40) or 0.40),
        "gc_max_fraction": float(raw.get("gc_max_fraction", 0.65) or 0.65),
        "max_homopolymer_nt": int(raw.get("max_homopolymer_nt", 4) or 4),
        "low_complexity_entropy_min": float(raw.get("low_complexity_entropy_min", 1.50) or 1.50),
        "repeat_motif_min_repeats_2mer": int(raw.get("repeat_motif_min_repeats_2mer", 4) or 4),
        "repeat_motif_min_repeats_3mer": int(raw.get("repeat_motif_min_repeats_3mer", 3) or 3),
        "repeat_motif_min_repeats_4mer": int(raw.get("repeat_motif_min_repeats_4mer", 3) or 3),
    }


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

    # [P314A-5] structure_score_reference replaces the confusing
    # "reject_threshold" framing: this value has never been a hard-reject
    # boundary (confirmed by audit -- is_rejected_by_self_structure is
    # write-only) and, per P314B, structure quality only ever runs on
    # already-selected candidates, so it cannot act as a selection-time
    # reject boundary even in principle. It is purely the quality-ceiling
    # used to normalize structure_component_score. The legacy
    # "structure_reject_threshold" key is still honored as a fallback so
    # old run_context.json / presets keep working.
    structure_score_reference = scoring.get("structure_score_reference")
    if structure_score_reference is None:
        structure_score_reference = scoring.get("structure_reject_threshold", 8.0)
    # [P314] end

    return {
        "tm_quality_weight": float(scoring.get("tm_quality_weight", 1.0) or 0.0),
        "primer3_quality_weight": float(scoring.get("primer3_quality_weight", 1.0) or 0.0),
        "repeat_quality_weight": float(scoring.get("repeat_quality_weight", 1.0) or 0.0),
        "structure_quality_weight": float(scoring.get("structure_quality_weight", 1.0) or 0.0),
        "primer3_penalty_reference_max": primer3_reference_max,
        "primer3_normalization_method": primer3_normalization_method,
        "primer3_reference_basis": primer3_reference_basis,
        # These match the values that were previously hardcoded inside
        # viennarna_adapter.py / rnastructure_adapter.py (_single_alert_level)
        # and never actually reachable from run_context. Now sourced from here
        # and passed through to the adapter config (see call site in main()).
        "structure_alert_threshold": float(scoring.get("structure_alert_threshold", 3.0) or 3.0),
        "structure_score_reference": float(structure_score_reference or 8.0),
    }


def _clamp01(value: float) -> float:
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
    if primer3_penalty is None or reference_max <= 0:
        return None
    return round(_clamp01(1.0 - float(primer3_penalty) / reference_max), 6)


# log2(16): the Shannon-entropy maximum for a uniform distribution over the 16
# possible dinucleotides, matching the base-2 log used by _dinucleotide_entropy.
# This is a mathematical fact, not a tuned/invented constant.
_DINUCLEOTIDE_ENTROPY_MAX_BITS = 4.0


def _repeat_arm_quality(entropy: float | None, *, entropy_min: float | None) -> float | None:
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
    for name in mandatory_components:
        if component_qualities.get(name) is None:
            return False, None, {}

    weighted_sum = 0.0
    weight_total = 0.0
    active_weights: dict[str, float] = {}
    for name, quality in component_qualities.items():
        if quality is None:
            continue
        weight = float(component_weights.get(name, 0.0) or 0.0)
        if weight <= 0.0:
            continue
        weighted_sum += weight * quality
        weight_total += weight
        active_weights[name] = weight

    if weight_total <= 0.0:
        return False, None, {}

    final_score = round(100.0 * (weighted_sum / weight_total), 4)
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


def _run_blast_short(
    *,
    blastn_executable: str,
    blast_db_prefix: str,
    targets_fasta: Path,
    out_path: Path,
    stderr_path: Path,
    search_defaults: dict[str, object],
) -> subprocess.CompletedProcess:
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
        str(
            search_defaults.get(
                "outfmt",
                "6 qseqid sseqid sstart send sstrand length pident mismatch gapopen qstart qend evalue bitscore",
            )
            or "6 qseqid sseqid sstart send sstrand length pident mismatch gapopen qstart qend evalue bitscore"
        ),
        "-dust",
        str(search_defaults.get("dust", "no") or "no"),
        "-soft_masking",
        str(search_defaults.get("soft_masking", "false") or "false"),
        "-perc_identity",
        str(search_defaults.get("perc_identity", 100) or 100),
        "-qcov_hsp_perc",
        str(search_defaults.get("qcov_hsp_perc", 100) or 100),
        "-max_hsps",
        str(search_defaults.get("max_hsps", 1) or 1),
        "-num_threads",
        str(_resolved_thread_count(search_defaults, "threads")),
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    stderr_path.write_text(completed.stderr or "", encoding="utf-8")
    return completed



def _parse_blast_hits_tsv(path: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    hits: list[dict[str, object]] = []
    target_hit_counts: Counter[str] = Counter()

    if not path.exists():
        raise FileNotFoundError(f"BLAST output is missing: {path}")

    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != 13:
                continue

            candidate_id, query_side = _split_query_id(fields[0])
            row = {
                "target_id": fields[0],
                "candidate_id": candidate_id,
                "query_side": query_side,
                "reference_name": fields[1],
                "start_1based": int(fields[2]),
                "end_1based": int(fields[3]),
                "strand": fields[4],
                "alignment_length": int(fields[5]),
                "percent_identity": float(fields[6]),
                "mismatch_count": int(fields[7]),
                "gapopen_count": int(fields[8]),
                "query_start_1based": int(fields[9]),
                "query_end_1based": int(fields[10]),
                "evalue": fields[11],
                "bitscore": float(fields[12]),
            }
            hits.append(row)
            target_hit_counts[row["target_id"]] += 1

    summary = {
        "total_hits": len(hits),
        "aligned_target_count": len(target_hit_counts),
        "target_hit_counts": dict(sorted(target_hit_counts.items())),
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

    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    stderr_path.write_text(completed.stderr or "", encoding="utf-8")
    return completed



def _parse_bowtie2_sam(sam_path: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    hits: list[dict[str, object]] = []
    target_hit_counts: Counter[str] = Counter()

    if not sam_path.exists():
        raise FileNotFoundError(f"SAM output is missing: {sam_path}")

    with sam_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line or line.startswith("@"):
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 11:
                continue

            qname = fields[0]
            flag = int(fields[1])
            rname = fields[2]
            pos_1based = int(fields[3])
            mapq = int(fields[4])
            cigar = fields[5]
            seq = fields[9] if len(fields) > 9 else ""
            query_length = len(seq) if seq != "*" else 0
            query_consumed_length = _cigar_query_consumed(cigar)
            mismatch_count = _sam_optional_nm(fields)

            if rname == "*" or (flag & 4):
                continue

            candidate_id, query_side = _split_query_id(qname)
            strand = "-" if (flag & 16) else "+"
            end_1based = pos_1based + max(query_consumed_length, 1) - 1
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
    parser = argparse.ArgumentParser(description="split-probe-designer async Design Run stub")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    run_id = str(args.run_id).strip()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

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

    try:
        write_phase("load_run_context", "Loading run context.")
        emit(f"[design-run] {run_id} loading run context")
        run_context = _load_run_context(output_dir)

        targets_fasta = output_dir / "targets.fasta"
        if not targets_fasta.exists():
            raise FileNotFoundError(f"targets.fasta is missing: {targets_fasta}")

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
        conn.commit()

        bowtie2_executable = _resolve_bowtie2_executable()
        blastn_executable = _resolve_blastn_executable()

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

        blast_screen_started_at = time.perf_counter()
        write_phase("blast_screen", "Running shortest/longest/backoff BLAST screening.")
        emit("[design-run][timing] blast_screen start")
        half_screen_rows = [
            row for row in _collect_half_screen_groups(child_rows)
            if str(row["anchor_id"]) in tile_pass_anchor_ids
        ]
        half_screen_rows, half_blast_hit_rows, half_blast_screen_summary = _representative_blast_screen(
            blastn_executable=blastn_executable,
            blast_db_prefix=blast_db_prefix,
            blast_defaults=blast_defaults,
            output_dir=output_dir,
            half_screen_rows=half_screen_rows,
        )
        _insert_half_blast_screen_rows(conn, half_screen_rows)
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
            "message": "P0049 BLAST shortest/longest/backoff screening completed.",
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
            "top_candidate_id": candidate_eval_rows[0]["candidate_id"] if candidate_eval_rows else "",
            "top_rank_score": candidate_eval_rows[0]["rank_score"] if candidate_eval_rows else None,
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
        _insert_candidate_primer3_rows(conn, candidate_primer3_rows)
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
        _insert_display_candidate_subset_rows(conn, subset_table_rows)
        _insert_candidate_score_rows(conn, scored_candidate_rows)  # [P313]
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
            "tm_filter_summary": tm_filter_summary,
            "display_candidate_subset_summary": subset_candidate_summary,
            "full_probe_qc_engine_mode": requested_full_probe_qc_engine,
            "full_probe_qc_executed_engines": executed_full_probe_qc_engines,
            "full_probe_qc_summary": full_probe_qc_summary,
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
        _write_json(result_stub_path, result_payload)

        cleanup_summary = _cleanup_success_intermediates(output_dir)
        result_payload["cleanup_policy"] = "successful_run_remove_intermediates_keep_sql"
        result_payload.update(cleanup_summary)
        _write_json(result_stub_path, result_payload)

        emit(f"[design-run] removed_intermediate_count={len(cleanup_summary['removed_intermediate_artifacts'])}")
        emit(f"[design-run] retained_artifact_count={len(cleanup_summary['retained_artifacts'])}")
        emit(f"[design-run] tile_group_count={tile_bowtie_screen_summary['tile_group_count']}")
        emit(f"[design-run] tile_pass_count={tile_bowtie_screen_summary['tile_pass_count']}")
        emit(f"[design-run] tile_reject_count={tile_bowtie_screen_summary['tile_reject_count']}")
        emit(f"[design-run] half_group_count={half_blast_screen_summary['half_group_count']}")
        emit(f"[design-run] shortest_reject_count={half_blast_screen_summary['shortest_reject_count']}")
        emit(f"[design-run] longest_accept_count={half_blast_screen_summary['longest_accept_count']}")
        emit(f"[design-run] backoff_accept_count={half_blast_screen_summary['backoff_accept_count']}")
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
        emit(f"[design-run] failed: {type(exc).__name__}: {exc}")
        _write_text(error_traceback_path, trace_text)
        write_phase(
            "failed",
            f"{type(exc).__name__}: {exc}",
            status="failed",
            extra={"traceback_path": str(error_traceback_path)},
        )
        # [P0060b-r5b-1] begin
        requested_full_probe_qc_engine, executed_full_probe_qc_engines = (
            _resolve_requested_full_probe_qc_engines(run_context)
        )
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
        if conn is not None:
            _checkpoint_run_db(conn)
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
