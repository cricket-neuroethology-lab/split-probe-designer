"""Typed Primer3 persistence in the existing F6 candidate JSON column."""
from __future__ import annotations

from contextlib import contextmanager, closing
import json
import math
import sqlite3

SCHEMA = 'F6_PRIMER3_MEASUREMENTS_V1'
PARENT_SCHEMA = 'F6_PRIMER3_PARENT_V1'
TM_FIELDS = ('base_left_tm', 'base_right_tm')
STRUCTURE_FIELDS = (
    'base_left_self_any_th', 'base_left_self_end_th', 'base_left_hairpin_th',
    'base_right_self_any_th', 'base_right_self_end_th', 'base_right_hairpin_th',
    'base_pair_compl_any_th', 'base_pair_compl_end_th',
)
FIELDS = TM_FIELDS + STRUCTURE_FIELDS
MAX_METADATA_BYTES = 65536


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Invalid Primer3 {name}')


def _flag(value):
    if value is not None and (type(value) not in (int, bool) or value not in (0, 1)):
        raise ValueError('Invalid Primer3 validity flag')


def validate_row(row, valid_metric):
    for key in ('candidate_id', 'target_id', 'anchor_id', 'left_probe_seq',
                'right_probe_seq', 'left_augmented_seq', 'right_augmented_seq'):
        _text(row[key], key)
    for key in ('eval_message', 'primer3_profile_id', 'adaptor_5p_asset_id', 'adaptor_3p_asset_id'):
        if not isinstance(row[key], str):
            raise ValueError(f'Invalid Primer3 {key}')
    if row['pair_scope'] != 'within_candidate_only':
        raise ValueError('Invalid Primer3 pair scope')
    if type(row['screen_pass']) is not int or row['screen_pass'] not in (0, 1):
        raise ValueError('Invalid Primer3 screen flag')
    for key in FIELDS:
        if row[key] is not None and type(row[key]) not in (int, float):
            raise ValueError(f'Invalid Primer3 measurement type: {key}')
    penalty = row['primer3_penalty']
    if type(penalty) not in (int, float) or not math.isfinite(penalty):
        raise ValueError('Invalid finite Primer3 penalty')
    tm_flag, metric_flag = row.get('primer3_tm_valid'), row.get('primer3_metrics_valid')
    _flag(tm_flag)
    _flag(metric_flag)
    status = row['eval_status']
    # Mirror only the producer's validation order, not its scientific parameters.
    if status in ('skipped_screen_fail', 'error'):
        expected_screen = int(status == 'error')
        valid = (row['screen_pass'] == expected_screen and tm_flag is None
                 and metric_flag is None and all(row[key] is None for key in FIELDS))
    else:
        missing_tm = any(row[key] is None for key in TM_FIELDS)
        tm_valid = all(valid_metric(row[key]) for key in TM_FIELDS)
        metrics_valid = all(valid_metric(row[key]) for key in STRUCTURE_FIELDS)
        expected = ('constraint_failed' if missing_tm else 'invalid_primer3_tm' if not tm_valid
                    else 'invalid_primer3_metric' if not metrics_valid else 'completed')
        expected_tm = None if missing_tm else tm_valid
        expected_metrics = None if missing_tm or not tm_valid else metrics_valid
        valid = (row['screen_pass'] == 1 and status == expected
                 and tm_flag == expected_tm and metric_flag == expected_metrics)
    expected_penalty = round(sum(float(row[key]) for key in STRUCTURE_FIELDS), 4) if status == 'completed' and valid else 0.0
    if not valid or penalty != expected_penalty:
        raise ValueError('Contradictory Primer3 status, validity flags or penalty')


def _measurement(value):
    if value is None:
        return {'kind': 'NULL'}
    if math.isnan(value):
        return {'kind': 'NAN'}
    if math.isinf(value):
        return {'kind': 'POS_INF' if value > 0 else 'NEG_INF'}
    return {'kind': 'FINITE', 'value': value}


def prepare_batch(rows, run_id, valid_metric, diagnostics=None):
    _text(run_id, 'run_id')
    normalized, metadata, seen = [], [], set()
    for row in rows:
        validate_row(row, valid_metric)
        candidate = row['candidate_id']
        if candidate in seen:
            raise ValueError('Duplicate Primer3 candidate in batch')
        seen.add(candidate)
        payload = dict(schema=SCHEMA, run_id=run_id, candidate_id=candidate,
                       target_id=row['target_id'], measurements={key: _measurement(row[key]) for key in FIELDS})
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
        if len(encoded.encode()) > MAX_METADATA_BYTES:
            raise ValueError('Primer3 diagnostic metadata exceeds bound')
        copy = dict(row)
        for key in FIELDS:
            if payload['measurements'][key]['kind'] in ('NAN', 'POS_INF', 'NEG_INF'):
                copy[key] = None
        normalized.append(copy)
        metadata.append(encoded)
    if diagnostics is not None:
        if not isinstance(diagnostics, list) or len(diagnostics) != len(metadata):
            raise ValueError('Missing or extra Primer3 diagnostic record')
        for supplied, expected in zip(diagnostics, metadata):
            if decode_metadata(supplied) != decode_metadata(expected):
                raise ValueError('Primer3 diagnostic tag does not match original measurement')
    return normalized, metadata


