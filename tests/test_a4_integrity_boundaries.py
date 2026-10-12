import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr

from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import ProvenanceError, file_identity, finalize_run, record_export, verify_run


class IntegrityBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_reference_correct_changed_missing_and_optional(self):
        fasta = self.root/'genome.fa'; fasta.write_text('>chr\nACGT\n')
        digest = file_identity(fasta)['sha256']
        context = {'genome_fasta_path':str(fasta), 'genome_fasta_sha256':digest}
        worker._validate_reference_checksum(context)
        worker._validate_reference_checksum({**context, 'genome_fasta_sha256':digest.upper()})
        worker._validate_reference_checksum({'genome_fasta_path':str(fasta)})
        worker._validate_reference_checksum({})
        for invalid in ('0'*64, 'bad'):
            with self.assertRaises(ValueError):
                worker._validate_reference_checksum({**context, 'genome_fasta_sha256':invalid})
        fasta.write_text('>chr\nACGA\n')
        with self.assertRaises(ValueError): worker._validate_reference_checksum(context)
        fasta.unlink()
        with self.assertRaises(ValueError): worker._validate_reference_checksum(context)

    def test_sqlite_wal_and_untracked_scope(self):
        path = self.root/'run_db.sqlite3'
        with sqlite3.connect(path) as conn: conn.execute('CREATE TABLE evidence(value TEXT)')
        finalize_run(self.root, run_id='R', status='completed')
        (self.root/'notes.txt').write_text('untracked note')
        self.assertEqual(verify_run(self.root)['untracked_artifacts'], ['notes.txt'])
        wal = self.root/'run_db.sqlite3-wal'; wal.write_bytes(b'')
        self.assertEqual(verify_run(self.root)['status'], 'VERIFIED')
        wal.write_bytes(b'nonempty WAL')
        with self.assertRaisesRegex(ProvenanceError, 'WAL'): verify_run(self.root)

    def test_target_file_cleanup_labels_preserve_digest(self):
        target = self.root/'targets.fasta'; target.write_text('>T\nACGT\n')
        conn = worker._initialize_run_db(self.root/'run_db.sqlite3')
        worker._record_reference_identity_provenance(conn, run_id='R',run_context={},targets_fasta=target,
            bowtie2_index_prefix='',blast_db_prefix='')
        initial = worker._capture_reference_snapshot({},self.root)
        (self.root/'run_identity.json').write_text(json.dumps({'reference_snapshot':initial}))
        target.unlink()
        worker._reconcile_retained_evidence(conn,self.root,{'targets.fasta'})
        state = conn.execute("SELECT capture_status FROM provenance_reference_identity WHERE resource_role='target_input_fasta'").fetchone()[0]
        conn.close()
        self.assertEqual(state, 'DELETED_AFTER_PARSE')
        worker._finalize_capture_metadata(self.root,{},'completed',{'targets.fasta'})
        final = json.loads((self.root/'run_identity.json').read_text())
        for identity in (final['target_fasta_identity'], final['reference_snapshot']['targets']):
            self.assertEqual(identity['capture_status'],'DELETED_AFTER_PARSE')
            self.assertEqual(identity['sha256'], initial['targets']['sha256'])

    def test_cli_provenance_error_is_concise_with_debug_opt_in(self):
        script = Path(__file__).resolve().parents[1]/'scripts/split_probe_fasta_to_idt_plate.py'
        spec = importlib.util.spec_from_file_location('a4_idt',script)
        cli = importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
        source = self.root/'input.fa'
        source.write_text('>target|candidate=C1|P1\nACGT\n>target|candidate=C1|P2\nTGCA\n')
        record_export(source.with_suffix('.fa.provenance.json'),{'export_sha256':'0'*64})
        for debug in (False,True):
            output = io.StringIO()
            with redirect_stderr(output):
                code = cli.main([str(source),'--format','csv','--output',str(self.root/'plate')]+(['--debug'] if debug else []))
            self.assertEqual(code,1)
            self.assertIn('Verify the source FASTA',output.getvalue())
            self.assertEqual('Traceback' in output.getvalue(),debug)
        self.assertFalse((self.root/'plate_manifest.csv').exists())


if __name__ == '__main__': unittest.main()
