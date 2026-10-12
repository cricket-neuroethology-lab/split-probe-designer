from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import (
    ProvenanceError, atomic_json, file_identity, record_export, verify_run,
)


class CaptureContractTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="spd_q4_capture_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_early_missing_context_records_identity_and_verifies(self):
        with patch.object(sys, "argv", ["worker", "--run-id", "early", "--output-dir", str(self.root)]):
            self.assertEqual(worker.main(), 1)
        payload = json.loads((self.root / "run_identity.json").read_text())
        self.assertEqual(payload["run_status"], "failed")
        self.assertEqual(payload["search_evidence_status"], "NOT_COLLECTED")
        self.assertIn("primer3_core", payload["tools"])
        self.assertEqual(verify_run(self.root)["status"], "VERIFIED")

    def test_missing_tool_records_unavailable(self):
        raw = self.root / "raw.tsv"
        with self.assertRaises(FileNotFoundError):
            worker._execute_search([str(self.root / "missing-executable")], raw, self.root / "stderr")
        payload = json.loads(raw.with_suffix(".tsv.execution.json").read_text())
        self.assertEqual(payload["status"], "UNAVAILABLE")
        self.assertFalse(raw.exists())

    def test_nonobject_context_has_finalized_failure_identity(self):
        (self.root / "run_context.json").write_text("[]")
        with patch.object(sys, "argv", ["worker", "--run-id", "bad", "--output-dir", str(self.root)]):
            self.assertEqual(worker.main(), 1)
        self.assertEqual(verify_run(self.root)["run_status"], "failed")

    def test_failed_tool_does_not_claim_partial_raw_was_parsed(self):
        raw = self.root / "raw.tsv"
        raw.write_text("partial\trow\n")
        with patch.object(worker.subprocess, "run", return_value=subprocess.CompletedProcess(["tool"], 2, "", "failed")):
            result = worker._execute_search(["tool", "--option"], raw, self.root / "stderr")
        payload = json.loads(raw.with_suffix(".tsv.execution.json").read_text())
        self.assertEqual(result.returncode, 2)
        self.assertEqual(payload["status"], "TOOL_FAILED")
        self.assertEqual(payload["command"], ["tool", "--option"])
        self.assertEqual(payload["raw_identity"]["sha256"], file_identity(raw)["sha256"])
        with self.assertRaises(ValueError):
            worker._parse_blast_hits_tsv(raw)

    def test_successful_process_is_still_explicitly_unparsed(self):
        raw = self.root / "raw.tsv"
        raw.write_text("")
        with patch.object(worker.subprocess, "run", return_value=subprocess.CompletedProcess(["tool"], 0, "", "")):
            worker._execute_search(["tool"], raw, self.root / "stderr")
        self.assertEqual(json.loads(raw.with_suffix(".tsv.execution.json").read_text())["status"], "EXECUTED_UNPARSED")

    def test_cleanup_and_policy_agree_for_all_existing_values(self):
        for value in ("1", "true", "yes", "on", "debug", "keep", "0", ""):
            path = self.root / "targets.fasta"
            path.write_text(">T\nACGT\n")
            with patch.dict(os.environ, SPLIT_PROBE_KEEP_INTERMEDIATES=value):
                state = worker._retention_policy_status()
                worker._cleanup_success_intermediates(self.root)
                self.assertEqual(path.exists(), state == "PERSISTED", value)

    def test_cleanup_failure_is_not_silently_reported_as_deletion(self):
        with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                worker._remove_path_if_exists(self.root / "raw")

    def test_relational_retention_matches_actual_bytes(self):
        conn = worker._initialize_run_db(self.root / "run.sqlite3")
        self.addCleanup(conn.close)
        path = self.root / "targets.fasta"
        path.write_text(">T\nACGT\n")
        worker._record_file_manifest(conn, run_id="r", output_dir=self.root, artifact_role="target", path=path)
        worker._record_search_evidence(conn, run_id="r", phase="test", tool_name="test", query_class="test",
                                       command=["tool"], parameters={}, raw_artifact_role=path.name,
                                       raw_artifact_path=path, parsed_row_count=1)
        path.unlink()
        worker._reconcile_retained_evidence(conn, self.root, {path.name})
        self.assertEqual(conn.execute("SELECT capture_status FROM provenance_file_manifest").fetchone()[0], "DELETED_AFTER_PARSE")
        self.assertEqual(conn.execute("SELECT capture_status FROM provenance_search_evidence").fetchone()[0], "DELETED_AFTER_PARSE")
        worker._reconcile_retained_evidence(conn, self.root, set())
        self.assertEqual(conn.execute("SELECT capture_status FROM provenance_file_manifest").fetchone()[0], "UNAVAILABLE")

    def test_reference_core_components_and_no_silent_truncation(self):
        prefix = str(self.root / "index")
        self.assertEqual(len(worker._missing_reference_components("bowtie2_index", prefix)), 6)
        for part in ("1", "2", "3", "4", "rev.1", "rev.2"):
            Path(prefix + f".{part}.bt2").write_text("index")
        self.assertEqual(worker._missing_reference_components("bowtie2_index", prefix), [])
        for number in range(130):
            Path(prefix + f".{number}.extra").write_text("index")
        self.assertEqual(len(worker._component_manifest_for_prefix(prefix)), 136)
        self.assertEqual(worker._component_manifest_for_prefix(""), [])

    def test_genome_snapshot_mismatch_is_explicit(self):
        atomic_json(self.root / "run_identity.json", {})
        path = self.root / "genome.fasta"
        path.write_text(">g\nACGT\n")
        # R2 distinguishes malformed declarations from well-formed mismatches.
        for digest,expected in [('wrong','INVALID_DECLARATION'),('0'*64,'MISMATCH')]:
            worker._finalize_capture_metadata(self.root, {"genome_fasta_path": str(path), "genome_fasta_sha256": digest}, "failed", set())
            payload = json.loads((self.root / "run_identity.json").read_text())
            self.assertEqual(payload["genome_fasta_identity"]["snapshot_consistency"], expected)

    def test_nonfinite_and_invalid_blast_domains_fail_not_skip(self):
        valid = ["Q__L", "chr", "1", "23", "plus", "23", "100", "0", "0", "1", "23", "1e-5", "42"]
        path = self.root / "raw.tsv"
        for column, value in [(0, ""), (1, ""), (2, "0"), (4, "unknown"), (5, "-1"), (6, "nan"), (6, "101"), (7, "-1"), (11, "inf"), (12, "nan")]:
            row = list(valid)
            row[column] = value
            path.write_text("\t".join(row) + "\n")
            with self.assertRaises(ValueError, msg=(column, value)):
                worker._parse_blast_hits_tsv(path)

    def test_malformed_sam_is_not_silently_skipped(self):
        path = self.root / "raw.sam"
        path.write_text("Q\t0\tchr\n")
        with self.assertRaisesRegex(ValueError, "Malformed SAM.*line 1"):
            worker._parse_bowtie2_sam(path)

    def test_idt_final_artifact_hashes_for_each_format(self):
        from tests.test_split_probe_fasta_to_idt_plate import _load_cli_module, _pair_lines, _fasta_text
        source = self.root / "source.fasta"
        source.write_text(_fasta_text(_pair_lines("gene", "C1", rank=1)))
        cli = _load_cli_module()
        for fmt in ("csv", "tsv", "xlsx"):
            stem = self.root / fmt
            self.assertEqual(cli.main([str(source), "--format", fmt, "--output", str(stem)]), 0)
            sidecar = json.loads(stem.with_suffix(".provenance.json").read_text())
            for row in sidecar["artifacts"]:
                self.assertEqual(file_identity(self.root / row["path"]), {key: row[key] for key in ("sha256", "size_bytes")})
            self.assertEqual(sidecar["sources"][0]["sha256"], file_identity(source)["sha256"])

    def test_export_trace_refinalizes_closed_sqlite_and_retains_revision(self):
        from split_probe_designer.provenance import finalize_run
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        conn = worker._initialize_run_db(self.root / "run_db.sqlite3")
        worker._checkpoint_run_db(conn)
        conn.close()
        old = finalize_run(self.root, run_id="r", status="completed")
        original = old.read_bytes()
        tab = ResultsTab.__new__(ResultsTab)
        tab._run_id = "r"
        tab._history_db_path = "isolated"
        tab._run_context = {}
        with patch("split_probe_designer.ui.tabs.results_tab.get_run_output_dir", return_value=str(self.root)):
            tab._record_fasta_export_trace(self.root.parent / "export.fasta", "sha", ["C1"], {})
        self.assertEqual(verify_run(self.root)["status"], "VERIFIED")
        self.assertEqual(old.read_bytes(), original)

    def test_export_revisions_preserve_old_digest(self):
        path = self.root / "export.json"
        record_export(path, {"sha256": "old"})
        old = self.root / json.loads(path.read_text())["revision"]
        before = old.read_bytes()
        record_export(path, {"sha256": "new"})
        self.assertEqual(old.read_bytes(), before)
        self.assertNotEqual(old.name, Path(json.loads(path.read_text())["revision"]).name)

    def test_fasta_export_requires_actual_matching_file(self):
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        tab = ResultsTab.__new__(ResultsTab)
        tab._run_id = "r"
        tab._history_db_path = ""
        tab._run_context = {}
        path = self.root / "out.fasta"
        with self.assertRaises(FileNotFoundError):
            tab._write_fasta_export_provenance(path, [], {}, "expected")
        path.write_text("different")
        with self.assertRaises(ProvenanceError):
            tab._write_fasta_export_provenance(path, [], {}, "expected")


if __name__ == "__main__":
    unittest.main()