def decode_metadata(text):
    if not isinstance(text, str) or len(text.encode()) > MAX_METADATA_BYTES:
        raise ValueError('Invalid Primer3 diagnostic metadata size/type')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate Primer3 diagnostic key')
            result[key] = value
        return result
    def constant(value):
        raise ValueError(f'Untagged nonfinite JSON value: {value}')
    payload = json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    if not isinstance(payload, dict) or set(payload) != {'schema', 'run_id', 'candidate_id', 'target_id', 'measurements'}:
        raise ValueError('Invalid Primer3 diagnostic schema')
    if payload['schema'] != SCHEMA:
        raise ValueError('Unsupported Primer3 diagnostic schema')
    for key in ('run_id', 'candidate_id', 'target_id'):
        _text(payload[key], key)
    measurements = payload['measurements']
    if not isinstance(measurements, dict) or set(measurements) != set(FIELDS):
        raise ValueError('Missing or extra Primer3 diagnostic field')
    for entry in measurements.values():
        if not isinstance(entry, dict):
            raise ValueError('Invalid Primer3 tag')
        kind = entry.get('kind')
        if kind == 'FINITE':
            value = entry.get('value')
            if set(entry) != {'kind', 'value'} or type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError('Invalid finite Primer3 tag')
        elif kind not in ('NULL', 'NAN', 'POS_INF', 'NEG_INF') or set(entry) != {'kind'}:
            raise ValueError('Invalid nonfinite/NULL Primer3 tag')
    return payload


@contextmanager
def batch_transaction(conn):
    if not conn.in_transaction:
        conn.execute('BEGIN')
    conn.execute('SAVEPOINT primer3_batch')
    try:
        yield
    except Exception:
        if conn.in_transaction:
            conn.execute('ROLLBACK TO primer3_batch')
            conn.execute('RELEASE primer3_batch')
        raise
    conn.execute('RELEASE primer3_batch')


def verify_database(root, run_id, artifacts):
    identity_path = root / 'run_identity.json'
    if not identity_path.is_file():
        return 'LEGACY_ORIGIN_UNKNOWN'
    identity = json.loads(identity_path.read_text())
    marker = identity.get('primer3_diagnostic_contract')
    if marker is None:
        return 'LEGACY_ORIGIN_UNKNOWN'
    if marker != SCHEMA or identity.get('run_id') != run_id or 'run_identity.json' not in artifacts:
        raise ValueError('Invalid Primer3 diagnostic run linkage')
    db = root / 'run_db.sqlite3'
    if not db.exists():
        if identity.get('run_status') == 'failed':
            return 'NOT_REACHED'
        raise ValueError('Required Primer3 database is missing')
    if 'run_db.sqlite3' not in artifacts:
        raise ValueError('Primer3 database is not manifest-bound')
    from split_probe_designer.jobs.design_run_stub import _is_valid_primer3_metric
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        parent_marker = identity.get('primer3_parent_contract')
        if parent_marker not in (None, PARENT_SCHEMA):
            raise ValueError('Unsupported Primer3 parent contract')
        parent_table = 'child_candidate' in tables
        measurement_count = (conn.execute('SELECT count(*) FROM candidate_primer3_eval').fetchone()[0]
                             if 'candidate_primer3_eval' in tables else 0)
        parent_available = parent_table and conn.execute(
            'SELECT EXISTS(SELECT 1 FROM child_candidate)').fetchone()[0]
        if parent_marker == PARENT_SCHEMA:
            if not parent_table or 'provenance_run_identity' not in tables:
                raise ValueError('Required Primer3 candidate ancestry tables are missing')
            declared = {row[0] for row in conn.execute('SELECT run_id FROM provenance_run_identity')}
            if declared not in (set(), {run_id}) or (measurement_count and declared != {run_id}):
                raise ValueError('Primer3 parent run identity mismatch')
        parent_status = ('VERIFIED' if parent_marker == PARENT_SCHEMA or parent_available
                         else 'LEGACY_PARENT_UNKNOWN')
        metadata = {row['candidate_id']: row for row in conn.execute(
            'SELECT candidate_id,target_id,primer3_summary_json FROM provenance_candidate_trace WHERE run_id=?', (run_id,))}
        seen = set()
        for stored in conn.execute('SELECT * FROM candidate_primer3_eval'):
            row = dict(stored)
            candidate = row['candidate_id']
            if candidate not in metadata:
                raise ValueError('Required Primer3 diagnostic record is missing')
            record = metadata[candidate]
            payload = decode_metadata(record['primer3_summary_json'])
            if (payload['run_id'] != run_id or payload['candidate_id'] != candidate
                    or payload['target_id'] != row['target_id'] or record['target_id'] != row['target_id']):
                raise ValueError('Primer3 candidate/run/target linkage mismatch')
            if parent_marker == PARENT_SCHEMA or parent_available:
                parent = conn.execute(
                    'SELECT target_id,anchor_id FROM child_candidate WHERE candidate_id=?',
                    (candidate,),
                ).fetchone()
                if parent is None:
                    raise ValueError('Primer3 diagnostic candidate parent is missing')
                if (row['target_id'], row['anchor_id']) != tuple(parent):
                    raise ValueError('Primer3 diagnostic target/anchor parent mismatch')
            for key, entry in payload['measurements'].items():
                kind = entry['kind']
                if kind == 'FINITE':
                    if row[key] is None or type(row[key]) not in (int, float) or row[key] != entry['value']:
                        raise ValueError('Finite Primer3 value/tag mismatch')
                else:
                    if row[key] is not None:
                        raise ValueError('Nonfinite/NULL Primer3 SQL value must be NULL')
                    row[key] = {'NULL': None, 'NAN': math.nan, 'POS_INF': math.inf, 'NEG_INF': -math.inf}[kind]
            validate_row(row, _is_valid_primer3_metric)
            seen.add(candidate)
        for candidate, record in metadata.items():
            if candidate not in seen and record['primer3_summary_json'] != '{}':
                raise ValueError('Orphan Primer3 diagnostic record')
    return parent_status
