"""New-write guards; historical readers and scientific producers are unchanged."""
import math
import sqlite3
import tempfile
import unittest
from functools import partial
from pathlib import Path

from split_probe_designer.jobs import design_run_stub as w


def fixtures():
    identity = dict(candidate_id='c', target_id='t', anchor_id='a')
    evaluation = dict(identity, left_len_nt=23, right_len_nt=27,
                      pass_cheap=1, pass_pair=1, screening_eligible=1,
                      screening_complete=1, bowtie_hit_count=1,
                      bowtie_full_length_hit_count=1, tile_screen_pass=1,
                      left_safe_max_len_nt=23, right_safe_max_len_nt=27,
                      left_shortest_hit_count=1, right_shortest_hit_count=1,
                      left_longest_hit_count=1, right_longest_hit_count=1,
                      left_screen_pass=1, right_screen_pass=1,
                      blast_screen_pass=1, aggregate_hit_count=1,
                      min_mismatch_count=None, off_target_risk_flag=0)
    tile = dict(identity, tile_group_id='a__TILE', left_len_nt=23,
                right_len_nt=27, gap_nt=2, tile_len_nt=52, tile_hit_count=1,
                tile_pass=1, screening_status='accept_tile')
    half = dict(half_group_id='a__L', target_id='t', anchor_id='a', query_side='L',
                shortest_len_nt=23, longest_len_nt=27, shortest_hit_count=1,
                shortest_pass=1, longest_hit_count=1, longest_pass=1,
                safe_max_len_nt=27, backoff_test_count=0,
                screening_stage='direct_all_lengths', screening_status='direct_assessed')
    raw = dict(tool='blastn', query_id='c__L', candidate_id='c', query_side='L',
               reference_name='ref', position_1based=3, position_0based=2,
               end_1based=25, strand='+', mapq=None, cigar=None,
               alignment_length=23, percent_identity=100.0, mismatch_count=0,
               gapopen_count=0, query_start_1based=1, query_end_1based=23,
               evalue=0.0, bitscore=45.0, full_length_match=1)
    return {
        'search_hit_raw': (partial(w._insert_search_hit_records, standalone=True), raw, 'percent_identity'),
        'candidate_eval': (partial(w._insert_candidate_eval_rows, standalone=True), evaluation, 'aggregate_hit_count'),
        'tile_bowtie_screen': (partial(w._insert_tile_bowtie_screen_rows, standalone=True), tile, 'tile_hit_count'),
        'half_blast_screen': (partial(w._insert_half_blast_screen_rows, standalone=True), half, 'shortest_hit_count'),
    }


class WriterBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = w._initialize_run_db(Path(self.tmp.name)/'run.sqlite3')
        self.addCleanup(self.conn.close)

    def count(self, table):
        return self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]

    def test_production_mode_requires_declared_parent(self):
        production_writers = {
            'search_hit_raw': w._insert_search_hit_records,
            'candidate_eval': w._insert_candidate_eval_rows,
            'tile_bowtie_screen': w._insert_tile_bowtie_screen_rows,
            'half_blast_screen': w._insert_half_blast_screen_rows,
        }
        for table, writer in production_writers.items():
            row = fixtures()[table][1]
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, 'parent is missing'):
                writer(self.conn, [row])
            self.assertEqual(self.count(table), 0)

    def test_valid_empty_and_conflict_contract(self):
        for table, (writer, row, _) in fixtures().items():
            with self.subTest(table=table):
                writer(self.conn, [])
                self.assertEqual(self.count(table), 0)
                writer(self.conn, [row, dict(row)])
                writer(self.conn, [row])
                self.assertEqual(self.count(table), 3 if table == 'search_hit_raw' else 1)
                self.conn.rollback()
                self.assertEqual(self.count(table), 0)

    def test_invalid_middle_batch_has_no_mutation(self):
        for table, (writer, row, field) in fixtures().items():
            for value in (None, math.nan, math.inf, -math.inf, True, '1', -2):
                with self.subTest(table=table, value=value):
                    bad = dict(row, **{field: value})
                    # Raw percent identity is legitimately optional.
                    if table == 'search_hit_raw' and value is None:
                        writer(self.conn, [bad]);self.conn.rollback();continue
                    with self.assertRaises(ValueError):
                        writer(self.conn, [row, bad, row])
                    self.assertEqual(self.count(table), 0)

    def test_missing_fields_are_batch_atomic(self):
        for table, (writer, row, _) in fixtures().items():
            for field in row:
                with self.subTest(table=table, field=field):
                    bad = dict(row);del bad[field]
                    with self.assertRaises(KeyError):writer(self.conn, [row, bad])
                    self.assertEqual(self.count(table), 0)

    def test_bool_is_not_an_identifier_count_or_measurement(self):
        for table, (writer, row, _) in fixtures().items():
            for field in row:
                with self.subTest(table=table, field=field):
                    with self.assertRaises(ValueError):writer(self.conn, [row, dict(row, **{field: True})])
                    self.assertEqual(self.count(table), 0)

    def test_null_identity_and_measurement_contract(self):
        for table, (writer, row, _) in fixtures().items():
            optional = set()
            if table == 'search_hit_raw':
                optional = set(row) - {'tool', 'query_id', 'candidate_id', 'query_side', 'reference_name', 'full_length_match'}
            elif table == 'candidate_eval':optional = {'min_mismatch_count'}
            for field in row:
                if field in optional:continue
                with self.subTest(table=table, field=field):
                    with self.assertRaises(ValueError):writer(self.conn, [row, dict(row, **{field: None})])
                    self.assertEqual(self.count(table), 0)

    def test_sql_midbatch_preserves_callers_transaction(self):
        self.conn.execute('CREATE TABLE caller_state (v INTEGER)')
        for table, (writer, row, _) in fixtures().items():
            with self.subTest(table=table):
                self.conn.execute('INSERT INTO caller_state VALUES (42)')
                self.conn.execute('CREATE TEMP TRIGGER injected BEFORE INSERT ON '+table+
                                  " WHEN (SELECT count(*) FROM "+table+") > 0 BEGIN SELECT RAISE(ABORT, 'fault'); END")
                with self.assertRaises(sqlite3.IntegrityError):writer(self.conn, [row, row])
                self.assertEqual(self.count(table), 0)
                self.assertEqual(self.count('caller_state'), 1)
                self.assertTrue(self.conn.in_transaction)
                self.conn.execute('DROP TRIGGER injected')
                self.conn.rollback()

    def test_direct_call_does_not_commit(self):
        for table, (writer, row, _) in fixtures().items():
            writer(self.conn, [row])
            self.assertTrue(self.conn.in_transaction)
            self.conn.rollback()
            self.assertEqual(self.count(table), 0)

    def test_optional_raw_fields_zero_percent_and_reverse_alignment(self):
        writer, row, _ = fixtures()['search_hit_raw']
        optional = {key: None for key in ('position_1based', 'position_0based', 'end_1based',
                    'strand', 'mapq', 'cigar', 'alignment_length', 'percent_identity',
                    'mismatch_count', 'gapopen_count', 'query_start_1based',
                    'query_end_1based', 'evalue', 'bitscore')}
        writer(self.conn, [dict(row, **optional), dict(row, percent_identity=0.0),
                           dict(row, strand='-', end_1based=1)])
        self.assertEqual(self.count('search_hit_raw'), 3)

    def test_invalid_raw_coordinates_and_strand(self):
        writer, row, _ = fixtures()['search_hit_raw']
        for field, value in [('position_1based', 0), ('position_0based', -1),
                             ('strand', '?'), ('percent_identity', 101),
                             ('evalue', -1), ('position_0based', 9)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                writer(self.conn, [dict(row, **{field: value})])

    def test_real_parser_adapter_strand_vocabulary(self):
        child = {'c': {'left_len_nt': 23, 'right_len_nt': 23}}
        for strand, start, end in [('plus', 3, 25), ('minus', 25, 3)]:
            path = Path(self.tmp.name)/'blast.tsv'
            path.write_text(f'c__L\tref\t{start}\t{end}\t{strand}\t23\t100\t0\t0\t1\t23\t0\t45\n')
            hits, _ = w._parse_blast_hits_tsv(path)
            rows = w._build_search_hit_records(tool='blast_short', hits=hits, child_by_candidate=child)
            w._insert_search_hit_records(self.conn, rows, standalone=True)
        path = Path(self.tmp.name)/'bowtie.sam'
        path.write_text('c__L\t16\tref\t3\t42\t23M\t*\t0\t0\t'+'A'*23+'\t*\tNM:i:0\n')
        hits, _ = w._parse_bowtie2_sam(path)
        rows = w._build_search_hit_records(tool='bowtie2', hits=hits, child_by_candidate=child)
        w._insert_search_hit_records(self.conn, rows, standalone=True)
        self.assertEqual(self.count('search_hit_raw'), 3)

    def test_pending_and_unmeasured_sentinels(self):
        f = fixtures()
        writer, row, _ = f['tile_bowtie_screen']
        writer(self.conn, [dict(row, screening_status='pending', tile_hit_count=-1, tile_pass=0)])
        writer, row, _ = f['half_blast_screen']
        writer(self.conn, [dict(row, screening_stage='pending', screening_status='pending',
                               shortest_hit_count=-1, longest_hit_count=-1,
                               shortest_pass=0, longest_pass=0, safe_max_len_nt=0)])
        writer, row, _ = f['candidate_eval']
        writer(self.conn, [dict(row, pass_pair=0, screening_eligible=0,
                               screening_complete=0, blast_screen_pass=0,
                               left_shortest_hit_count=-1, right_longest_hit_count=-1)])

    def test_status_and_relationship_contradictions(self):
        changes = {'candidate_eval': [('blast_screen_pass', 0), ('screening_eligible', 0),
                                      ('aggregate_hit_count', 9), ('bowtie_full_length_hit_count', 2),
                                      ('off_target_risk_flag', 1)],
                   'tile_bowtie_screen': [('tile_len_nt', 50), ('tile_pass', 0), ('screening_status', 'bogus')],
                   'half_blast_screen': [('query_side', 'X'), ('safe_max_len_nt', 30), ('shortest_len_nt', 28), ('screening_status', 'bogus')]}
        for table, mutations in changes.items():
            writer, row, _ = fixtures()[table]
            for key, value in mutations:
                with self.subTest(table=table, key=key), self.assertRaises(ValueError):
                    writer(self.conn, [dict(row, **{key: value})])

    def test_half_summary_does_not_reconstruct_scientific_policy(self):
        writer, row, _ = fixtures()['half_blast_screen']
        # Limits 1/2/3 and non-monotonic intermediate lengths are legal.
        for count in (0, 1, 2, 3):
            writer(self.conn, [dict(row, shortest_hit_count=count, longest_hit_count=count)])

    def test_cross_target_parent_identity(self):
        # Use a minimal parent row without bypassing the production schema.
        for table, parent_key, writer_table in [('child_candidate', 'candidate_id', 'candidate_eval'),
                                               ('anchor_group', 'anchor_id', 'half_blast_screen')]:
            columns = self.conn.execute('PRAGMA table_info('+table+')').fetchall()
            values = {column[1]: (0 if column[2] in ('INTEGER', 'REAL') else '') for column in columns}
            values.update(target_id='different', anchor_id='a')
            values[parent_key] = 'c' if parent_key == 'candidate_id' else 'a'
            self.conn.execute('INSERT INTO '+table+' ('+','.join(values)+') VALUES ('+
                              ','.join('?' for _ in values)+')', list(values.values()))
            writer = {
                'candidate_eval': w._insert_candidate_eval_rows,
                'half_blast_screen': w._insert_half_blast_screen_rows,
            }[writer_table]
            row = fixtures()[writer_table][1]
            with self.assertRaisesRegex(ValueError, 'identity mismatch'):writer(self.conn, [row])


if __name__ == '__main__':
    unittest.main()
