import gzip
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.export.idt_plate.idt_workbook import write_idt_workbook
from split_probe_designer.export.idt_plate.model import WellAssignment
from split_probe_designer.provenance import (
    TOOL_CAPTURE_ROOT, ProvenanceError, export_source_identity, file_identity,
    finalize_run, record_export, run_recorded, verify_run,
)


class ResidualCaptureTests(unittest.TestCase):
    @staticmethod
    def _write_xlsx(path: Path) -> None:
        assignment = WellAssignment(
            "Plate_01", "A01", "candidate_P1", "ACGT", 4, "P1", 1,
            "candidate", "1", "target", "fixture.fasta", ">candidate_P1",
        )
        write_idt_workbook([assignment], path)

    def test_non_git_source_uses_package_identity_without_claiming_git(self):
        installed = {
            'identity_scheme': 'INSTALLED_PACKAGE',
            'installation_mode': 'INSTALLED_PACKAGE', 'git_commit': '', 'git_tree': '',
            'git_dirty_state': 'NOT_APPLICABLE', 'git_capture_errors': [], 'checkout_root': '',
        }
        metadata = {
            'capture_status': 'CAPTURED', 'name': 'split-probe-designer', 'version': '2.0.0',
            'requires_python': '>=3.10', 'requires_dist': [], 'sha256': 'a' * 64,
            'distribution_root': '/isolated/site-packages',
        }
        with patch('split_probe_designer.source_identity._checkout_identity', return_value=installed), patch(
            'split_probe_designer.source_identity._owning_distribution_metadata', return_value=metadata
        ):
            identity = worker._runtime_source_identity()
        self.assertEqual(identity['source_identity_status'], 'CAPTURED')
        self.assertEqual(identity['installation_mode'], 'INSTALLED_PACKAGE')
        self.assertEqual(identity['git_commit'], '')
        self.assertTrue(identity['package_digest']['sha256'])

    def test_reference_components_exclude_unrelated_prefix_files(self):
        with TemporaryDirectory() as directory:
            prefix=Path(directory)/'index'
            for suffix in ('.1.bt2','.2.bt2','.3.bt2','.4.bt2','.rev.1.bt2','.rev.2.bt2','.log','.fasta'):
                Path(str(prefix)+suffix).write_text('test')
            snapshot=worker._capture_reference_snapshot({'resolved_bowtie2_index_prefix':str(prefix)},Path(directory))
            self.assertEqual(len(snapshot['bowtie2_index']['components']),6)
            self.assertEqual(snapshot['bowtie2_index']['source_linkage_status'],'UNAVAILABLE')
            self.assertEqual(snapshot['blast_db']['capture_status'],'PARTIAL')

    def test_actual_call_input_and_failure_are_durable(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            token=TOOL_CAPTURE_ROOT.set(root)
            try:
                result=run_recorded([sys.executable,'-c','import sys;print(sys.stdin.read())'],input='hello',capture_output=True,text=True,check=False)
                self.assertEqual(result.returncode,0)
                with self.assertRaises(FileNotFoundError):
                    run_recorded([str(root/'missing')],capture_output=True,text=True)
            finally:
                TOOL_CAPTURE_ROOT.reset(token)
            log=json.loads((root/'tool_invocations.json').read_text())
            self.assertEqual(log['calls'][1]['status'],'FAILED')
            raw=root/log['calls'][0]['stdin']['path']
            self.assertEqual(gzip.decompress(raw.read_bytes()),b'hello')
            finalize_run(root,run_id='test',status='failed')
            self.assertEqual(verify_run(root)['status'],'VERIFIED')
            raw.write_bytes(b'changed')
            with self.assertRaises(ProvenanceError): verify_run(root)

    def test_export_source_lineage_and_tamper(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'probe.fa';path.write_text('>P1\nACGT\n')
            self.assertEqual(export_source_identity(path)['linkage_status'],'LEGACY_NOT_RECORDED')
            sidecar=path.with_suffix('.fa.provenance.json')
            record_export(sidecar,{'export_sha256':file_identity(path)['sha256'],'run_id':'R','source_candidate_ids':['C']})
            self.assertEqual(export_source_identity(path)['source_candidate_ids'],['C'])
            payload=json.loads(sidecar.read_text());payload['run_id']='OTHER';sidecar.write_text(json.dumps(payload))
            with self.assertRaises(ProvenanceError): export_source_identity(path)

    def test_xlsx_export_checksum_rejects_artifact_and_sidecar_tamper(self):
        mutations = ("modified", "truncated", "deleted", "sidecar_checksum")
        for mutation in mutations:
            with self.subTest(mutation=mutation), TemporaryDirectory() as directory:
                path = Path(directory) / "order.xlsx"
                self._write_xlsx(path)
                sidecar = path.with_suffix(".xlsx.provenance.json")
                record_export(sidecar, {
                    "export_sha256": file_identity(path)["sha256"],
                    "run_id": "R",
                    "source_candidate_ids": ["candidate"],
                })
                self.assertEqual(export_source_identity(path)["linkage_status"], "CAPTURED")

                if mutation == "modified":
                    path.write_bytes(path.read_bytes() + b"changed")
                elif mutation == "truncated":
                    path.write_bytes(path.read_bytes()[:64])
                elif mutation == "deleted":
                    path.unlink()
                else:
                    payload = json.loads(sidecar.read_text())
                    payload["export_sha256"] = "0" * 64
                    sidecar.write_text(json.dumps(payload))

                with self.assertRaises((ProvenanceError, FileNotFoundError)):
                    export_source_identity(path)

    def test_reference_does_not_assert_selected_genome_as_build_source(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);(root/'targets.fasta').write_text('>T\nACGT\n')
            conn=worker._initialize_run_db(root/'run.sqlite3')
            try:
                worker._record_reference_identity_provenance(conn,run_id='R',run_context={'genome_fasta_sha256':'claimed'},
                    targets_fasta=root/'targets.fasta',bowtie2_index_prefix=str(root/'bt'),blast_db_prefix=str(root/'db'))
                records=conn.execute("SELECT source_sha256,notes_json FROM provenance_reference_identity WHERE resource_role!='target_input_fasta'").fetchall()
                self.assertTrue(all(row[0]=='' and json.loads(row[1])['declared_genome_sha256']=='claimed' for row in records))
            finally: conn.close()


if __name__=='__main__': unittest.main()
