import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from split_probe_designer import primer3_diagnostics as d
from split_probe_designer.jobs import design_run_stub as w
from split_probe_designer.provenance import atomic_json, finalize_run, verify_run, ProvenanceError


def finite_row(candidate='c'):
    row = dict(candidate_id=candidate, target_id='t', anchor_id='a',
               pair_scope='within_candidate_only', screen_pass=1, eval_status='completed',
               eval_message='completed', primer3_profile_id='', adaptor_5p_asset_id='',
               adaptor_3p_asset_id='', left_probe_seq='ACGT'*6, right_probe_seq='TGCA'*6,
               left_augmented_seq='ACGT'*6, right_augmented_seq='TGCA'*6,
               primer3_penalty=0.0, primer3_metrics_valid=True, primer3_tm_valid=True)
    row.update({key: 55.0 if key in d.TM_FIELDS else 0.0 for key in d.FIELDS})
    return row


def producer_row(field, value):
    row = finite_row()
    mapping = dict(zip(d.FIELDS, (
        'PRIMER_LEFT_0_TM', 'PRIMER_RIGHT_0_TM', 'PRIMER_LEFT_0_SELF_ANY_TH',
        'PRIMER_LEFT_0_SELF_END_TH', 'PRIMER_LEFT_0_HAIRPIN_TH', 'PRIMER_RIGHT_0_SELF_ANY_TH',
        'PRIMER_RIGHT_0_SELF_END_TH', 'PRIMER_RIGHT_0_HAIRPIN_TH',
        'PRIMER_PAIR_0_COMPL_ANY_TH', 'PRIMER_PAIR_0_COMPL_END_TH')))
    record = {mapping[key]: str(row[key]) for key in d.FIELDS}
    record[mapping[field]] = '' if value is None else str(value)
    child = dict(candidate_id='c', target_id='t', anchor_id='a', left_seq=row['left_probe_seq'], right_seq=row['right_probe_seq'])
    evaluation = dict(candidate_id='c', target_id='t', anchor_id='a', blast_screen_pass=1)
    with patch.object(w, '_run_primer3_boulder_records', return_value={'BASE::c': record}), patch.object(w, '_resolve_primer3_core_executable', return_value='/unused/primer3'):
        rows, _ = w._build_candidate_primer3_rows(run_context={}, child_rows=[child], candidate_eval_rows=[evaluation], emit=lambda *args: None)
    return rows[0]


