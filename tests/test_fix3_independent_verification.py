from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from split_probe_designer.provenance import MANIFEST, ProvenanceError, _verify_run_science, file_identity


FIX2_RUN = Path(
    "/Users/takayukiwatanabe/Documents/Codex/2026-10-13/files-pasted-by-the-user-split/work/"
    "mac_tm_first_dedup_fix2_always_on_20261015_011000/runs/ALWAYS_ON/workspace/FIX2_ALWAYS_ON_CLEAN"
)


def _load(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _rehash(root: Path) -> None:
    pointer = _load(root / MANIFEST)
    revision = root / pointer["revision"]
    payload = _load(revision)
    artifacts = []
    for entry in payload["artifacts"]:
        updated = dict(entry)
        updated.update(file_identity(root / entry["path"]))
        artifacts.append(updated)
    payload["artifacts"] = artifacts
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    new_revision = root / f".provenance/manifest-{digest}.json"
    _save(new_revision, payload)
    _save(root / MANIFEST, {"schema": pointer["schema"], "revision": str(new_revision.relative_to(root)), **file_identity(new_revision)})


def _fix_contract(root: Path) -> None:
    contract = _load(root / "execution_contract.json")
    for key, artifact in (("request_identity", "run_context.json"), ("stage_a_input", "split_probe_children.tsv")):
        contract[key] = {**contract[key], **file_identity(root / artifact)}
    contract["stage_a_output"]["tsv"] = {**contract["stage_a_output"]["tsv"], **file_identity(root / "preblast_tm_first.tsv")}
    contract["stage_a_output"]["summary"] = {**contract["stage_a_output"]["summary"], **file_identity(root / "preblast_tm_first_summary.json")}
    for key, artifact in (
        ("query_fasta", "blast_short_shortest_screen.fasta"),
        ("decisions", "blast_locus_decisions.json"),
        ("raw_search_evidence", "raw_search_evidence.json"),
    ):
        contract["blast_query_ownership"][key] = {**contract["blast_query_ownership"][key], **file_identity(root / artifact)}
    _save(root / "execution_contract.json", contract)


@unittest.skipUnless(FIX2_RUN.is_dir(), "Fix2 E2E evidence is not present")
class Fix3IndependentVerificationTests(unittest.TestCase):
    def fresh(self) -> Path:
        self.tmp = tempfile.TemporaryDirectory(prefix="spd_fix3_verify_")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / "run"
        shutil.copytree(FIX2_RUN, root)
        return root

    def assertRejected(self, root: Path, pattern: str) -> None:
        with self.assertRaisesRegex(ProvenanceError, pattern):
            _verify_run_science(root)

    def test_source_identity_uses_trust_anchor_not_resealed_metadata(self) -> None:
        root = self.fresh()
        identity = _load(root / "run_identity.json")
        identity["git_commit"] = "0" * 40
        _save(root / "run_identity.json", identity)
        contract = _load(root / "execution_contract.json")
        contract["source_identity"]["git_commit"] = "0" * 40
        _save(root / "execution_contract.json", contract)
        _rehash(root)
        self.assertRejected(root, "SOURCE_IDENTITY_MISMATCH")

    def test_candidate_state_reconstructs_from_stage_a_and_blast_decisions(self) -> None:
        root = self.fresh()
        with sqlite3.connect(root / "run_db.sqlite3") as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
            candidate_id = conn.execute(
                "SELECT candidate_id FROM candidate_eval WHERE screening_state='NOT_SCREENED_TM_INELIGIBLE' LIMIT 1"
            ).fetchone()[0]
            conn.execute(
                "UPDATE candidate_eval SET screening_state='SCREENED_PASS',stage_a_tm_eligible=1,"
                "blast_required=1,blast_executed=1,blast_screen_pass=1 WHERE candidate_id=?",
                (candidate_id,),
            )
            conn.commit()
        _rehash(root)
        self.assertRejected(root, "Candidate screening state does not reconstruct")

    def test_alias_sequence_dictionary_must_match_candidate_arms(self) -> None:
        root = self.fresh()
        payload = _load(root / "raw_search_evidence.json")
        entry = next(item for item in payload["entries"] if item.get("tool_name") == "blastn")
        dedup = entry["query_deduplication"]
        alias = next(query for query, representative in dedup["representative_by_query"].items() if query != representative)
        representative = dedup["representative_by_query"][alias]
        dedup["sequence_by_query"][alias] = "ACGT" * 5 + "A"
        dedup["sequence_by_query"][representative] = "ACGT" * 5 + "A"
        _save(root / "raw_search_evidence.json", payload)
        _fix_contract(root)
        _rehash(root)
        self.assertRejected(root, "candidate arms")

    def test_representative_fasta_must_match_candidate_arms(self) -> None:
        root = self.fresh()
        fasta = root / "blast_short_shortest_screen.fasta"
        rows = fasta.read_text(encoding="utf-8").splitlines()
        rows[1] = "A" * len(rows[1])
        fasta.write_text("\n".join(rows) + "\n", encoding="utf-8")
        _fix_contract(root)
        _rehash(root)
        self.assertRejected(root, "FASTA sequence")


if __name__ == "__main__":
    unittest.main()
