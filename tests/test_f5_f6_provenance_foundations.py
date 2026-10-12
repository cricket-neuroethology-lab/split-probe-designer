from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.jobs.design_run_stub import (
    F5_APPROX_POLICY_STATUS,
    F5_EXACT_COMPAT_POLICY_VERSION,
    PROVENANCE_SCHEMA_VERSION,
    _initialize_run_db,
    _parse_blast_hits_tsv,
    _record_candidate_trace_provenance,
    _record_reference_identity_provenance,
    _record_run_identity_provenance,
    _record_search_evidence,
    _record_tool_identity_provenance,
)


class F5BlastParserStrictnessTests(unittest.TestCase):
    def test_malformed_blast_row_raises_with_line_number(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_f5_parser_") as tmp_dir:
            path = Path(tmp_dir) / "blast.tsv"
            path.write_text("query\tsubject\t1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 1.*expected 13"):
                _parse_blast_hits_tsv(path)

    def test_invalid_numeric_blast_row_raises_with_line_number(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_f5_parser_") as tmp_dir:
            path = Path(tmp_dir) / "blast.tsv"
            path.write_text(
                "Q__L\tsubj\tnot-int\t9\tplus\t23\t100\t0\t0\t1\t23\t1e-5\t42\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "numeric.*line 1"):
                _parse_blast_hits_tsv(path)

    def test_valid_blast_row_reports_strict_policy_summary(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_f5_parser_") as tmp_dir:
            path = Path(tmp_dir) / "blast.tsv"
            path.write_text(
                "Q__L\tsubj\t3\t25\tplus\t23\t100.0\t0\t0\t1\t23\t1e-5\t42.0\n",
                encoding="utf-8",
            )
            hits, summary = _parse_blast_hits_tsv(path)
            self.assertEqual(len(hits), 1)
            self.assertEqual(summary["malformed_row_count"], 0)
            self.assertEqual(summary["parser_policy"], "strict_13_field_outfmt6_v1")


class F6ProvenanceFoundationTests(unittest.TestCase):
    def test_initialize_run_db_adds_additive_provenance_tables(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_f6_schema_") as tmp_dir:
            conn = _initialize_run_db(Path(tmp_dir) / "run_db.sqlite3")
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'provenance_%'"
                )
            }
            self.assertIn("provenance_run_identity", tables)
            self.assertIn("provenance_tool_identity", tables)
            self.assertIn("provenance_reference_identity", tables)
            self.assertIn("provenance_file_manifest", tables)
            self.assertIn("provenance_search_evidence", tables)
            self.assertIn("provenance_candidate_trace", tables)
            self.assertIn("provenance_export_trace", tables)
            conn.close()

    def test_fasta_export_provenance_sidecar_and_run_db_trace(self) -> None:
        from split_probe_designer.ui import tabs as _tabs_package  # noqa: F401
        import split_probe_designer.ui.tabs.results_tab as results_tab_module
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        with tempfile.TemporaryDirectory(prefix="spd_f6_export_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            output_dir = tmp_path / "run"
            output_dir.mkdir()
            conn = _initialize_run_db(output_dir / "run_db.sqlite3")
            conn.close()
            history_db = tmp_path / "history.sqlite3"
            history_db.write_text("", encoding="utf-8")
            out_file = tmp_path / "probes.fasta"
            fasta_text = ">C1|P1\nACGT\n>C1|P2\nTGCA\n"
            out_file.write_text(fasta_text, encoding="utf-8")

            tab = ResultsTab.__new__(ResultsTab)
            tab._run_id = "R_EXPORT"
            tab._history_db_path = str(history_db)
            tab._run_context = {
                "selected_adaptor_pair_id": "PAIR1",
                "selected_adaptor_pair_name": "Adapter Pair 1",
                "adapter_library_id": "LIB1",
            }

            old_get_run_output_dir = results_tab_module.get_run_output_dir
            results_tab_module.get_run_output_dir = lambda _history, run_id: str(output_dir)
            try:
                sidecar = tab._write_fasta_export_provenance(
                    out_file,
                    [{"candidate_id": "C1"}, {"candidate_id": "C1"}],
                    {"format": "FASTA"},
                    fasta_text,
                )
            finally:
                results_tab_module.get_run_output_dir = old_get_run_output_dir

            payload = json.loads(sidecar.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "F6_EXPORT_PROVENANCE_V1")
            self.assertEqual(payload["source_candidate_ids"], ["C1"])
            conn = sqlite3.connect(output_dir / "run_db.sqlite3")
            row = conn.execute(
                "SELECT export_type, source_candidate_ids_json FROM provenance_export_trace WHERE run_id='R_EXPORT'"
            ).fetchone()
            conn.close()
            self.assertEqual(row[0], "FASTA")
            self.assertEqual(json.loads(row[1]), ["C1"])

    def test_run_tool_reference_search_and_candidate_provenance_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_f6_roundtrip_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            output_dir = tmp_path / "run"
            output_dir.mkdir()
            (output_dir / "run_context.json").write_text("{}\n", encoding="utf-8")
            targets = output_dir / "targets.fasta"
            targets.write_text(">T1\nACGTACGT\n", encoding="utf-8")
            raw = output_dir / "blast.tsv"
            raw.write_text(
                "Q__L\tsubj\t1\t8\tplus\t8\t100.0\t0\t0\t1\t8\t1e-4\t20.0\n",
                encoding="utf-8",
            )
            index_component = tmp_path / "idx.1.bt2"
            index_component.write_text("idx", encoding="utf-8")
            db_component = tmp_path / "db.nsq"
            db_component.write_text("db", encoding="utf-8")

            conn = _initialize_run_db(output_dir / "run_db.sqlite3")
            _record_run_identity_provenance(conn, run_id="R1", run_context={})
            _record_reference_identity_provenance(
                conn,
                run_id="R1",
                run_context={"genome_fasta_sha256": "abc"},
                targets_fasta=targets,
                bowtie2_index_prefix=str(tmp_path / "idx"),
                blast_db_prefix=str(tmp_path / "db"),
            )
            with patch("split_probe_designer.jobs.design_run_stub._tool_version_capture") as capture:
                capture.return_value = {
                    "resolved_path": "/bin/tool",
                    "version_command": json.dumps(["/bin/tool", "--version"]),
                    "version_text": "tool 1.0",
                    "version_sha256": "deadbeef",
                    "capture_status": "CAPTURED",
                    "capture_error": "",
                }
                _record_tool_identity_provenance(
                    conn,
                    run_id="R1",
                    tool_name="blastn",
                    tool_role="half_screen",
                    executable="/bin/tool",
                    version_args=["--version"],
                )
            _record_search_evidence(
                conn,
                run_id="R1",
                phase="blast_shortest",
                tool_name="blastn",
                query_class="half_probe",
                command=["blastn", "-query", "q.fa"],
                parameters={"perc_identity": 100},
                raw_artifact_role="blast.tsv",
                raw_artifact_path=raw,
                parsed_row_count=1,
                capture_status="PERSISTED",
            )
            _record_candidate_trace_provenance(
                conn,
                run_id="R1",
                candidate_eval_rows=[
                    {
                        "candidate_id": "C1",
                        "target_id": "T1",
                        "tile_screen_pass": 1,
                        "blast_screen_pass": 1,
                        "bowtie_hit_count": 1,
                        "left_shortest_hit_count": 1,
                        "right_shortest_hit_count": 1,
                    }
                ],
                subset_table_rows=[
                    {
                        "candidate_id": "C1",
                        "rank_index": 1,
                        "score_contract_version": "weighted_score_v1",
                        "selection_reason": "selected",
                    }
                ],
                design_defaults={"candidate_generation": {"half_len_min_nt": 23}},
            )
            conn.commit()

            run_row = conn.execute(
                "SELECT provenance_schema_version, f5_specificity_contract_version, f5_approx_policy_status "
                "FROM provenance_run_identity WHERE run_id='R1'"
            ).fetchone()
            self.assertEqual(tuple(run_row), (PROVENANCE_SCHEMA_VERSION, F5_EXACT_COMPAT_POLICY_VERSION, F5_APPROX_POLICY_STATUS))
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM provenance_tool_identity").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM provenance_reference_identity").fetchone()[0], 3
            )
            self.assertEqual(
                conn.execute("SELECT parsed_row_count FROM provenance_search_evidence").fetchone()[0], 1
            )
            trace = conn.execute(
                "SELECT specificity_summary_json, rank_index FROM provenance_candidate_trace WHERE candidate_id='C1'"
            ).fetchone()
            self.assertIn("ON_TARGET_UNRESOLVED", trace[0])
            self.assertEqual(trace[1], 1)
            conn.close()


if __name__ == "__main__":
    unittest.main()
