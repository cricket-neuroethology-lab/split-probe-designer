import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.jobs.blast_loci import assess
from split_probe_designer.provenance import ProvenanceError, atomic_json, finalize_run, verify_run


class R4F5RawReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.conn = worker._initialize_run_db(self.root / "run_db.sqlite3")
        self.addCleanup(self.conn.close)
        child_columns = self.conn.execute("PRAGMA table_info(child_candidate)").fetchall()
        child = {
            column[1]: (0 if column[2] in ("INTEGER", "REAL") else "")
            for column in child_columns
        }
        child.update(
            candidate_id="C1", target_id="T1", anchor_id="A1",
            left_len_nt=23, right_len_nt=23,
        )
        self.conn.execute(
            "INSERT INTO child_candidate (" + ",".join(child) + ") VALUES (" +
            ",".join("?" for _ in child) + ")", list(child.values()),
        )
        self.conn.execute(
            "INSERT INTO tile_bowtie_screen VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("A1__TILE", "T1", "A1", "C1", 23, 23, 2, 48, 1, 1, "accept_tile"),
        )
        self.conn.execute(
            "INSERT INTO half_blast_screen VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("A1__L", "T1", "A1", "L", 23, 23, 1, 1, 1, 1, 23, 0,
             "direct_all_lengths", "direct_assessed"),
        )
        self.sam = self.root / "bowtie2_tile_alignments.sam"
        self.sam.write_text(
            "@HD\tVN:1.6\nA1__TILE\t0\tchr1\t1\t42\t48M\t*\t0\t0\t" + "A" * 48 + "\t*\n",
            encoding="utf-8",
        )
        self.blast = self.root / "blast_short_shortest_raw.tsv"
        query_id = "A1__L__LEN23"
        self.blast.write_text(
            f"{query_id}\tchr1\t10\t32\tplus\t23\t100\t0\t0\t1\t23\t1e-20\t45\n",
            encoding="utf-8",
        )
        parameters = {"perc_identity": 85.0, "qcov_hsp_perc": 100.0, "max_qualifying_loci": 1}
        hit = {
            "target_id": query_id, "reference_name": "chr1", "start_1based": 10,
            "end_1based": 32, "strand": "plus", "alignment_length": 23,
            "percent_identity": 100.0, "mismatch_count": 0, "gapopen_count": 0,
            "query_start_1based": 1, "query_end_1based": 23,
            "evalue": "1e-20", "bitscore": 45.0,
        }
        decisions = assess([hit], {query_id: 23}, parameters)
        atomic_json(self.root / "blast_locus_decisions.json", {
            "raw_artifact": self.blast.name, "queries": decisions,
        })
        worker._record_search_evidence(
            self.conn, run_id="r", phase="bowtie2_tile", tool_name="bowtie2",
            query_class="tile", command=["bowtie2", "-k", "2"], parameters={},
            raw_artifact_role=self.sam.name, raw_artifact_path=self.sam, parsed_row_count=1,
        )
        worker._record_search_evidence(
            self.conn, run_id="r", phase="blast_direct_all_lengths", tool_name="blastn",
            query_class="half_probe", command=["blastn", "-outfmt", worker.BLAST_OUTFMT],
            parameters=parameters, raw_artifact_role=self.blast.name,
            raw_artifact_path=self.blast, parsed_row_count=1,
        )
        self.conn.commit()

    def retain(self):
        payload = worker._retain_raw_search_evidence(
            self.conn, run_id="r", output_dir=self.root,
        )
        self.conn.commit()
        return payload

    def finalize(self, status="completed"):
        self.conn.commit(); self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        atomic_json(self.root / "run_identity.json", {
            "run_id": "r", "run_status": status,
            "f5_raw_evidence_contract": worker.F5_RAW_EVIDENCE_CONTRACT,
        })
        self.conn.close()
        finalize_run(self.root, run_id="r", status=status)

    def test_deterministic_compressed_retention_and_replay(self):
        first = self.retain()
        identities = {
            entry["compressed_artifact"]: entry["compressed_sha256"]
            for entry in first["entries"]
        }
        second = self.retain()
        self.assertEqual(identities, {
            entry["compressed_artifact"]: entry["compressed_sha256"]
            for entry in second["entries"]
        })
        self.finalize()
        self.assertEqual(verify_run(self.root)["retained_search_evidence"], "VERIFIED")

    def test_success_cleanup_removes_raw_but_keeps_replay_bytes(self):
        self.retain()
        cleanup = worker._cleanup_success_intermediates(self.root)
        self.assertIn(self.sam.name, cleanup["removed_intermediate_artifacts"])
        self.assertFalse(self.sam.exists())
        self.assertTrue((self.root / (self.sam.name + ".gz")).is_file())
        self.finalize()
        self.assertEqual(verify_run(self.root)["retained_search_evidence"], "VERIFIED")

    def test_keep_intermediates_retains_both_raw_and_compressed(self):
        self.retain()
        with patch.dict(os.environ, {"SPLIT_PROBE_KEEP_INTERMEDIATES": "1"}):
            cleanup = worker._cleanup_success_intermediates(self.root)
        self.assertEqual(cleanup["removed_intermediate_artifacts"], [])
        self.assertTrue(self.sam.is_file())
        self.assertTrue((self.root / (self.sam.name + ".gz")).is_file())

    def test_zero_hit_blast_is_replayable(self):
        self.conn.execute("DELETE FROM provenance_search_evidence WHERE tool_name='blastn'")
        self.blast.write_text("", encoding="utf-8")
        query_id = "A1__L__LEN23"
        parameters = {"perc_identity": 85.0, "qcov_hsp_perc": 100.0, "max_qualifying_loci": 1}
        decisions = assess([], {query_id: 23}, parameters)
        atomic_json(self.root / "blast_locus_decisions.json", {
            "raw_artifact": self.blast.name, "queries": decisions,
        })
        worker._record_search_evidence(
            self.conn, run_id="r", phase="blast_direct_all_lengths", tool_name="blastn",
            query_class="half_probe", command=["blastn"], parameters=parameters,
            raw_artifact_role=self.blast.name, raw_artifact_path=self.blast, parsed_row_count=0,
        )
        self.retain(); self.finalize()
        self.assertEqual(verify_run(self.root)["retained_search_evidence"], "VERIFIED")

    def test_failed_run_without_completed_search_reports_partial_not_pass(self):
        self.conn.commit(); self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        atomic_json(self.root / "run_identity.json", {
            "run_id": "r", "run_status": "failed",
            "f5_raw_evidence_contract": worker.F5_RAW_EVIDENCE_CONTRACT,
        })
        self.conn.close()
        finalize_run(self.root, run_id="r", status="failed")
        self.assertEqual(
            verify_run(self.root)["retained_search_evidence"],
            "NOT_REACHED_OR_PARTIAL_FAILED_RUN",
        )

    def close_tampered_for_finalize(self, payload):
        atomic_json(self.root / "raw_search_evidence.json", payload)
        self.conn.commit(); self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        atomic_json(self.root / "run_identity.json", {
            "run_id": "r", "run_status": "completed",
            "f5_raw_evidence_contract": worker.F5_RAW_EVIDENCE_CONTRACT,
        })
        self.conn.close()

    def test_path_traversal_fails_after_refinalization(self):
        payload = self.retain()
        payload["entries"][0]["compressed_artifact"] = "../escape.gz"
        self.close_tampered_for_finalize(payload)
        with self.assertRaises(ProvenanceError):
            finalize_run(self.root, run_id="r", status="completed")

    def test_decision_forgery_fails_after_refinalization(self):
        payload = self.retain()
        blast_entry = next(item for item in payload["entries"] if item["tool_name"] == "blastn")
        query_id = next(iter(blast_entry["decisions"]))
        blast_entry["decisions"][query_id]["decision"] = "REJECT"
        self.close_tampered_for_finalize(payload)
        with self.assertRaises(ProvenanceError):
            finalize_run(self.root, run_id="r", status="completed")

    def test_missing_compressed_bytes_fail(self):
        self.retain(); self.finalize()
        (self.root / (self.blast.name + ".gz")).unlink()
        with self.assertRaises((ProvenanceError, OSError)):
            verify_run(self.root)

    def test_tampered_compressed_bytes_fail(self):
        self.retain(); self.finalize()
        path = self.root / (self.blast.name + ".gz")
        path.write_bytes(path.read_bytes() + b"x")
        with self.assertRaises((ProvenanceError, OSError)):
            verify_run(self.root)

    def test_truncated_compressed_bytes_fail(self):
        self.retain(); self.finalize()
        path = self.root / (self.blast.name + ".gz")
        path.write_bytes(path.read_bytes()[:8])
        with self.assertRaises((ProvenanceError, OSError)):
            verify_run(self.root)


if __name__ == "__main__":
    unittest.main()
