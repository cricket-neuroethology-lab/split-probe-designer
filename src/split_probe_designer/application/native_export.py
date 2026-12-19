"""Single GUI-independent native formatting, selection projection and recovery service.

Methods extracted from the qualified ResultsTab without a second formatter.
Scientific checks and the existing private publication journal remain authoritative.
"""
from __future__ import annotations
import hashlib,json,sqlite3,logging
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any
from split_probe_designer.db.history_db import get_run_output_dir, get_run_output_dir_readonly
from split_probe_designer.db.readonly import ReadonlyDatabaseError, readonly_database
from split_probe_designer.provenance import ProvenanceError,begin_finalization,file_identity,finalize_run,record_export,verify_run

DEFAULT_NATIVE_SETTINGS=dict(scope='all',include_rank=True,include_candidate_id=True,include_target=True,include_tile=True,include_penalty=True,include_adapter=True)

class NativeExportService:
    def __init__(self, run_id: str, history_db_path: str, run_context: dict | None = None):
        self._run_id=run_id
        self._history_db_path=str(history_db_path)
        self._run_context=dict(run_context or {})
        self._lookup_output=get_run_output_dir
        self._verify_run=verify_run
        self._verification_readonly=False
        self._independent_export=False

    @classmethod
    def for_run(cls, root: Path):
        root=Path(root).resolve()
        context=json.loads((root/'run_context.json').read_text())
        service=cls(context['run_id'],context['history_db_path'],context)
        service._verification_readonly=True
        service._lookup_output=get_run_output_dir_readonly
        try:
            mapped=service._lookup_output(service._history_db_path,run_id=service._run_id)
        except (ReadonlyDatabaseError, sqlite3.Error, OSError) as exc:
            raise ProvenanceError('History/run root binding unavailable: '+str(exc)) from exc
        if not mapped or Path(mapped).resolve()!=root:
            raise ProvenanceError('History/run root binding differs')
        return service

    @contextmanager
    def _projection_connection(self, run_db_path: Path):
        if self._verification_readonly:
            with readonly_database(run_db_path) as connection:
                yield connection
        else:
            with closing(sqlite3.connect(str(run_db_path))) as connection:
                yield connection

    def verify_saved_result(self):
        from split_probe_designer.provenance import verify_saved_result
        output=self._lookup_output(self._history_db_path,run_id=self._run_id)
        if not output: raise ProvenanceError('Missing persisted scientific run')
        return verify_saved_result(Path(output))

    def selected_rows(self) -> list[dict[str, Any]]:
        output=self._lookup_output(self._history_db_path,run_id=self._run_id)
        if not output: raise ProvenanceError('Missing persisted run')
        (self.verify_saved_result() if self._independent_export else verify_run(Path(output)))
        raw=self._read_primer3_rows(self._history_db_path,self._run_id)
        subset=self._read_display_subset_index(self._history_db_path,self._run_id)
        scores,exists=self._read_candidate_scores(self._history_db_path,self._run_id)
        return self._prepare_unified_rows(raw,subset,{},scores,exists)[0]

    def format_native(self, rows: list[dict], settings: dict | None = None) -> str:
        return self._build_fasta_export_text(rows,dict(DEFAULT_NATIVE_SETTINGS if settings is None else settings))

    def publish_native(self, destination: Path, rows: list[dict], settings: dict | None = None) -> dict:
        output=self._lookup_output(self._history_db_path,run_id=self._run_id) if self._history_db_path and self._run_id else ""
        if not output:
            raise ProvenanceError('Public native publication requires a qualified persisted run')
        proof=self.verify_saved_result() if self._independent_export else verify_run(Path(output))
        if proof.get('run_status')!='completed' or proof.get('scientific_database')!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
            raise ProvenanceError('Public native publication requires completed R5 science; historical formatting remains read-only')
        settings=dict(DEFAULT_NATIVE_SETTINGS if settings is None else settings)
        text=self.format_native(rows,settings)
        sidecar=self._write_fasta_export_provenance(Path(destination),rows,settings,text)
        return dict(status='COMPLETE_VERIFIED',native=file_identity(Path(destination)),sidecar=str(sidecar))

    def recover(self):
        return self._recover_fasta_export_publications()

    def zero_outcome(self):
        return self._verified_zero_no_export()

    def _read_primer3_rows(self, history_db_path: str, run_id: str) -> list[dict[str, Any]]:
        output_dir = self._lookup_output(history_db_path, run_id=run_id)
        if not output_dir:
            return []

        def decorate_probe_pair_sequences(record: dict[str, Any]) -> None:
            left_probe = str(record.get("left_probe_seq") or "")
            right_probe = str(record.get("right_probe_seq") or "")
            left_aug = str(record.get("left_augmented_seq") or "")
            right_aug = str(record.get("right_augmented_seq") or "")

            p1_full = left_aug or left_probe
            p2_full = right_aug or right_probe
            spacer_len = 2

            if left_probe and left_aug.startswith(left_probe):
                suffix = left_aug[len(left_probe):]
                p1_full = left_probe + (suffix[:spacer_len].lower() + suffix[spacer_len:] if len(suffix) >= spacer_len else suffix.lower())

            if right_probe and right_aug.endswith(right_probe):
                prefix = right_aug[: len(right_aug) - len(right_probe)]
                p2_full = ((prefix[:-spacer_len] + prefix[-spacer_len:].lower()) if len(prefix) >= spacer_len else prefix.lower()) + right_probe

            record["p1_display_full"] = p1_full
            record["p2_display_full"] = p2_full
            record["probe_pair_display"] = f"P1: {p1_full}\nP2: {p2_full}"

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if run_db_path.exists():
            with self._projection_connection(run_db_path) as connection:
                connection.row_factory = sqlite3.Row
                table_row = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_primer3_eval'"
                ).fetchone()
                if table_row is not None:
                    rows = connection.execute(
                        """
                        SELECT
                            e.candidate_id,
                            e.target_id,
                            t.target_name AS target_name,
                            e.pair_scope,
                            e.primer3_penalty,
                            e.eval_status,
                            e.eval_message,
                            e.screen_pass,
                            e.primer3_profile_id,
                            e.left_probe_seq,
                            e.right_probe_seq,
                            e.left_augmented_seq,
                            e.right_augmented_seq,
                            e.base_left_tm,
                            e.base_right_tm,
                            c.left_start_1based,
                            c.left_end_1based,
                            c.right_start_1based,
                            c.right_end_1based,
                            c.gap_start_1based,
                            c.gap_end_1based,
                            c.left_len_nt,
                            c.right_len_nt,
                            c.left_gc_fraction,
                            c.right_gc_fraction
                        FROM candidate_primer3_eval AS e
                        LEFT JOIN child_candidate AS c
                          ON c.candidate_id = e.candidate_id
                        LEFT JOIN target_input AS t
                          ON t.target_id = e.target_id
                        ORDER BY
                            CAST(COALESCE(e.primer3_penalty, 0) AS REAL) ASC,
                            e.candidate_id ASC
                        """
                    ).fetchall()
                    normalized: list[dict[str, Any]] = []
                    for row in rows:
                        record = dict(row)
                        record["run_id"] = run_id
                        record["source_file"] = str(run_db_path)
                        record["output_dir"] = str(output_dir)
                        decorate_probe_pair_sequences(record)
                        normalized.append(record)
                    return normalized

        return []


    def _read_candidate_scores(
        self, history_db_path: str, run_id: str
    ) -> tuple[dict[str, dict[str, Any]], bool]:
        """[P313/P314] Reads the weighted_score_v1 results computed by
        design_run_stub.py's _select_qc_candidate_subset /
        _update_candidate_score_structure_result and persisted to the
        run-specific candidate_score table. This replaces the old
        UI-side-only, never-persisted _compute_final_penalty system.

        Returns (rows_by_candidate_id, table_exists). table_exists
        distinguishes "this is a legacy (pre-P313) run with no
        candidate_score table at all" from "this is a weighted_score_v1 run
        that happens to have zero eligible candidates" -- callers must not
        conflate the two (see P314C: legacy runs must still display their
        candidates via the pre-P313 primer3_penalty ranking path, not be
        shown as having 0 candidates).
        """
        output_dir = self._lookup_output(history_db_path, run_id=run_id)
        if not output_dir:
            return {}, False

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return {}, False

        with self._projection_connection(run_db_path) as connection:
            connection.row_factory = sqlite3.Row
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_score'"
            ).fetchone()
            if exists is None:
                return {}, False

            rows = connection.execute(
                """
                SELECT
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
                    score_contract_version
                FROM candidate_score
                """
            ).fetchall()
            result: dict[str, dict[str, Any]] = {}
            for row in rows:
                candidate_id = str(row["candidate_id"] or "").strip()
                if not candidate_id:
                    continue
                record = dict(row)
                try:
                    record["component_weights"] = json.loads(record.get("component_weights_json") or "{}")
                except Exception:
                    record["component_weights"] = {}
                result[candidate_id] = record
            return result, True


    def _read_display_subset_index(self, history_db_path: str, run_id: str) -> dict[str, dict[str, Any]]:
        output_dir = self._lookup_output(history_db_path, run_id=run_id)
        if not output_dir:
            return {}

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return {}

        with self._projection_connection(run_db_path) as connection:
            connection.row_factory = sqlite3.Row
            exists = connection.execute(
                """
                SELECT 1
                FROM sqlite_master
                WHERE type='table' AND name='display_candidate_subset'
                """
            ).fetchone()
            if exists is None:
                return {}

            rows = connection.execute(
                """
                SELECT
                    candidate_id,
                    target_id,
                    rank_index,
                    tile_start_1based,
                    tile_end_1based,
                    selection_reason
                FROM display_candidate_subset
                ORDER BY
                    CAST(COALESCE(rank_index, 0) AS INTEGER) ASC,
                    candidate_id ASC
                """
            ).fetchall()
            return {
                str(row["candidate_id"] or "").strip(): dict(row)
                for row in rows
                if str(row["candidate_id"] or "").strip()
            }


    def _coerce_int(self, value: Any) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except Exception:
            return None


    def _optional_float(self, value: Any) -> float | None:
        try:
            if value is None or value == "":
                return None
            return float(value)
        except Exception:
            return None


    def _fmt_opt(self, value: float | None, digits: int = 1) -> str:
        if value is None:
            return "N/A"
        return f"{value:.{digits}f}"


    def _subset_rank_order_is_valid(
        self,
        ranked_rows: list[dict[str, Any]],
        subset_index: dict[str, dict[str, Any]],
    ) -> bool:
        """Return True only when persisted display subset ranks are a safe
        ordering source for the exact rows being displayed.

        Older runs may lack rank_index, contain duplicate/gapped rank_index
        values, or may have been manually/partially edited. In that case
        Results falls back to the historical deterministic ordering instead of
        inventing or relabeling ranks.
        """
        if not ranked_rows:
            return False

        seen: set[int] = set()
        for row in ranked_rows:
            candidate_id = str(row.get("candidate_id") or "").strip()
            subset_meta = subset_index.get(candidate_id)
            if not subset_meta:
                return False
            rank_index = self._coerce_int(subset_meta.get("rank_index"))
            if rank_index is None or rank_index <= 0 or rank_index in seen:
                return False
            seen.add(rank_index)
        return seen == set(range(1, len(ranked_rows) + 1))


    def _subset_rank_sort_key(
        self,
        row: dict[str, Any],
        subset_index: dict[str, dict[str, Any]],
    ) -> tuple[int, str]:
        candidate_id = str(row.get("candidate_id") or "").strip()
        rank_index = self._coerce_int(subset_index.get(candidate_id, {}).get("rank_index"))
        return (int(rank_index or 0), candidate_id)


    def _prepare_unified_rows(
        self,
        primer3_rows: list[dict[str, Any]],
        subset_index: dict[str, dict[str, Any]],
        qc_map: dict[str, dict[str, dict[str, Any]]],
        candidate_scores: dict[str, dict[str, Any]] | None = None,
        candidate_score_table_exists: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """[P314C] `candidate_score_table_exists=False` means this run
        predates P313 (no weighted_score_v1 data exists for it at all) --
        such runs must still show their candidates, ranked the way they
        always were (ascending primer3_penalty), with the Score column
        marked "Legacy" rather than silently returning zero rows. Past runs
        are never retroactively scored under weighted_score_v1 -- their
        original design_defaults_snapshot.scoring did not necessarily even
        contain the parameters the v1 contract needs.
        """
        candidate_scores = candidate_scores or {}
        completed_rows = [dict(row) for row in primer3_rows if str(row.get("eval_status") or "") == "completed"]

        ranked: list[dict[str, Any]] = []
        for row in completed_rows:
            left_start = self._coerce_int(row.get("left_start_1based"))
            left_end = self._coerce_int(row.get("left_end_1based"))
            right_start = self._coerce_int(row.get("right_start_1based"))
            right_end = self._coerce_int(row.get("right_end_1based"))
            starts = [v for v in (left_start, right_start) if v is not None]
            ends = [v for v in (left_end, right_end) if v is not None]
            tile_start = min(starts) if starts else None
            tile_end = max(ends) if ends else None
            row["tile_start_1based"] = tile_start
            row["tile_end_1based"] = tile_end

            # [P1A_TARGET_RANK] begin: preserve full target display name without token truncation
            target_display = str(row.get("target_name") or row.get("target_id") or "").strip()
            row["target_display"] = target_display or str(row.get("target_id") or "")
            # [P1A_TARGET_RANK] end

            left_tm = self._optional_float(row.get("base_left_tm"))
            right_tm = self._optional_float(row.get("base_right_tm"))
            left_gc = self._optional_float(row.get("left_gc_fraction"))
            right_gc = self._optional_float(row.get("right_gc_fraction"))
            left_len = self._optional_float(row.get("left_len_nt"))
            right_len = self._optional_float(row.get("right_len_nt"))

            dtm = abs(left_tm - right_tm) if left_tm is not None and right_tm is not None else None
            row["tile_display"] = (
                f"{tile_start}-{tile_end}\ndTm: {self._fmt_opt(dtm, 2)}"
                if tile_start is not None and tile_end is not None
                else f"N/A\ndTm: {self._fmt_opt(dtm, 2)}"
            )
            row["metrics_display"] = (
                f"P1: Len: {self._fmt_opt(left_len, 0)} / Tm: {self._fmt_opt(left_tm)} / GC%: {self._fmt_opt(None if left_gc is None else left_gc*100.0, 0)}\n"
                f"P2: Len: {self._fmt_opt(right_len, 0)} / Tm: {self._fmt_opt(right_tm)} / GC%: {self._fmt_opt(None if right_gc is None else right_gc*100.0, 0)}"
            )

            qc_entry = qc_map.get(str(row.get("candidate_id") or ""), {})
            def qc_line(side: str) -> str:
                rec = qc_entry.get(side, {})
                if not rec:
                    return f"{side}: N/A"
                detail = rec.get("detail_json") or {}
                mfe = rec.get("mfe_kcal_mol")
                if mfe is None:
                    mfe = detail.get("energy_kcal_mol")
                paired_fraction = rec.get("paired_fraction")
                structure = str(rec.get("structure_dot_bracket") or detail.get("structure_dot_bracket") or "")
                if paired_fraction is None and structure:
                    paired = sum(1 for ch in structure if ch in "()")
                    paired_fraction = paired / float(len(structure)) if structure else None
                stem = rec.get("max_stem_bp")
                if (stem is None or stem == 0) and structure:
                    current = 0
                    maxstem = 0
                    for ch in structure:
                        if ch in "()":
                            current += 1
                            maxstem = max(maxstem, current)
                        else:
                            current = 0
                    stem = maxstem
                return (
                    f"{side}: MFE {self._fmt_opt(self._optional_float(mfe))} / "
                    f"Paired {self._fmt_opt(None if paired_fraction is None else float(paired_fraction)*100.0, 0)}% / "
                    f"Stem {int(stem or 0)}"
                )

            row["structure_qc_display"] = f"{qc_line('P1')}\n{qc_line('P2')}" if qc_entry else ""

            candidate_id = str(row.get("candidate_id") or "").strip()
            subset_meta = subset_index.get(candidate_id)
            if subset_meta is None:
                continue

            if candidate_score_table_exists:
                # [P313/P314] New run: selection_score (design_run_stub.py's
                # weighted_score_v1, Tm+Primer3+Repeat only) is the sole
                # source of truth for Rank/default order -- it's exactly
                # what determined this candidate's subset membership.
                # structure_adjusted_score (if structure_status=="completed")
                # is supplementary only; it never reorders anything here.
                score_entry = candidate_scores.get(candidate_id)
                if score_entry is None or int(score_entry.get("eligible_for_ranking") or 0) != 1:
                    continue
                selection_score = self._optional_float(score_entry.get("selection_score"))
                if selection_score is None:
                    continue

                row["is_legacy_score"] = False
                row["selection_reason"] = str(subset_meta.get("selection_reason") or "")
                row["tile_start_1based"] = self._coerce_int(subset_meta.get("tile_start_1based")) or row.get("tile_start_1based")
                row["tile_end_1based"] = self._coerce_int(subset_meta.get("tile_end_1based")) or row.get("tile_end_1based")
                row["selection_score"] = round(selection_score, 4)
                row["structure_adjusted_score"] = self._optional_float(score_entry.get("structure_adjusted_score"))
                row["structure_status"] = str(score_entry.get("structure_status") or "not_requested")
                row["score_contract_version"] = str(score_entry.get("score_contract_version") or "")
                row["tm_component_score"] = self._optional_float(score_entry.get("tm_component_score"))
                row["primer3_component_score"] = self._optional_float(score_entry.get("primer3_component_score"))
                row["repeat_component_score"] = self._optional_float(score_entry.get("repeat_component_score"))
                row["structure_component_score"] = self._optional_float(score_entry.get("structure_component_score"))
                row["component_weights"] = dict(score_entry.get("component_weights") or {})
            else:
                # [P314C] Legacy (pre-P313) run: no candidate_score data
                # exists and none is computed retroactively (the original
                # design_defaults_snapshot.scoring for this run may not even
                # contain the parameters weighted_score_v1 needs). Fall back
                # to the pre-P313 ranking population/ordering: gated only by
                # subset_index membership, ordered by raw primer3_penalty.
                row["is_legacy_score"] = True
                row["selection_reason"] = str(subset_meta.get("selection_reason") or "")
                row["tile_start_1based"] = self._coerce_int(subset_meta.get("tile_start_1based")) or row.get("tile_start_1based")
                row["tile_end_1based"] = self._coerce_int(subset_meta.get("tile_end_1based")) or row.get("tile_end_1based")
                row["selection_score"] = None
                row["structure_adjusted_score"] = None
                row["structure_status"] = "legacy_run"
                row["score_contract_version"] = ""

            ranked.append(row)

        rank_order_source = ""
        if self._subset_rank_order_is_valid(ranked, subset_index):
            # C2-FIX: display_candidate_subset.rank_index is the persisted
            # final display/selection rank for both historical and modern
            # runs. Preserve it exactly whenever it is complete, positive,
            # and unique for the displayed row set.
            ranked.sort(key=lambda r: self._subset_rank_sort_key(r, subset_index))
            rank_order_source = "display_candidate_subset.rank_index"
        elif candidate_score_table_exists:
            # [P313/P314] Default sort contract: eligible_for_ranking is
            # already enforced by the `continue` above, so this is
            # selection_score DESC, candidate_id ASC -- identical to the
            # criteria that actually produced the subset in
            # design_run_stub.py's _select_qc_candidate_subset.
            ranked.sort(
                key=lambda r: (
                    -(float(r.get("selection_score") or 0.0)),
                    str(r.get("candidate_id") or ""),
                )
            )
            rank_order_source = "selection_score_desc_fallback"
        else:
            # [P314C] Pre-P313 behavior: ascending primer3_penalty.
            ranked.sort(
                key=lambda r: (
                    float(r.get("primer3_penalty") or 0.0),
                    str(r.get("candidate_id") or ""),
                )
            )
            rank_order_source = "legacy_primer3_penalty_fallback"

        for final_rank, row in enumerate(ranked, start=1):
            row["final_rank"] = final_rank
            row["final_rank_display"] = str(final_rank)
            if row.get("is_legacy_score"):
                row["selection_score_display"] = "Legacy"
            elif row.get("selection_score") is None:
                row["selection_score_display"] = "N/A"
            else:
                row["selection_score_display"] = self._fmt_opt(row.get("selection_score"), 2)

        return ranked, {
            "raw_count_all_statuses": len(primer3_rows),
            "raw_count": len(completed_rows),
            "group_count": len(ranked),
            "display_count": len(ranked),
            "is_legacy_run": not candidate_score_table_exists,
            "rank_order_source": rank_order_source,
        }


    def _verified_zero_no_export(self) -> dict[str, Any] | None:
        """A completed scientific zero is not an empty successful export."""
        if not self._history_db_path or not self._run_id:
            return None
        try:
            output = self._lookup_output(self._history_db_path, run_id=self._run_id)
            if not output:
                return None
            root = Path(output)
            proof = self._verify_run(root)
            if (proof.get("status") != "VERIFIED"
                    or proof.get("run_id") != self._run_id
                    or proof.get("run_status") != "completed"
                    or proof.get("retained_search_evidence") != "VERIFIED"
                    or proof.get("scientific_database") != "VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1"
                    or proof.get("annotation_integrity_scope") != "FIX2_CAPTURED_TARGET_MAPPING_AND_RECOMPUTED_ANNOTATIONS"):
                return None
            with closing(sqlite3.connect((root / "run_db.sqlite3").as_uri()
                                         + "?mode=ro&immutable=1", uri=True)) as conn:
                if conn.execute("SELECT count(*) FROM display_candidate_subset").fetchone()[0] != 0:
                    return None
            return {"status": "VERIFIED_ZERO_NO_EXPORT", "export_success": False,
                    "run_id": self._run_id, "selected_count": 0}
        except (OSError, ValueError, sqlite3.Error) as exc:
            logging.getLogger(__name__).warning("Zero outcome could not be qualified: %s", exc)
            return None


    def _write_fasta_export_provenance(self, out_file, rows, settings, fasta_text):
        from split_probe_designer.jobs.structure_selection import enabled
        output = self._lookup_output(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        stored_r5 = False
        actual_context = {}
        if output:
            context_file = Path(output) / "run_context.json"
            if context_file.is_file():
                actual_context = json.loads(context_file.read_text())
            db_file = Path(output) / "run_db.sqlite3"
            if db_file.is_file():
                with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                    stored_r5 = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name LIKE 'r5_%'").fetchone())
        if output and (stored_r5 or enabled(actual_context) or enabled(self._run_context)):
            from split_probe_designer.export._publication import _publish
            return _publish(Path(output), Path(out_file), [r["candidate_id"] for r in rows],
                            settings, fasta_text, self._register_fasta_export_provenance,
                            independent=self._independent_export)
        # Historical legacy semantics remain weaker and are not promoted to R5.
        return self._register_fasta_export_provenance(out_file, rows, settings, fasta_text)


    def _recover_fasta_export_publications(self):
        from split_probe_designer.export._publication import _recover
        output = self._lookup_output(self._history_db_path, run_id=self._run_id)
        return _recover(Path(output), self._register_fasta_export_provenance) if output else []


    def _register_fasta_export_provenance(
        self,
        out_file: Path,
        rows: list[dict[str, Any]],
        settings: dict[str, Any],
        fasta_text: str,
    ) -> Path:
        from split_probe_designer.export._publication import _verification_for_registration, _publication_fields
        output_binding = self._lookup_output(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        if output_binding and _publication_fields(Path(output_binding)):
            authoritative_context = json.loads((Path(output_binding) / "run_context.json").read_text())
            if authoritative_context != self._run_context or authoritative_context.get("run_id") != self._run_id:
                raise ProvenanceError("Export registration context differs from the owned scientific run")
        identity = file_identity(out_file)
        export_sha256 = identity["sha256"]
        if export_sha256 != hashlib.sha256(fasta_text.encode("utf-8")).hexdigest():
            raise ProvenanceError("Written FASTA differs from the selected export")
        candidate_ids = [
            str(row.get("candidate_id") or "").strip()
            for row in rows
            if str(row.get("candidate_id") or "").strip()
        ]
        unique_candidate_ids = sorted(set(candidate_ids))
        sidecar_path = out_file.with_suffix(out_file.suffix + ".provenance.json")
        payload = {
            "schema_version": "F6_EXPORT_PROVENANCE_V1",
            "export_type": "FASTA",
            "run_id": str(self._run_id or "").strip(),
            "history_db_path": str(self._history_db_path or "").strip(),
            "export_path": str(out_file),
            "export_sha256": export_sha256,
            "export_size_bytes": identity["size_bytes"],
            "source_candidate_ids": unique_candidate_ids,
            "row_count": len(rows),
            "settings": dict(settings or {}),
            "adaptor_identity": {
                "selected_adaptor_pair_id": str(self._run_context.get("selected_adaptor_pair_id") or "").strip(),
                "selected_adaptor_pair_name": str(self._run_context.get("selected_adaptor_pair_name") or "").strip(),
                "adapter_library_id": str(self._run_context.get("adapter_library_id") or "").strip(),
            },
        }
        from split_probe_designer.jobs.structure_selection import enabled
        output = self._lookup_output(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        if output:
            payload.update(_publication_fields(Path(output)))
        if enabled(self._run_context):
            payload["source_candidate_ids_in_export_order"] = candidate_ids
            from split_probe_designer.jobs.annotation_integrity import HEADER_CONTRACT, native_bytes
            payload['header_contract'] = HEADER_CONTRACT
            output_dir = self._lookup_output(self._history_db_path, run_id=self._run_id)
            if not output_dir:raise ProvenanceError('Missing qualified R5 export root')
            with closing(sqlite3.connect((Path(output_dir)/'run_db.sqlite3').as_uri()+'?mode=ro',uri=True)) as conn:
                conn.row_factory=sqlite3.Row
                _verification_for_registration(Path(output_dir))
                native_bytes(Path(output_dir),conn,out_file.read_bytes(),candidate_ids,settings,HEADER_CONTRACT)
        if enabled(self._run_context):
            self._record_fasta_export_trace(out_file, export_sha256, unique_candidate_ids, payload)
            from split_probe_designer.export._publication import _fault
            _fault("during_sidecar_publication")
            record_export(sidecar_path, payload)
        else:
            record_export(sidecar_path, payload)
            self._record_fasta_export_trace(out_file, export_sha256, unique_candidate_ids, payload)
        return sidecar_path


    def _record_fasta_export_trace(
        self,
        out_file: Path,
        export_sha256: str,
        candidate_ids: list[str],
        payload: dict[str, Any],
    ) -> None:
        from split_probe_designer.export._publication import _verification_for_registration
        if not self._history_db_path or not self._run_id:
            return
        output_dir = self._lookup_output(self._history_db_path, run_id=self._run_id)
        if not output_dir:
            return
        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return
        with closing(sqlite3.connect(str(run_db_path))) as conn:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provenance_export_trace'"
            ).fetchone()
            if not table_exists:
                return
            verification = _verification_for_registration(Path(output_dir))
            has_manifest = verification["status"] == "VERIFIED"
            from split_probe_designer.jobs.annotation_integrity import native_bytes
            from split_probe_designer.jobs.structure_selection import enabled
            if enabled(self._run_context):
                conn.row_factory=sqlite3.Row
                native_bytes(Path(output_dir),conn,out_file.read_bytes(),payload['source_candidate_ids_in_export_order'],payload['settings'],payload.get('header_contract'))
            from split_probe_designer.jobs.structure_selection import enabled, archive_native_export
            archive_path=Path(output_dir)/('r5_native_export_'+export_sha256+'.fa')
            archive_existed=archive_path.exists()
            conn.execute('SAVEPOINT r5_export_archive')
            try:
                from split_probe_designer.export._publication import _fault
                _fault("during_db_registration")
                if enabled(self._run_context):
                    archive_native_export(Path(output_dir), conn, out_file, payload)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO provenance_export_trace (
                        run_id,
                        export_id,
                        export_type,
                        export_path,
                        export_sha256,
                        source_candidate_ids_json,
                        transform_contract_version,
                        adaptor_identity_json,
                        plate_manifest_sha256,
                        created_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                    """,
                    (
                        self._run_id,
                        str(out_file),
                        "FASTA",
                        str(out_file),
                        export_sha256,
                        json.dumps(candidate_ids, sort_keys=True),
                        str(payload.get("schema_version") or "F6_EXPORT_PROVENANCE_V1") +
                        ("/R5PUB:" + payload["publication_id"] if payload.get("publication_id") else ""),
                        json.dumps(payload.get("adaptor_identity") or {}, sort_keys=True),
                        "",
                    ),
                )
                conn.execute('RELEASE r5_export_archive')
            except Exception as export_error:
                conn.execute('ROLLBACK TO r5_export_archive')
                conn.execute('RELEASE r5_export_archive')
                conn.rollback()
                conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                if enabled(self._run_context) and not archive_existed:archive_path.unlink(missing_ok=True)
                conn.close()
                # Rollback can change SQLite bytes despite identical logical data.
                # Capture a failed export attempt, then rebind the still-valid run;
                # no export trace, archive or successful sidecar is retained.
                from split_probe_designer.provenance import atomic_json
                atomic_json(Path(output_dir)/('failed_export_'+export_sha256+'.json'),
                    dict(status='FAILED_EXPORT_ROLLED_BACK',run_id=self._run_id,
                         export_sha256=export_sha256,reason=str(export_error)))
                if has_manifest:finalize_run(Path(output_dir),run_id=self._run_id,status=verification['run_status'])
                raise
            conn.commit()
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise RuntimeError("Export provenance checkpoint is busy")
        if has_manifest:
            begin_finalization(Path(output_dir))
            from split_probe_designer.export._publication import _fault
            _fault("during_manifest_publication")
            finalize_run(Path(output_dir), run_id=self._run_id, status=verification["run_status"])


    def _export_header_target_name(self, row: dict[str, Any], settings: dict[str, Any]) -> str:
        if bool(settings.get("use_normalized_target_name")):
            normalized = str(settings.get("normalized_target_name") or "").strip()
            if normalized:
                prefix = str(settings.get("prefix") or "").strip()
                return f"{prefix}{normalized}" if prefix else normalized

        target_name = str(
            row.get("target_display")
            or row.get("target_name")
            or row.get("target_id")
            or "target"
        ).strip()
        prefix = str(settings.get("prefix") or "").strip()
        return f"{prefix}{target_name}" if prefix else target_name


    def _resolve_adapter_display_value(self, row: dict[str, Any]) -> str:
        record_selected_pair = (row or {}).get("selected_adaptor_pair") or {}
        run_context_selected_pair = self._run_context.get("selected_adaptor_pair") or {}
        return (
            str((row or {}).get("selected_adaptor_pair_name") or "").strip()
            or (
                str(record_selected_pair.get("pair_name") or "").strip()
                if isinstance(record_selected_pair, dict)
                else ""
            )
            or str((row or {}).get("selected_adaptor_pair_id") or "").strip()
            or str((row or {}).get("adapter_library_id") or "").strip()
            or str(self._run_context.get("selected_adaptor_pair_name") or "").strip()
            or (
                str(run_context_selected_pair.get("pair_name") or "").strip()
                if isinstance(run_context_selected_pair, dict)
                else ""
            )
            or str(self._run_context.get("selected_adaptor_pair_id") or "").strip()
            or str(self._run_context.get("adapter_library_id") or "").strip()
            or "Unknown"
        )


    def _build_export_header(self, row: dict[str, Any], settings: dict[str, Any], arm_suffix: str) -> str:
        parts: list[str] = []
        from split_probe_designer.jobs.structure_selection import enabled
        from split_probe_designer.jobs.annotation_integrity import escape
        encode=escape if enabled(self._run_context) else str

        if bool(settings.get("include_target")):
            target_name = self._export_header_target_name(row, settings)
            if target_name:
                parts.append(encode(target_name))

        if bool(settings.get("include_rank")):
            rank = str(row.get("final_rank_display") or row.get("final_rank") or row.get("rank") or "").strip()
            if rank:
                parts.append(f"rank={rank}")

        if bool(settings.get("include_candidate_id")):
            candidate_id = str(row.get("candidate_id") or "").strip()
            if candidate_id:
                parts.append(f"candidate={encode(candidate_id)}")

        if bool(settings.get("include_tile")):
            start = str(row.get("tile_start_1based") or "").strip()
            end = str(row.get("tile_end_1based") or "").strip()
            if start and end:
                parts.append(f"tile={start}-{end}")

        if bool(settings.get("include_penalty")):
            penalty = str(
                row.get("primer3_penalty")
                or row.get("total_penalty")
                or row.get("base_total_penalty")
                or row.get("penalty")
                or ""
            ).strip()
            if penalty:
                parts.append(f"penalty={penalty}")

        if bool(settings.get("include_adapter")):
            adapter_display = self._resolve_adapter_display_value(row)
            if adapter_display:
                parts.append(f"adapter={encode(adapter_display)}")

        parts.append(arm_suffix)
        return ">" + "|".join([p for p in parts if p])


    def _build_fasta_export_text(self, rows: list[dict[str, Any]], settings: dict[str, Any]) -> str:
        from split_probe_designer.jobs.structure_selection import enabled, validate_export_rows
        history = self.__dict__.get("_history_db_path", "") or str(self._run_context.get("history_db_path", ""))
        run_id = self.__dict__.get("_run_id", "") or str(self._run_context.get("run_id", ""))
        output = self._lookup_output(history, run_id=run_id) if history and run_id else ""
        stored_r5 = False
        if output and (Path(output) / "run_db.sqlite3").is_file():
            with closing(sqlite3.connect((Path(output) / "run_db.sqlite3").as_uri() + "?mode=ro", uri=True)) as conn:
                stored_r5 = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='r5_selection_contract'").fetchone())
        if stored_r5 or enabled(self._run_context):
            if not output:
                raise ProvenanceError("R5 export requires a qualified persisted run")
            validate_export_rows(Path(output), rows, settings, independent=self._independent_export)
        records: list[str] = []

        arm_specs = [
            (
                "P1",
                [
                    "p1_display_full",
                    "left_augmented_seq",
                    "left_probe_seq",
                    "p1_arm_sequence",
                    "left_probe_seq_dna",
                    "probe_left_seq",
                ],
            ),
            (
                "P2",
                [
                    "p2_display_full",
                    "right_augmented_seq",
                    "right_probe_seq",
                    "p2_arm_sequence",
                    "right_probe_seq_dna",
                    "probe_right_seq",
                ],
            ),
        ]

        for row in rows:
            for arm_suffix, candidate_keys in arm_specs:
                seq = ""
                for key in candidate_keys:
                    value = row.get(key)
                    if value is None:
                        continue
                    seq = str(value).strip()
                    if seq:
                        break
                if not seq:
                    continue

                header = self._build_export_header(row, settings, arm_suffix)
                records.append(header)
                records.append(seq)

        return "\n".join(records) + ("\n" if records else "")