class Primer3PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conn = w._initialize_run_db(self.root/'run_db.sqlite3');self.addCleanup(self.conn.close)

    def insert(self, rows, **kwargs):
        kwargs.setdefault('standalone', True)
        w._insert_candidate_primer3_rows(self.conn, rows, run_id='r', **kwargs)

    def counts(self):
        return tuple(self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('candidate_primer3_eval','provenance_candidate_trace'))

    def checkpoint(self):
        self.conn.commit();self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')

    def finalize(self):
        atomic_json(self.root/'run_identity.json',dict(run_id='r',run_status='completed',primer3_diagnostic_contract=d.SCHEMA))
        self.checkpoint()
        return finalize_run(self.root,run_id='r',status='completed')

    def test_each_producer_diagnostic_field_and_kind(self):
        for field in d.FIELDS:
            for value,kind in ((math.nan,'NAN'),(math.inf,'POS_INF'),(-math.inf,'NEG_INF')):
                with self.subTest(field=field,kind=kind):
                    row=producer_row(field,value)
                    self.assertTrue(row['eval_status'].startswith('invalid_primer3_'))
                    self.insert([row])
                    self.assertIsNone(self.conn.execute('SELECT '+field+' FROM candidate_primer3_eval').fetchone()[0])
                    payload=d.decode_metadata(self.conn.execute('SELECT primer3_summary_json FROM provenance_candidate_trace').fetchone()[0])
                    self.assertEqual(payload['measurements'][field],{'kind':kind})
                    self.assertEqual(payload['run_id'],'r')
                    self.assertEqual(payload['candidate_id'],'c')
                    self.conn.rollback()

    def test_missing_null_and_finite_sentinel_remain_distinct(self):
        for field in d.FIELDS:
            for value in (None,-1.7976931348623157e308):
                row=producer_row(field,value);self.insert([row])
                payload=d.decode_metadata(self.conn.execute('SELECT primer3_summary_json FROM provenance_candidate_trace').fetchone()[0])
                self.assertEqual(payload['measurements'][field]['kind'],'NULL' if value is None else 'FINITE')
                self.assertEqual(self.conn.execute('SELECT '+field+' FROM candidate_primer3_eval').fetchone()[0],value)
                self.conn.rollback()

    def test_constraint_failed_can_retain_other_nonfinite_diagnostics(self):
        row=producer_row('base_left_tm',None);row['base_right_tm']=math.inf
        self.insert([row]);self.finalize()
        self.assertEqual(verify_run(self.root)['primer3_diagnostics'],'LEGACY_PARENT_UNKNOWN')

    def test_native_validity_bool_and_negative_finite_metric(self):
        row=finite_row();row['base_left_self_any_th']=-2.0;row['primer3_penalty']=-2.0
        self.insert([row]);self.assertEqual(self.counts(),(1,1))
        self.conn.rollback()
        row['base_left_tm']=125.0
        self.insert([row])  # Tm/penalty are not universal 0..100 scores.

    def test_empty_batch_and_no_caller_commit(self):
        self.insert([]);self.assertFalse(self.conn.in_transaction)
        self.insert([finite_row()]);self.assertTrue(self.conn.in_transaction)
        self.conn.rollback();self.assertEqual(self.counts(),(0,0))

    def test_missing_required_fields_and_wrong_types(self):
        base=finite_row()
        for key in base:
            if key.endswith('_valid'):continue
            row=dict(base);del row[key]
            with self.subTest(key=key),self.assertRaises((KeyError,ValueError)):self.insert([base,row])
            self.assertEqual(self.counts(),(0,0))
        for key in d.FIELDS+('primer3_penalty',):
            for value in (True,'55',math.nan,math.inf,-math.inf):
                row=dict(base,**{key:value})
                with self.subTest(key=key,value=value),self.assertRaises(ValueError):self.insert([base,row])
                self.assertEqual(self.counts(),(0,0))

    def test_status_identity_flags_and_duplicate_refusal(self):
        base=finite_row()
        for key,value in [('candidate_id',None),('candidate_id',' '),('target_id',2),('anchor_id',''),
                          ('screen_pass',True),('screen_pass',2),('eval_status','pending'),
                          ('eval_status','invalid_primer3_tm'),('primer3_tm_valid',False),
                          ('primer3_tm_valid',1.0),('primer3_metrics_valid',None),('pair_scope','other'),('primer3_penalty',1.0)]:
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):self.insert([base,dict(base,**{key:value})])
            self.assertEqual(self.counts(),(0,0))
        with self.assertRaises(ValueError):self.insert([base,base])
        self.insert([base])
        with self.assertRaises(ValueError):self.insert([base])
        self.assertEqual(self.counts(),(1,1))

    def test_tags_missing_extra_duplicate_wrong_linkage(self):
        row=producer_row('base_left_tm',math.nan)
        _,encoded=d.prepare_batch([row],'r',w._is_valid_primer3_metric)
        for change in ('missing','extra','candidate','run','field','kind','finite_bool','duplicate_key','truncated'):
            payload=json.loads(encoded[0])
            if change=='missing':del payload['measurements']['base_left_tm']
            elif change=='extra':payload['measurements']['extra']={'kind':'NULL'}
            elif change=='candidate':payload['candidate_id']='other'
            elif change=='run':payload['run_id']='other'
            elif change=='field':payload['measurements']['base_left_tm']={'kind':'NULL'}
            elif change=='kind':payload['measurements']['base_left_tm']={'kind':'NaN'}
            elif change=='finite_bool':payload['measurements']['base_right_tm']={'kind':'FINITE','value':True}
            text=json.dumps(payload)
            if change=='duplicate_key':text=text.replace('"schema":','"schema":"duplicate","schema":',1)
            if change=='truncated':text=text[:-5]
            with self.subTest(change=change),self.assertRaises(ValueError):self.insert([row],diagnostics=[text])
            self.assertEqual(self.counts(),(0,0))
        for supplied in ([],encoded*2):
            with self.assertRaises(ValueError):self.insert([row],diagnostics=supplied)

    def test_sql_and_metadata_abort_are_atomic(self):
        self.conn.execute('CREATE TABLE caller (value INTEGER)')
        for table in ('candidate_primer3_eval','provenance_candidate_trace'):
            self.conn.execute('INSERT INTO caller VALUES (7)')
            self.conn.execute('CREATE TEMP TRIGGER injected BEFORE INSERT ON '+table+' WHEN (SELECT count(*) FROM '+table+")>0 BEGIN SELECT RAISE(ABORT,'injected'); END")
            with self.assertRaises(sqlite3.IntegrityError):self.insert([finite_row('c1'),finite_row('c2')])
            self.assertEqual(self.counts(),(0,0));self.assertEqual(self.conn.execute('SELECT count(*) FROM caller').fetchone()[0],1)
            self.conn.execute('DROP TRIGGER injected');self.conn.rollback()

    def test_existing_run_and_trace_identity_must_match(self):
        columns = self.conn.execute('PRAGMA table_info(provenance_run_identity)').fetchall()
        names = [column[1] for column in columns]
        self.conn.execute('INSERT INTO provenance_run_identity ('+','.join(names)+') VALUES ('+
                          ','.join('?' for _ in names)+')', ['wrong' for _ in names])
        with self.assertRaisesRegex(ValueError, 'standalone mode'):self.insert([finite_row()])
        self.assertEqual(self.counts(), (0,0));self.conn.rollback()
        self.conn.execute("INSERT INTO provenance_candidate_trace (run_id,candidate_id,target_id,trace_status) VALUES ('r','c','wrong','existing')")
        with self.assertRaisesRegex(ValueError, 'target identity'):self.insert([finite_row()])
        self.assertEqual(self.counts(), (0,1))

    def test_manifest_reopen_idempotence_missing_and_semantic_tamper(self):
        self.insert([producer_row('base_left_tm',math.nan)]);first=self.finalize()
        self.assertEqual(first,self.finalize())
        self.assertEqual(verify_run(self.root)['primer3_diagnostics'],'LEGACY_PARENT_UNKNOWN')
        original=self.conn.execute('SELECT primer3_summary_json FROM provenance_candidate_trace').fetchone()[0]
        for value in ('{}',original[:-5],original.replace('"run_id":"r"','"run_id":"wrong"')):
            self.conn.execute('UPDATE provenance_candidate_trace SET primer3_summary_json=?',(value,));self.checkpoint()
            with self.assertRaises(ProvenanceError):verify_run(self.root)
            with self.assertRaises(ProvenanceError):finalize_run(self.root,run_id='r',status='completed')
            self.conn.execute('UPDATE provenance_candidate_trace SET primer3_summary_json=?',(original,));self.checkpoint();self.finalize()
        self.conn.execute('DELETE FROM provenance_candidate_trace');self.checkpoint()
        with self.assertRaises(ProvenanceError):self.finalize()

    def test_legacy_unknown_keeps_infinity_and_null(self):
        row=finite_row();row['base_left_tm']=math.inf;row['base_right_tm']=None
        w._insert_candidate_primer3_values(self.conn,[row]);self.checkpoint()
        finalize_run(self.root,run_id='old',status='completed')
        self.assertEqual(verify_run(self.root)['primer3_diagnostics'],'LEGACY_ORIGIN_UNKNOWN')
        self.assertEqual(self.conn.execute('SELECT base_left_tm,base_right_tm FROM candidate_primer3_eval').fetchone(),(math.inf,None))
        from split_probe_designer.ui.tabs import results_tab
        with patch.object(results_tab, 'get_run_output_dir', return_value=str(self.root)):
            records = results_tab.ResultsTab._read_primer3_rows(None, 'unused', 'old')
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['base_left_tm'], math.inf)
        self.assertIsNone(records[0]['base_right_tm'])


if __name__=='__main__':unittest.main()
