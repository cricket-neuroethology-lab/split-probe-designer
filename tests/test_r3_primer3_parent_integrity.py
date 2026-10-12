import json
from pathlib import Path
import tempfile
import unittest

from split_probe_designer.jobs import design_run_stub as w
from split_probe_designer.primer3_diagnostics import PARENT_SCHEMA, SCHEMA
from split_probe_designer.provenance import ProvenanceError, atomic_json, finalize_run, verify_run
from tests.test_r3_primer3_persistence import finite_row


class Primer3ParentIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conn = w._initialize_run_db(self.root/'run_db.sqlite3'); self.addCleanup(self.conn.close)
        columns = [row[1] for row in self.conn.execute('PRAGMA table_info(provenance_run_identity)')]
        values = ['r' if name == 'run_id' else 'x' for name in columns]
        self.conn.execute('INSERT INTO provenance_run_identity ('+','.join(columns)+') VALUES ('+
                          ','.join('?' for _ in columns)+')', values)

    def child(self, candidate, target='t', anchor='a'):
        columns = self.conn.execute('PRAGMA table_info(child_candidate)').fetchall()
        values = {column[1]: 0 if column[2] in ('INTEGER','REAL') else '' for column in columns}
        values.update(candidate_id=candidate,target_id=target,anchor_id=anchor)
        self.conn.execute('INSERT INTO child_candidate ('+','.join(values)+') VALUES ('+
                          ','.join('?' for _ in values)+')', list(values.values()))

    def counts(self):
        return tuple(self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                     for table in ('candidate_primer3_eval','provenance_candidate_trace'))

    def test_production_parent_guard_and_full_batch_validation(self):
        self.child('c1'); self.child('c2'); self.conn.commit()
        w._insert_candidate_primer3_rows(self.conn,[finite_row('c1')],run_id='r')
        self.assertEqual(self.counts(),(1,1)); self.conn.rollback()
        for name,row in (
            ('missing',finite_row('absent')),
            ('target',dict(finite_row('c2'),target_id='wrong')),
            ('anchor',dict(finite_row('c2'),anchor_id='wrong')),
        ):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'parent'):
                w._insert_candidate_primer3_rows(self.conn,[finite_row('c1'),row],run_id='r')
            self.assertEqual(self.counts(),(0,0))

    def test_empty_production_and_explicit_standalone_boundaries(self):
        with self.assertRaisesRegex(ValueError,'parent is missing'):
            w._insert_candidate_primer3_rows(self.conn,[finite_row()],run_id='r')
        with self.assertRaisesRegex(ValueError,'standalone mode'):
            w._insert_candidate_primer3_rows(self.conn,[finite_row()],run_id='r',standalone=True)
        self.conn.rollback()
        self.conn.execute('DELETE FROM provenance_run_identity')
        w._insert_candidate_primer3_rows(self.conn,[finite_row()],run_id='standalone',standalone=True)
        self.assertEqual(self.counts(),(1,1))

    def test_wrong_run_and_sql_abort_preserve_caller_work(self):
        self.child('c1'); self.child('c2')
        self.conn.execute('CREATE TABLE caller(value INTEGER)'); self.conn.execute('INSERT INTO caller VALUES (7)')
        with self.assertRaisesRegex(ValueError,'run identity'):
            w._insert_candidate_primer3_rows(self.conn,[finite_row('c1')],run_id='other')
        self.conn.execute("CREATE TEMP TRIGGER fail_tag BEFORE INSERT ON provenance_candidate_trace WHEN (SELECT count(*) FROM provenance_candidate_trace)>0 BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(Exception):
            w._insert_candidate_primer3_rows(self.conn,[finite_row('c1'),finite_row('c2')],run_id='r')
        self.assertEqual(self.counts(),(0,0)); self.assertEqual(self.conn.execute('SELECT count(*) FROM caller').fetchone()[0],1)

    def test_failed_run_before_primer3_rows_remains_verifiable(self):
        self.conn.execute('DELETE FROM provenance_run_identity'); self.conn.commit()
        self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        atomic_json(self.root/'run_identity.json',dict(run_id='r',run_status='failed',primer3_diagnostic_contract=SCHEMA,primer3_parent_contract=PARENT_SCHEMA))
        finalize_run(self.root,run_id='r',status='failed')
        self.assertEqual(verify_run(self.root)['primer3_diagnostics'],'VERIFIED')

    def finalize_valid(self):
        self.child('c')
        w._insert_candidate_primer3_rows(self.conn,[finite_row('c')],run_id='r')
        self.conn.commit(); self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        atomic_json(self.root/'run_identity.json',dict(run_id='r',run_status='completed',primer3_diagnostic_contract=SCHEMA,primer3_parent_contract=PARENT_SCHEMA))
        finalize_run(self.root,run_id='r',status='completed')
        self.assertEqual(verify_run(self.root)['primer3_diagnostics'],'VERIFIED')

    def test_f6_rejects_self_consistent_orphan(self):
        self.finalize_valid()
        payload=json.loads(self.conn.execute('SELECT primer3_summary_json FROM provenance_candidate_trace').fetchone()[0])
        payload['candidate_id']='orphan'
        self.conn.execute("UPDATE candidate_primer3_eval SET candidate_id='orphan'")
        self.conn.execute("UPDATE provenance_candidate_trace SET candidate_id='orphan',primer3_summary_json=?",(json.dumps(payload),))
        self.conn.commit(); self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        with self.assertRaises(ProvenanceError): finalize_run(self.root,run_id='r',status='completed')

    def test_f6_rejects_parent_target_anchor_mismatch(self):
        self.finalize_valid()
        self.conn.execute("UPDATE child_candidate SET anchor_id='wrong'")
        self.conn.commit(); self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        with self.assertRaises(ProvenanceError): finalize_run(self.root,run_id='r',status='completed')


if __name__ == '__main__': unittest.main()
