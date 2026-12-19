"""Versioned, opt-in candidate-local full-oligo eligibility and uncapped reselection.

The production scheduler and cheap score objective are unchanged. Diagnostic QC
batches commit independently; final scientific selection commits only at convergence.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3

MODE = 'structure_aware_uncapped_v1'
CAP_KEYS = ('qc_subset_size', 'display_candidate_limit', 'qc_candidate_limit', 'full_probe_qc_subset_size')


class StructureSelectionError(ValueError):
    """Indeterminate scientific eligibility; no final selection is permitted."""


from contextvars import ContextVar
_metric_validation_profile = ContextVar('spd_persisted_metric_profile', default='NESTED_BASE_PAIR')


def _source_metric_profile(recorded, execution_schema, engine):
    """Classify only exact code bytes inside an already qualified source digest."""
    from split_probe_designer.source_identity import verify_qualified_source
    proof = verify_qualified_source(recorded, execution_schema, 'F6_FINAL_BYTES_V1')
    if proof.get('status') != 'SOURCE_VERIFIED':
        raise StructureSelectionError(str(proof.get('status') or 'SOURCE_IDENTITY_UNAVAILABLE'))
    source = recorded.get('package_digest') or recorded.get('executed_source_digest')
    if source.get('schema') == 'SPD_EXECUTED_SOURCE_DIGEST_V1':
        prefix = 'src/split_probe_designer/'
    elif source.get('schema') == 'SPD_PACKAGE_SOURCE_DIGEST_V3':
        prefix = ''
    else:
        raise StructureSelectionError('Unknown metric source manifest schema')
    files = {}
    for row in source['files']:
        if type(row) is not list or len(row) != 2 or any(type(x) is not str for x in row):
            raise StructureSelectionError('Ambiguous metric source inventory')
        if prefix and row[0] in {'pyproject.toml', 'requirements.txt'}:
            name = row[0]  # V1 also binds these project inputs outside the package.
        elif row[0].startswith(prefix):
            name = row[0][len(prefix):]
        else:
            raise StructureSelectionError('Ambiguous metric source inventory')
        if name in files or not name or name.startswith('/') or '..' in Path(name).parts:
            raise StructureSelectionError('Ambiguous metric source inventory')
        files[name] = row[1]
    adapter = {'viennarna':'viennarna_adapter.py', 'rnastructure':'rnastructure_adapter.py'}.get(engine)
    if adapter is None:
        raise StructureSelectionError('Unknown metric engine')
    adapter_hash = files.get('full_probe_qc/' + adapter)
    shared = files.get('full_probe_qc/structure_metrics.py')
    historical = {
        'viennarna': {'a74a7a203e79f15d5deae1675efe73d3a118f1e831006511263b0071692e1ba1'},
        'rnastructure': {'4491875ffbc4941a7e8575211cf590050c467184bb4dd3214fb7d35e2ae9d6b1',
                         'af2b06e561a448755955ba4abe3c826b8d30929f89351ae99397e428976de7ff'},
    }
    corrected = {
        'viennarna':'5ea01ecf3b152f00090c9f9438657c211400282019b99474ade084ba28e80c07',
        'rnastructure':'c6c39b481b3fde390615a666dcdd6fc21203b0f47acf19301d306081101e0bda',
    }
    if shared is None and adapter_hash in historical[engine]:
        return 'LEGACY_PAREN_RUN'
    if (shared == '5eed2371ed79b199a52db89186ed43765b338f51719f5780ef61616b29492260'
            and adapter_hash == corrected[engine]):
        return 'NESTED_BASE_PAIR'
    raise StructureSelectionError('Unknown/mixed metric source implementation; qualification alone is insufficient')


def _persisted_metric_profile(root, run_id, engine):
    from split_probe_designer.provenance import contained_path, _verify_source_identity_contract
    payload = json.loads(contained_path(root, 'execution_contract.json').read_text())
    if payload.get('run_id') != run_id:
        raise StructureSelectionError('Metric source attempt identity mismatch')
    proof = _verify_source_identity_contract(root, payload)
    if proof.get('status') != 'SOURCE_VERIFIED':
        raise StructureSelectionError(str(proof.get('status') or 'SOURCE_IDENTITY_UNAVAILABLE'))
    return _source_metric_profile(payload['source_identity'], payload['schema'], engine)


def _checked_structure_metrics(structure):
    from split_probe_designer.full_probe_qc.structure_metrics import structure_metrics
    metrics = structure_metrics(structure)  # Retain alphabet/balance and every other metric check.
    if _metric_validation_profile.get() == 'LEGACY_PAREN_RUN':
        metrics['max_stem_bp'] = max((len(x) for x in re.findall(r'[()]+', structure)), default=0)
    return metrics


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def enabled(context):
    if type(context) is not dict:
        raise StructureSelectionError('Invalid context object')
    snapshot = context.get('design_defaults_snapshot', {})
    if type(snapshot) is not dict:
        raise StructureSelectionError('Invalid effective snapshot object')
    mode = snapshot.get('scientific_selection_mode', 'legacy_rc2')
    if mode not in ('legacy_rc2', MODE):
        raise StructureSelectionError('Unsupported scientific selection mode')
    if 'scientific_selection_mode' in context and context['scientific_selection_mode'] != mode:
        raise StructureSelectionError('Context/snapshot selection mode mismatch')
    if mode == MODE:
        for source in (context, snapshot):
            if any(k in source for k in CAP_KEYS):
                raise StructureSelectionError('Legacy scientific cap keys forbidden in uncapped mode')
    return mode == MODE


def number(value, minimum=None, maximum=None):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise StructureSelectionError('Expected typed finite number (bool is not numeric evidence)')
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise StructureSelectionError('Number outside scientific domain')
    return value


_VERIFIED_EFN2_NUMBER = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
_VERIFIED_EFN2_RECORD = re.compile(
    rf'^Structure:\s*(?P<structure>\d+)\s+Energy\s*=\s*(?P<energy>{_VERIFIED_EFN2_NUMBER})$'
)


def _verified_efn2_energy(text):
    if type(text) is not str:
        raise StructureSelectionError('Missing RNAstructure efn2 output')
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise StructureSelectionError('RNAstructure efn2 output must contain one record')
    match = _VERIFIED_EFN2_RECORD.fullmatch(lines[0])
    if match is None or int(match.group('structure')) != 1:
        raise StructureSelectionError('Malformed RNAstructure efn2 output')
    try:
        energy = float(match.group('energy'))
    except (TypeError, ValueError) as exc:
        raise StructureSelectionError('Malformed RNAstructure efn2 energy') from exc
    if not math.isfinite(energy):
        raise StructureSelectionError('Nonfinite RNAstructure efn2 energy')
    return energy


def schedule(rows, scheduler):
    groups = {}
    ids = set()
    for row in rows:
        for key in ('candidate_id', 'target_id', 'anchor_id'):
            if type(row.get(key)) is not str or not row[key].strip():
                raise StructureSelectionError('Missing/invalid candidate identity')
        if row['candidate_id'] in ids:
            raise StructureSelectionError('Duplicate candidate identity')
        ids.add(row['candidate_id'])
        for key in ('tile_start_1based', 'tile_end_1based'):
            if type(row.get(key)) is not int or row[key] < 1:
                raise StructureSelectionError('Invalid closed interval')
        if row['tile_start_1based'] > row['tile_end_1based']:
            raise StructureSelectionError('Reversed interval')
        for key in ('selection_score', 'subset_weight', 'subset_penalty'):
            number(row.get(key), 0, 100)
        if row['subset_weight'] != row['selection_score']:
            raise StructureSelectionError('Changed scheduling objective')
        groups.setdefault(row['target_id'], []).append(row)
    chosen = []
    for target in sorted(groups):
        chosen.extend(scheduler(groups[target]))
    return sorted(chosen, key=lambda r: (-r['selection_score'], r['candidate_id']))


def validate_single(result, sequence, contract):
    if isinstance(result, dict) and result.get('engine') == 'rnastructure':
        return validate_rnastructure_single(result, sequence, contract)
    from split_probe_designer.full_probe_qc.viennarna_adapter import (
        _parse_single_record,
    )
    if not isinstance(result, dict) or result.get('engine') != 'viennarna':
        raise StructureSelectionError('Missing/unsupported structure evidence')
    detail = result.get('detail_json')
    if not isinstance(detail, dict) or detail.get('status') != 'ok':
        raise StructureSelectionError('Structure execution is indeterminate')
    if (detail.get('probe_seq_full') != sequence or detail.get('probe_id') != result.get('probe_id')
            or detail.get('rnafold_executable') != contract['executable']
            or number(detail.get('temperature_c')) != 37.0):
        raise StructureSelectionError('Structure sequence/tool/parameter identity mismatch')
    energy = number(result.get('mfe_kcal_mol'))
    score = number(result.get('score_raw'), 0)
    if number(result.get('penalty'), 0) != score:
        raise StructureSelectionError('Changed production structure penalty')
    if score != round(abs(min(0.0, energy)), 4) or number(detail.get('energy_kcal_mol')) != energy:
        raise StructureSelectionError('Structure energy/score mismatch')
    db = result.get('structure_dot_bracket')
    if type(db) is not str or len(db) != len(sequence) or any(c not in '().' for c in db):
        raise StructureSelectionError('Malformed structure length/alphabet')
    balance = 0
    for c in db:
        balance += (c == '(') - (c == ')')
        if balance < 0:
            raise StructureSelectionError('Unbalanced structure')
    if balance or detail.get('structure_dot_bracket') != db:
        raise StructureSelectionError('Unbalanced/inconsistent structure')
    metrics=_checked_structure_metrics(db)
    for field in ('paired_count','unpaired_count','max_stem_bp','max_loop_nt'):
        if type(result.get(field)) is not int or result[field]!=metrics[field]:
            raise StructureSelectionError('Invalid structure integer metric')
    if number(result.get('paired_fraction'),0,1)!=metrics['paired_fraction']:
        raise StructureSelectionError('Invalid structure paired fraction')
    stdout = detail.get('stdout')
    try:
        parsed_ok = type(stdout) is str and _parse_single_record(
            stdout, expected_id=result.get('probe_id'), expected_sequence=sequence) == (db, energy)
    except (RuntimeError, ValueError) as exc:
        raise StructureSelectionError('Malformed structure stdout') from exc
    if not parsed_ok:
        raise StructureSelectionError('Structure stdout mismatch')
    expected = 'reject' if score >= contract['reject_threshold'] else 'warn' if score >= contract['warn_threshold'] else 'none'
    # Production uses info for sub-warning positive scores; both are passing.
    if result.get('alert_level') not in ({'reject'} if expected == 'reject' else {'warn'} if expected == 'warn' else {'none', 'info'}):
        raise StructureSelectionError('Structure alert/threshold mismatch')
    return 'REJECT' if expected == 'reject' else 'PASS'


def validate_rnastructure_single(result, sequence, contract):
    from split_probe_designer.full_probe_qc.ct_validation import (
        CtValidationError,
        parse_ct_text,
    )
    from split_probe_designer.full_probe_qc.rnastructure_adapter import (
        _structure_metrics_from_dot_bracket,
    )
    if contract.get('structure_qc_mode') != 'rnastructure':
        raise StructureSelectionError('RNAstructure result/contract engine mismatch')
    detail = result.get('detail_json')
    if not isinstance(detail, dict) or detail.get('status') != 'ok':
        raise StructureSelectionError('RNAstructure execution is indeterminate')
    if (detail.get('probe_seq_full') != sequence
            or detail.get('probe_id') != result.get('probe_id')
            or detail.get('fold_executable') != contract['fold_executable']
            or detail.get('efn2_executable') != contract['efn2_executable']
            or detail.get('datapath') != contract['datapath']
            or number(detail.get('temperature_kelvin')) != 310.15):
        raise StructureSelectionError('RNAstructure sequence/tool/parameter identity mismatch')
    energy = number(result.get('mfe_kcal_mol'))
    score = number(result.get('score_raw'), 0)
    if number(result.get('penalty'), 0) != score or score != round(abs(min(0.0, energy)), 4):
        raise StructureSelectionError('RNAstructure energy/score mismatch')
    ct_text = detail.get('ct_text')
    energy_text = detail.get('energy_text')
    if type(ct_text) is not str or type(energy_text) is not str:
        raise StructureSelectionError('Missing RNAstructure raw output')
    if (hashlib.sha256(ct_text.encode()).hexdigest() != detail.get('ct_sha256')
            or hashlib.sha256(energy_text.encode()).hexdigest() != detail.get('energy_sha256')):
        raise StructureSelectionError('RNAstructure raw output identity mismatch')
    try:
        ct = parse_ct_text(ct_text, sequence, expected_title=result.get('probe_id'))
    except CtValidationError as exc:
        raise StructureSelectionError(f'Invalid RNAstructure CT structure: {exc}') from exc
    efn2_energy = number(detail.get('efn2_energy_kcal_mol'))
    fold_energy = detail.get('fold_header_energy_kcal_mol')
    energy_delta = detail.get('fold_efn2_delta_kcal_mol')
    if ct.header_energy is None:
        fold_provenance_ok = fold_energy is None and energy_delta is None
    else:
        fold_energy = number(fold_energy)
        fold_provenance_ok = (
            ct.header_energy == fold_energy
            and number(energy_delta) == round(energy - fold_energy, 4)
        )
    if (detail.get('authoritative_energy_source') != 'efn2_simple_ct_recalculation'
            or not fold_provenance_ok
            or efn2_energy != energy):
        raise StructureSelectionError('RNAstructure energy authority/provenance mismatch')
    if _verified_efn2_energy(energy_text) != energy:
        raise StructureSelectionError('RNAstructure efn2 MFE mismatch')
    db = result.get('structure_dot_bracket')
    if db != ct.dot_bracket or detail.get('structure_dot_bracket') != ct.dot_bracket:
        raise StructureSelectionError('RNAstructure CT/dot-bracket reconstruction mismatch')
    metrics = _checked_structure_metrics(ct.dot_bracket)
    for field in ('paired_count','unpaired_count','max_stem_bp','max_loop_nt'):
        if type(result.get(field)) is not int or result[field] != metrics[field]:
            raise StructureSelectionError('Invalid RNAstructure structure metric')
    if number(result.get('paired_fraction'),0,1) != metrics['paired_fraction']:
        raise StructureSelectionError('Invalid RNAstructure paired fraction')
    expected = 'reject' if score >= contract['reject_threshold'] else 'warn' if score >= contract['warn_threshold'] else 'none'
    if result.get('alert_level') not in ({'reject'} if expected == 'reject' else {'warn'} if expected == 'warn' else {'none','info'}):
        raise StructureSelectionError('RNAstructure alert/threshold mismatch')
    return 'REJECT' if expected == 'reject' else 'PASS'


def validate_pair(evidence, row, contract):
    seqs = [row['left_augmented_seq'], row['right_augmented_seq']]
    if any(type(s) is not str or not s or any(c not in 'ACGT' for c in s) for s in seqs):
        raise StructureSelectionError('Missing/invalid full oligonucleotide')
    adaptor = contract.get('adaptor_contract')
    if adaptor is None:
        # Historical contracts retain their exact A161 semantics.
        fragments = ['GGTACGCGAAA', 'AAAGGTAGGTGTAA']
    else:
        if (type(adaptor) is not dict or adaptor.get('schema') != 'REGISTERED_DNA_TERMINAL_SPACER_V1'
                or type(adaptor.get('fragments')) is not list or len(adaptor['fragments']) != 2
                or type(adaptor.get('asset_ids')) is not list or len(adaptor['asset_ids']) != 2
                or any(type(x) is not str or not x or any(c not in 'ACGTacgt' for c in x) for x in adaptor['fragments'])):
            raise StructureSelectionError('Malformed registered adaptor assembly contract')
        fragments = [x.upper() for x in adaptor['fragments']]
        if [row.get('adaptor_5p_asset_id'), row.get('adaptor_3p_asset_id')] != adaptor['asset_ids']:
            raise StructureSelectionError('Structure candidate uses different registered adaptor assets')
    if seqs[0] != fragments[0]+row.get('left_probe_seq','') or seqs[1] != row.get('right_probe_seq','')+fragments[1]:
        raise StructureSelectionError('Full-oligo/registered-adaptor arm assembly mismatch')
    key = digest(dict(P1=seqs[0], P2=seqs[1], contract=contract))
    if evidence.get('cache_key') != key or len(evidence.get('strands', [])) != 2:
        raise StructureSelectionError('Invalid pair cache/evidence identity')
    statuses = [validate_single(q, seq, contract) for q, seq in zip(evidence['strands'], seqs)]
    status = 'REJECT' if 'REJECT' in statuses else 'PASS'
    if evidence.get('outcome') != status:
        raise StructureSelectionError('Forged structure eligibility outcome')
    return status


def lazy_select(rows, scheduler, evaluate, *, contract, record_round=None):
    """Finite lazy QC; evaluate callback must return independently validated pair evidence."""
    available = list(rows)
    schedule(available, scheduler)  # validate entire population, even never selected rows
    outcomes = {}
    rounds = []
    for iteration in range(1, len(rows) + 2):
        selected = schedule(available, scheduler)
        newly = []
        rejected = []
        for row in selected:
            cid = row['candidate_id']
            if cid not in outcomes:
                evidence = evaluate(row)
                validate_pair(evidence, row, contract)
                outcomes[cid] = evidence
                newly.append(cid)
            if outcomes[cid]['outcome'] == 'REJECT':
                rejected.append(cid)
        trace = dict(iteration=iteration, scheduled=[r['candidate_id'] for r in selected],
                     evaluated=newly, rejected=rejected, converged=not rejected)
        if record_round:
            record_round(trace, {cid: outcomes[cid] for cid in newly})
        rounds.append(trace)
        if not rejected:
            return selected, outcomes, rounds
        removed = set(rejected)
        available = [r for r in available if r['candidate_id'] not in removed]
    raise StructureSelectionError('Finite reselection failed to terminate')


def schema(conn):
    # Run-local, opt-in tables only. No change to historical/S1 DBs or their schema.
    for statement in (
        'CREATE TABLE IF NOT EXISTS r5_selection_contract (run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, contract_json TEXT NOT NULL, completed INTEGER NOT NULL CHECK(completed IN (0,1)))',
        'CREATE TABLE IF NOT EXISTS r5_structure_outcome (candidate_id TEXT PRIMARY KEY REFERENCES child_candidate(candidate_id), target_id TEXT NOT NULL, anchor_id TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN (\'PASS\',\'REJECT\')), evidence_json TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS r5_selection_iteration (iteration INTEGER PRIMARY KEY, trace_json TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS r5_structure_skip (run_id TEXT PRIMARY KEY, structure_qc_mode TEXT NOT NULL CHECK(structure_qc_mode = \'none\'), structure_qc_status TEXT NOT NULL CHECK(structure_qc_status = \'SKIPPED\'), structure_reselection_status TEXT NOT NULL CHECK(structure_reselection_status = \'SKIPPED\'), evidence_json TEXT NOT NULL)',
    ):
        conn.execute(statement)


def persist_round(conn, trace, outcomes, parents):
    if type(trace.get('iteration')) is not int or trace['iteration']<1:
        raise StructureSelectionError('Invalid typed iteration identity')
    for cid, ev in outcomes.items():
        if cid not in parents:
            raise StructureSelectionError('Orphan structure candidate')
        canonical(ev)
    prior=conn.execute('SELECT trace_json FROM r5_selection_iteration WHERE iteration=?',(trace['iteration'],)).fetchone()
    if prior:
        stored={r[0]:json.loads(r[1]) for r in conn.execute('SELECT candidate_id,evidence_json FROM r5_structure_outcome') if r[0] in outcomes}
        if prior[0]!=canonical(trace) or stored!=outcomes:
            raise StructureSelectionError('Non-idempotent batch replay')
        return
    conn.execute('SAVEPOINT r5_batch')
    try:
        for cid, ev in outcomes.items():
            parent = parents[cid]
            conn.execute('INSERT INTO r5_structure_outcome VALUES (?,?,?,?,?)',
                         (cid, parent['target_id'], parent['anchor_id'], ev['outcome'], canonical(ev)))
        conn.execute('INSERT INTO r5_selection_iteration VALUES (?,?)', (trace['iteration'], canonical(trace)))
        conn.execute('RELEASE r5_batch')
    except Exception:
        conn.execute('ROLLBACK TO r5_batch')
        conn.execute('RELEASE r5_batch')
        raise
    conn.commit()


def persist_final(conn, rows, run_id, writer):
    declaration=conn.execute('SELECT completed FROM r5_selection_contract WHERE run_id=?',(run_id,)).fetchone()
    if not declaration:
        raise StructureSelectionError('Missing final run identity')
    if declaration[0]==1:
        existing=[dict(r) for r in conn.execute('SELECT * FROM display_candidate_subset ORDER BY rank_index')]
        if len(existing)!=len(rows) or any(any(old.get(k)!=v for k,v in new.items()) for old,new in zip(existing,rows)):
            raise StructureSelectionError('Non-idempotent final replay')
        return
    conn.execute('SAVEPOINT r5_final')
    try:
        writer(conn,rows)
        conn.execute('UPDATE r5_selection_contract SET completed=1 WHERE run_id=?',(run_id,))
        conn.execute('RELEASE r5_final')
    except Exception:
        conn.execute('ROLLBACK TO r5_final');conn.execute('RELEASE r5_final')
        raise
    conn.commit()


def production_select(*, conn, context, ranked, output_dir, run_id, emit):
    from split_probe_designer.jobs import design_run_stub as w
    from split_probe_designer.full_probe_qc.adapter_dispatch import evaluate_full_probe_single_structure
    from split_probe_designer.provenance import run_recorded, atomic_json, file_identity
    from split_probe_designer.process_ownership import run_owned
    from split_probe_designer.db.history_db import upsert_full_probe_single_structure_qc
    if not enabled(context):
        raise StructureSelectionError('New mode requires an explicit qualified full-oligo QC mode')
    from split_probe_designer.application.structure_qc_contract import effective_r5_structure_qc_settings
    try:
        structure_settings = effective_r5_structure_qc_settings(context)
    except ValueError as exc:
        raise StructureSelectionError(str(exc)) from exc
    from .scientific_identity import context_identity
    saved_identity_path = output_dir/'r5_scientific_identity.json'
    saved_schema = json.loads(saved_identity_path.read_text())['schema'] if saved_identity_path.exists() else None
    from .scientific_identity import SCHEMA as LEGACY_IDENTITY_SCHEMA
    input_identity = context_identity(context, run_id, schema=saved_schema or LEGACY_IDENTITY_SCHEMA)
    engine = structure_settings['engine']
    history = context.get('history_db_path')
    if engine != 'none' and (not history or not Path(history).is_file()):
        raise StructureSelectionError('Missing isolated history database')
    cfg = w._score_contract_config(context)
    alert_threshold = structure_settings['alert_threshold']
    score_reference = structure_settings['score_reference']
    if (cfg['structure_alert_threshold'] != alert_threshold
            or cfg['structure_score_reference'] != score_reference):
        raise StructureSelectionError('Structure threshold resolution mismatch')
    if engine == 'none':
        config = None
        contract = dict(
            mode=MODE, structure_qc_mode='none', structure_qc_status='SKIPPED',
            structure_measurements='NOT_APPLICABLE', structure_rejection='NOT_APPLICABLE',
            structure_reselection='SKIPPED',
            inactive_thresholds=dict(warn_threshold=alert_threshold, reject_threshold=score_reference),
            score_contract='weighted_score_v1', cap=None,
        )
    elif engine == 'viennarna':
        from split_probe_designer.full_probe_qc.viennarna_adapter import _resolve_executable
        config = dict(asset_db_path=context.get('asset_db_path', ''), temperature_c=37.0,
                      single_warn_threshold=alert_threshold,
                      single_reject_threshold=score_reference, timeout_seconds=60)
        executable = _resolve_executable('RNAfold', config, 'RNAfold')
        version = run_recorded([executable, '--version'], capture_output=True, text=True, check=True, timeout=30).stdout.strip()
        if version != 'RNAfold 2.7.2':
            raise StructureSelectionError('Unqualified RNAfold version')
        contract = dict(mode=MODE, structure_qc_mode='viennarna', executable=executable,
                        executable_sha256=file_identity(Path(executable))['sha256'],
                        version=version, command=[executable, '--noPS', '-P', 'DNA', '-T', '37.00'],
                        temperature_c=37.0, warn_threshold=alert_threshold,
                        reject_threshold=score_reference,
                        salt_molar_default=1.021, dangles_default=2, timeout_seconds=60,
                        score_contract='weighted_score_v1', cap=None)
    else:
        from split_probe_designer.full_probe_qc.rnastructure_adapter import resolve_execution_environment
        config = dict(asset_db_path=context.get('asset_db_path', ''), temperature_c=37.0,
                      single_warn_threshold=alert_threshold,
                      single_reject_threshold=score_reference, timeout_seconds=60)
        environment = resolve_execution_environment(config)
        fold = environment['Fold']; efn2 = environment['efn2']; datapath = environment['DATAPATH']
        process_env = dict(__import__('os').environ); process_env['DATAPATH'] = datapath['path']
        fold_capture = run_owned([fold, '--version'], capture_output=True, text=True, check=False,
                                 timeout=30, env=process_env)
        efn2_capture = run_owned([efn2, '--version'], capture_output=True, text=True, check=False,
                                 timeout=30, env=process_env)
        fold_version = ((fold_capture.stdout or '') + (fold_capture.stderr or '')).strip()
        efn2_version = ((efn2_capture.stdout or '') + (efn2_capture.stderr or '')).strip()
        # RNAstructure 6.6 Fold prints a valid version and exits 1 for all
        # information-only switches; actual scientific calls must still exit 0.
        if (fold_capture.returncode not in (0, 1) or efn2_capture.returncode != 0
                or not fold_version.startswith('Fold: Version 6.6 ')
                or not efn2_version.startswith('efn2: Version 6.6 ')):
            raise StructureSelectionError('Unqualified RNAstructure version')
        contract = dict(
            mode=MODE, structure_qc_mode='rnastructure',
            fold_executable=fold, fold_executable_sha256=file_identity(Path(fold))['sha256'],
            fold_version=fold_version,
            efn2_executable=efn2, efn2_executable_sha256=file_identity(Path(efn2))['sha256'],
            efn2_version=efn2_version, datapath=datapath,
            fold_arguments=['--DNA','--MFE','--temperature','310.15'],
            efn2_arguments=['--DNA','--simple','--temperature','310.15','--ne'],
            authoritative_energy_source='efn2_simple_ct_recalculation',
            fold_header_energy_role='prediction_diagnostic',
            temperature_kelvin=310.15, warn_threshold=alert_threshold,
            reject_threshold=score_reference, timeout_seconds=60,
            score_contract='weighted_score_v1', cap=None,
        )
    if (output_dir/'r5_scientific_identity.json').exists():
        contract['identity_contract'] = saved_schema
        if 'adaptor_contract' in input_identity:
            contract['adaptor_contract'] = input_identity['adaptor_contract']
    schema(conn)
    if (output_dir/'r5_scientific_identity.json').exists():
        saved_identity=json.loads((output_dir/'r5_scientific_identity.json').read_text())
        conn.execute('CREATE TABLE IF NOT EXISTS r5_input_identity (run_id TEXT PRIMARY KEY, schema TEXT NOT NULL, identity_json TEXT NOT NULL)')
        existing=conn.execute('SELECT * FROM r5_input_identity').fetchall()
        expected_identity=(run_id, saved_schema, canonical(saved_identity))
        if existing and (len(existing)!=1 or tuple(existing[0])!=expected_identity):
            raise StructureSelectionError('Input identity replay mismatch')
        if not existing:
            conn.execute('INSERT INTO r5_input_identity VALUES (?,?,?)',expected_identity)
        conn.commit()
    prior=list(conn.execute('SELECT * FROM r5_selection_contract'))
    cache = {}
    if prior:
        saved=prior[0]
        if len(prior)!=1 or saved[0]!=run_id or saved[1]!=MODE or saved[2]!=canonical(contract):
            raise StructureSelectionError('Resume scientific identity mismatch')
        if saved[3]==1:
            verify_persisted(output_dir,conn,context,run_id)
            saved_rows=[dict(r) for r in conn.execute('SELECT * FROM display_candidate_subset ORDER BY rank_index')]
            ids={r['candidate_id'] for r in saved_rows};by_id={r['candidate_id']:r for r in ranked}
            if not ids<=set(by_id):raise StructureSelectionError('Resume candidate population mismatch')
            summary=json.loads((output_dir/'r5_selection_summary.json').read_text())['summary']
            return [by_id[r['candidate_id']] for r in saved_rows],saved_rows,summary,2*summary['evaluated_pairs']
        if engine == 'none':
            raise StructureSelectionError('Incomplete none-mode attempt requires a new run identity')
        journal=json.loads((output_dir/'tool_invocations.json').read_text())
        qualified_executables = ({contract['executable']} if engine == 'viennarna'
                                 else {contract['fold_executable'], contract['efn2_executable']})
        if any(c.get('command') and c['command'][0] in qualified_executables
               and c.get('status')!='COMPLETED' for c in journal['calls']):
            raise StructureSelectionError('Failed tool attempt requires new run identity, not silent resume')
        by_id={r['candidate_id']:r for r in ranked}
        for cid,ev_json in conn.execute('SELECT candidate_id,evidence_json FROM r5_structure_outcome'):
            ev=json.loads(ev_json)
            if cid not in by_id:raise StructureSelectionError('Resume orphan candidate')
            validate_pair(ev,by_id[cid],contract);cache[ev['cache_key']]=ev
    else:
        conn.execute('INSERT INTO r5_selection_contract VALUES (?,?,?,0)', (run_id, MODE, canonical(contract)))
        conn.commit()
    parents = {r['candidate_id']: r for r in ranked}
    if engine == 'none':
        final = schedule(ranked, w._weighted_interval_schedule_rows)
        skip_evidence = dict(
            structure_qc_mode='none', structure_qc_status='SKIPPED',
            mfe='NOT_APPLICABLE', structure_quality='NOT_APPLICABLE',
            structure_rejection='NOT_APPLICABLE', structure_reselection='SKIPPED',
            inactive_thresholds=contract['inactive_thresholds'], structure_tool_calls=0,
        )
        conn.execute(
            'INSERT INTO r5_structure_skip VALUES (?,?,?,?,?)',
            (run_id, 'none', 'SKIPPED', 'SKIPPED', canonical(skip_evidence)),
        )
        for row in ranked:
            w._update_candidate_score_structure_result(
                conn, candidate_id=row['candidate_id'], structure_status='skipped',
                structure_status_reason='structure_qc_mode_none',
            )
        selected_table = [
            {**{k: row[k] for k in ('candidate_id','target_id','tile_start_1based','tile_end_1based','primer3_penalty','selection_score','eligible_for_ranking','score_contract_version')},
             'rank_index': rank, 'selection_reason': MODE}
            for rank, row in enumerate(final, 1)
        ]
        persist_final(conn, selected_table, run_id, w._insert_display_candidate_subset_rows)
        summary = dict(
            selection_mode=MODE, structure_qc_mode='none', structure_qc_status='SKIPPED',
            structure_reselection='SKIPPED', subset_limit=None, scientific_cap=None,
            eligible_for_ranking_count=len(ranked), subset_candidate_count=len(final),
            subset_target_count=len({r['target_id'] for r in final}), iteration_count=0,
            evaluated_pairs=0, rejected_pairs=0, cache_entries=0, RNAfold_calls=0,
            structure_tool_calls=0,
        )
        atomic_json(output_dir/'r5_selection_summary.json', dict(contract=contract, summary=summary, rounds=[]))
        emit(f"[design-run][R5] structure_qc_mode=none status=SKIPPED selected={len(final)}")
        return final, selected_table, summary, 0
    diagnostic_path=output_dir/'r5_structure_diagnostics.json'
    diagnostics = json.loads(diagnostic_path.read_text()) if diagnostic_path.exists() else []
    def evaluate(row):
        cid = row['candidate_id']
        seqs = (row['left_augmented_seq'], row['right_augmented_seq'])
        key = digest(dict(P1=seqs[0], P2=seqs[1], contract=contract))
        if key in cache:
            return copy.deepcopy(cache[key])
        strands = []
        try:
            for arm, seq in zip(('P1', 'P2'), seqs):
                result = evaluate_full_probe_single_structure(engine=engine, probe_id=cid+'::'+arm,
                    probe_seq_full=seq, work_dir=output_dir/'tmp/full_probe_qc', config=config)
                diagnostics.append(dict(candidate_id=cid, arm=arm, result=result))
                atomic_json(output_dir/'r5_structure_diagnostics.json', diagnostics)
                validate_single(result, seq, contract)
                strands.append(result)
            ev = dict(cache_key=key, outcome='REJECT' if any(q['score_raw'] >= score_reference for q in strands) else 'PASS', strands=strands)
            validate_pair(ev, row, contract)
            cache[key] = ev
            return copy.deepcopy(ev)
        except Exception as exc:
            atomic_json(output_dir/'r5_structure_failure.json', dict(candidate_id=cid, status='INDETERMINATE', reason=str(exc)))
            raise StructureSelectionError('Indeterminate full-oligo QC: '+str(exc)) from exc
    def record(trace, outcomes):
        persist_round(conn, trace, outcomes, parents)
        emit(f"[design-run][R5] iteration={trace['iteration']} scheduled={len(trace['scheduled'])} rejected={len(trace['rejected'])} converged={trace['converged']}")
    final, outcomes, rounds = lazy_select(ranked, w._weighted_interval_schedule_rows, evaluate, contract=contract, record_round=record)
    # Mirror every successfully evaluated candidate, including rejected diagnostics.
    # Only run DB final selection defines scientific/export eligibility.
    for cid, ev in outcomes.items():
        row = parents[cid]
        for arm, q in zip(('P1','P2'), ev['strands']):
            seq = row['left_augmented_seq' if arm == 'P1' else 'right_augmented_seq']
            upsert_full_probe_single_structure_qc(history, run_id=run_id, probe_id=cid+'::'+arm, engine=engine,
                target_id=row['target_id'], probe_seq_full_sha256=hashlib.sha256(seq.encode()).hexdigest(),
                self_structure_score_raw=q['score_raw'], self_structure_penalty=q['penalty'], self_structure_alert_level=q['alert_level'],
                self_structure_summary=q['summary'], score_before_self_structure=row['primer3_penalty'],
                score_after_self_structure=row['primer3_penalty']+q['penalty'], mfe_kcal_mol=q['mfe_kcal_mol'],
                structure_dot_bracket=q['structure_dot_bracket'], paired_count=q['paired_count'], unpaired_count=q['unpaired_count'],
                paired_fraction=q['paired_fraction'], max_stem_bp=q['max_stem_bp'], max_loop_nt=q['max_loop_nt'],
                is_rejected_by_self_structure=q['score_raw'] >= score_reference, detail_json=q['detail_json'])
    # Preserve RC2 supplementary structure-adjusted display semantics; never
    # alter cheap selection_score, scheduling weights or final membership.
    for cid,ev in outcomes.items():
        row=parents[cid]
        quality=w._structure_component_quality(round(sum(q['score_raw'] for q in ev['strands'])/2,4),reject_threshold=score_reference)
        components={'tm':row['tm_component_score'],'primer3':row['primer3_component_score'],'repeat':row['repeat_component_score'],'structure':quality}
        weights={'tm':cfg['tm_quality_weight'],'primer3':cfg['primer3_quality_weight'],'repeat':cfg['repeat_quality_weight'],'structure':cfg['structure_quality_weight']}
        _,adjusted,active=w._weighted_final_score(components,weights,mandatory_components=('tm','primer3','repeat'))
        w._update_candidate_score_structure_result(conn,candidate_id=cid,structure_status='completed',structure_component_score=quality,structure_adjusted_score=adjusted,component_weights_json=json.dumps(active,sort_keys=True))
    selected_table = []
    for rank, row in enumerate(final, 1):
        selected_table.append({**{k: row[k] for k in ('candidate_id','target_id','tile_start_1based','tile_end_1based','primer3_penalty','selection_score','eligible_for_ranking','score_contract_version')},
                               'rank_index':rank, 'selection_reason':MODE})
    persist_final(conn,selected_table,run_id,w._insert_display_candidate_subset_rows)
    summary = dict(selection_mode=MODE, structure_qc_mode=engine, subset_limit=None, scientific_cap=None,
                   eligible_for_ranking_count=len(ranked), subset_candidate_count=len(final),
                   subset_target_count=len({r['target_id'] for r in final}),
                   iteration_count=len(rounds), evaluated_pairs=len(outcomes), rejected_pairs=sum(ev['outcome']=='REJECT' for ev in outcomes.values()),
                   cache_entries=len(cache), RNAfold_calls=2*len(cache) if engine=='viennarna' else 0,
                   RNAstructure_calls=4*len(cache) if engine=='rnastructure' else 0,
                   structure_tool_calls=(2 if engine=='viennarna' else 4)*len(cache))
    atomic_json(output_dir/'r5_selection_summary.json', dict(contract=contract, summary=summary, rounds=rounds))
    return final, selected_table, summary, 2*len(outcomes)


def verify_persisted(root, conn, context, run_id):
    """Independently validate final eligibility, raw-tool linkage and uncapped objective."""
    from split_probe_designer.jobs import design_run_stub as w
    from split_probe_designer.provenance import contained_path, file_identity
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    required = {'r5_selection_contract', 'r5_structure_outcome', 'r5_selection_iteration'}
    new_mode = enabled(context)
    if not new_mode:
        if tables & (required | {'r5_input_identity', 'r5_structure_skip'}) or (root/'r5_selection_summary.json').exists() or (root/'r5_scientific_identity.json').exists():
            raise StructureSelectionError('R5 evidence cannot be downgraded to legacy semantics')
        return 'LEGACY_RC2_UNCHANGED'
    if not required <= tables:
        raise StructureSelectionError('Missing R5 scientific persistence')
    declarations = list(conn.execute('SELECT * FROM r5_selection_contract'))
    if len(declarations) != 1 or declarations[0]['run_id'] != run_id or declarations[0]['mode'] != MODE or declarations[0]['completed'] != 1:
        raise StructureSelectionError('Incomplete/forged R5 run identity')
    from .scientific_identity import verify as verify_scientific_identity
    identity_schema = verify_scientific_identity(root, conn, context, run_id)
    contract = json.loads(declarations[0]['contract_json'])
    from .scientific_identity import context_identity, REGISTERED_SCHEMA
    if identity_schema == REGISTERED_SCHEMA:
        expected_adaptor = context_identity(context, run_id, schema=REGISTERED_SCHEMA)['adaptor_contract']
        if contract.get('adaptor_contract') != expected_adaptor:
            raise StructureSelectionError('Persisted registered adaptor contract differs from input identity')
    elif 'adaptor_contract' in contract:
        raise StructureSelectionError('Historical adaptor identity cannot be upgraded by declaration')
    from split_probe_designer.application.structure_qc_contract import effective_r5_structure_qc_settings
    try:
        structure_settings = effective_r5_structure_qc_settings(context)
    except ValueError as exc:
        raise StructureSelectionError(str(exc)) from exc
    engine = structure_settings['engine']
    if engine == 'none':
        if 'r5_structure_skip' not in tables:
            raise StructureSelectionError('Missing mandatory none-mode skipped-state persistence')
        expected_contract = dict(
            mode=MODE, structure_qc_mode='none', structure_qc_status='SKIPPED',
            structure_measurements='NOT_APPLICABLE', structure_rejection='NOT_APPLICABLE',
            structure_reselection='SKIPPED',
            inactive_thresholds=dict(
                warn_threshold=structure_settings['alert_threshold'],
                reject_threshold=structure_settings['score_reference'],
            ), score_contract='weighted_score_v1', cap=None,
        )
        if 'identity_contract' in contract:
            expected_contract['identity_contract'] = contract['identity_contract']
        if 'adaptor_contract' in contract:
            expected_contract['adaptor_contract'] = contract['adaptor_contract']
        if contract != expected_contract:
            raise StructureSelectionError('Altered none-mode skip/cap contract')
    elif engine == 'rnastructure':
        from split_probe_designer.full_probe_qc.rnastructure_adapter import resolve_execution_environment
        current = resolve_execution_environment({'asset_db_path':context.get('asset_db_path','')})
        if ('cap' not in contract or contract.get('mode') != MODE
                or contract.get('structure_qc_mode') != 'rnastructure' or contract.get('cap') is not None
                or contract.get('temperature_kelvin') != 310.15
                or contract.get('warn_threshold') != structure_settings['alert_threshold']
                or contract.get('reject_threshold') != structure_settings['score_reference']
                or contract.get('timeout_seconds') != 60
                or contract.get('score_contract') != 'weighted_score_v1'
                or contract.get('fold_arguments') != ['--DNA','--MFE','--temperature','310.15']
                or contract.get('efn2_arguments') != ['--DNA','--simple','--temperature','310.15','--ne']
                or contract.get('authoritative_energy_source') != 'efn2_simple_ct_recalculation'
                or contract.get('fold_header_energy_role') != 'prediction_diagnostic'
                or contract.get('fold_executable') != current['Fold']
                or contract.get('efn2_executable') != current['efn2']
                or contract.get('datapath') != current['DATAPATH']
                or file_identity(Path(contract['fold_executable']))['sha256'] != contract.get('fold_executable_sha256')
                or file_identity(Path(contract['efn2_executable']))['sha256'] != contract.get('efn2_executable_sha256')
                or not str(contract.get('fold_version','')).startswith('Fold: Version 6.6 ')
                or not str(contract.get('efn2_version','')).startswith('efn2: Version 6.6 ')):
            raise StructureSelectionError('Altered RNAstructure tool/thermodynamic/cap contract')
    elif ('cap' not in contract or contract.get('mode') != MODE or contract.get('structure_qc_mode', 'viennarna') != 'viennarna' or contract.get('cap') is not None or contract.get('version') != 'RNAfold 2.7.2'
            or contract.get('temperature_c') != 37.0
            or contract.get('warn_threshold') != structure_settings['alert_threshold']
            or contract.get('reject_threshold') != structure_settings['score_reference']
            or contract.get('salt_molar_default') != 1.021
            or contract.get('dangles_default') != 2 or contract.get('timeout_seconds') != 60
            or contract.get('score_contract') != 'weighted_score_v1'
            or contract.get('command') != [contract['executable'], '--noPS', '-P', 'DNA', '-T', '37.00']
            or file_identity(Path(contract['executable']))['sha256'] != contract.get('executable_sha256')):
        raise StructureSelectionError('Altered tool/chemistry/cap contract')
    children = [dict(r) for r in conn.execute('SELECT * FROM child_candidate')]
    from . import annotation_integrity as integrity
    integrity.candidate_inputs(root,conn,children)
    pr = [dict(r) for r in conn.execute('SELECT * FROM candidate_primer3_eval')]
    for row in pr:
        row['left_tm'], row['right_tm'] = row['base_left_tm'], row['base_right_tm']
    filtered, _ = w._apply_tm_filters_and_preference(run_context=context, candidate_primer3_rows=pr, emit=lambda _:None)
    _, _, _, ranked = w._select_qc_candidate_subset(run_context=context, child_rows=children, candidate_primer3_rows=filtered)
    by_id = {r['candidate_id']:r for r in ranked}
    saved_scores = {r['candidate_id']:r for r in conn.execute('SELECT * FROM candidate_score')}
    if set(saved_scores) != set(by_id) or any(saved_scores[cid]['selection_score'] != row['selection_score'] for cid,row in by_id.items()):
        raise StructureSelectionError('Changed cheap scoring/eligible population')
    metric_profile = _persisted_metric_profile(root, run_id, engine) if engine != 'none' else 'NESTED_BASE_PAIR'
    outcomes = {}
    for record in conn.execute('SELECT * FROM r5_structure_outcome'):
        cid = record['candidate_id'];row = by_id.get(cid)
        if row is None or record['target_id'] != row['target_id'] or record['anchor_id'] != row['anchor_id']:
            raise StructureSelectionError('Orphan/mismatched QC parent')
        ev = json.loads(record['evidence_json'])
        token = _metric_validation_profile.set(metric_profile)
        try:
            validate_pair(ev,row,contract)
        finally:
            _metric_validation_profile.reset(token)
        if record['outcome'] != ev['outcome']:
            raise StructureSelectionError('QC outcome mismatch')
        outcomes[cid] = ev
    if engine == 'none':
        integrity.score_rows(saved_scores,by_id,outcomes,context,skipped=True)
        skips=list(conn.execute('SELECT * FROM r5_structure_skip'))
        expected_skip=dict(
            structure_qc_mode='none', structure_qc_status='SKIPPED',
            mfe='NOT_APPLICABLE', structure_quality='NOT_APPLICABLE',
            structure_rejection='NOT_APPLICABLE', structure_reselection='SKIPPED',
            inactive_thresholds=contract['inactive_thresholds'], structure_tool_calls=0,
        )
        if (len(skips)!=1 or skips[0]['run_id']!=run_id or skips[0]['structure_qc_mode']!='none'
                or skips[0]['structure_qc_status']!='SKIPPED'
                or skips[0]['structure_reselection_status']!='SKIPPED'
                or json.loads(skips[0]['evidence_json'])!=expected_skip):
            raise StructureSelectionError('Missing/forged mandatory none-mode skipped-state evidence')
        traces=list(conn.execute('SELECT * FROM r5_selection_iteration'))
        if outcomes or traces:
            raise StructureSelectionError('None mode contains fabricated structure outcome or reselection')
        final=schedule(ranked,w._weighted_interval_schedule_rows)
    else:
        if ('r5_structure_skip' in tables
                and conn.execute('SELECT count(*) FROM r5_structure_skip').fetchone()[0]):
            raise StructureSelectionError('Structure-engine run contains forged skipped-state evidence')
        integrity.score_rows(saved_scores,by_id,outcomes,context)
        available = list(ranked);seen=set();traces=list(conn.execute('SELECT * FROM r5_selection_iteration ORDER BY iteration'))
        if not traces:
            raise StructureSelectionError('Missing reselection proof')
        final=[]
        for number_, record in enumerate(traces,1):
            trace=json.loads(record['trace_json']);chosen=schedule(available,w._weighted_interval_schedule_rows)
            ids=[r['candidate_id'] for r in chosen];new=[cid for cid in ids if cid not in seen]
            if type(trace.get('iteration')) is not int or record['iteration']!=number_ or trace.get('iteration')!=number_ or trace.get('scheduled')!=ids or trace.get('evaluated')!=new:
                raise StructureSelectionError('Forged/capped reselection trace')
            if any(cid not in outcomes for cid in new):
                raise StructureSelectionError('Missing structure evaluation')
            seen.update(new);rejected=[cid for cid in ids if outcomes[cid]['outcome']=='REJECT']
            if trace.get('rejected')!=rejected or type(trace.get('converged')) is not bool or trace['converged'] != (not rejected):
                raise StructureSelectionError('Forged convergence/rejection semantics')
            if not rejected:
                if number_!=len(traces):raise StructureSelectionError('Extra iteration after convergence')
                final=chosen
            available=[r for r in available if r['candidate_id'] not in set(rejected)]
        if set(outcomes)!=seen or json.loads(traces[-1]['trace_json'])['converged'] is not True:
            raise StructureSelectionError('Extra outcomes/incomplete convergence')
    persisted=list(conn.execute('SELECT * FROM display_candidate_subset ORDER BY rank_index'))
    if [r['candidate_id'] for r in persisted]!=[r['candidate_id'] for r in final]:
        raise StructureSelectionError('Final set differs from uncapped PASS scheduling (possible cap censorship)')
    if any(r['selection_reason']!=MODE or r['rank_index']!=i or r['tile_start_1based']!=by_id[r['candidate_id']]['tile_start_1based'] or r['tile_end_1based']!=by_id[r['candidate_id']]['tile_end_1based'] for i,r in enumerate(persisted,1)):
        raise StructureSelectionError('Forged final rank/coordinates/mode')
    integrity.selected_rows(persisted,final)
    journal=json.loads((root/'tool_invocations.json').read_text());calls=journal['calls']
    if engine == 'none':
        structure_tools={'RNAfold','RNAduplex','Fold','Fold-smp','efn2','efn2-smp','bifold','bifold-smp'}
        if any(call.get('command') and Path(str(call['command'][0])).name in structure_tools for call in calls):
            raise StructureSelectionError('None mode contains a structure-tool invocation')
        summary=json.loads((root/'r5_selection_summary.json').read_text())
        if summary.get('contract')!=contract or summary.get('rounds')!=[]:
            raise StructureSelectionError('None-mode summary/DB contract mismatch')
        expected_summary=dict(
            selection_mode=MODE, structure_qc_mode='none', structure_qc_status='SKIPPED',
            structure_reselection='SKIPPED', subset_limit=None, scientific_cap=None,
            eligible_for_ranking_count=len(ranked), subset_candidate_count=len(final),
            subset_target_count=len({r['target_id'] for r in final}), iteration_count=0,
            evaluated_pairs=0, rejected_pairs=0, cache_entries=0, RNAfold_calls=0,
            structure_tool_calls=0,
        )
        if summary.get('summary')!=expected_summary:
            raise StructureSelectionError('Forged none-mode selection summary')
        result=json.loads((root/'result_stub.json').read_text())
        if result.get('status')!='completed' or result.get('design_defaults_snapshot')!=context['design_defaults_snapshot'] or result['display_candidate_subset_summary']!=summary['summary']:
            raise StructureSelectionError('False completed/effective snapshot mismatch')
        verify_native_exports(root,conn,run_id,{r['candidate_id'] for r in final})
        return 'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'
    if engine == 'rnastructure':
        for executable, prefix in ((contract['fold_executable'],'Fold: Version 6.6 '),
                                   (contract['efn2_executable'],'efn2: Version 6.6 ')):
            if prefix not in journal.get('tools',{}).get(executable,{}).get('version_text',''):
                raise StructureSelectionError('Missing qualified RNAstructure version capture')
        fold_calls=[call for call in calls if call.get('command') and call['command'][0]==contract['fold_executable'] and '--MFE' in call['command']]
        efn2_calls=[call for call in calls if call.get('command') and call['command'][0]==contract['efn2_executable'] and '--ne' in call['command']]
        unique={ev['cache_key']:ev for ev in outcomes.values()}
        expected_datapath={'DATAPATH':contract['datapath']['path']}
        def retained_output(call, wanted_sha):
            matches=[item for item in call.get('generated_files',[]) if item.get('uncompressed_sha256')==wanted_sha]
            if len(matches)!=1:raise StructureSelectionError('Missing/duplicate RNAstructure retained output')
            item=matches[0];retained=contained_path(root,item['path'])
            if file_identity(retained)['sha256'] != item.get('sha256'):
                raise StructureSelectionError('Tampered RNAstructure retained compressed output')
            raw=gzip.decompress(retained.read_bytes())
            if hashlib.sha256(raw).hexdigest()!=wanted_sha:
                raise StructureSelectionError('Tampered RNAstructure retained output')
            return raw
        for ev in unique.values():
            for result in ev['strands']:
                detail=result['detail_json']
                matching_fold=[call for call in fold_calls if call.get('environment')==expected_datapath
                               and any(arg.get('uncompressed_sha256')==detail['ct_sha256'] for arg in call.get('generated_files',[]))]
                matching_efn2=[call for call in efn2_calls if call.get('environment')==expected_datapath
                               and any(arg.get('sha256')==detail['ct_sha256'] for arg in call.get('existing_file_arguments',[]))
                               and any(arg.get('uncompressed_sha256')==detail['energy_sha256'] for arg in call.get('generated_files',[]))]
                if len(matching_fold)!=1 or len(matching_efn2)!=1:
                    raise StructureSelectionError('Missing/altered RNAstructure execution linkage')
                if retained_output(matching_fold[0],detail['ct_sha256']).decode()!=detail['ct_text']:
                    raise StructureSelectionError('RNAstructure CT evidence differs')
                if retained_output(matching_efn2[0],detail['energy_sha256']).decode()!=detail['energy_text']:
                    raise StructureSelectionError('RNAstructure energy evidence differs')
                if any(call.get('status')!='COMPLETED' or call.get('returncode')!=0
                       for call in (matching_fold[0],matching_efn2[0])):
                    raise StructureSelectionError('Failed RNAstructure invocation')
        if len(fold_calls)!=2*len(unique) or len(efn2_calls)!=2*len(unique):
            raise StructureSelectionError('Unexpected/missing RNAstructure evaluations')
        summary=json.loads((root/'r5_selection_summary.json').read_text())
        if summary.get('contract')!=contract or summary.get('rounds')!=[json.loads(r['trace_json']) for r in traces]:
            raise StructureSelectionError('Summary/DB scientific contract mismatch')
        if summary['summary']['subset_candidate_count']!=len(final) or summary['summary']['scientific_cap'] is not None:
            raise StructureSelectionError('Final count/cap mismatch')
        result=json.loads((root/'result_stub.json').read_text())
        if result.get('status')!='completed' or result.get('design_defaults_snapshot')!=context['design_defaults_snapshot'] or result['display_candidate_subset_summary']!=summary['summary']:
            raise StructureSelectionError('False completed/effective snapshot mismatch')
        verify_native_exports(root,conn,run_id,{r['candidate_id'] for r in final})
        return 'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'
    tool=journal.get('tools',{}).get(contract['executable'],{})
    if 'RNAfold 2.7.2' not in tool.get('version_text',''):
        raise StructureSelectionError('Missing qualified tool version capture')
    raw_calls=[]
    for call in calls:
        if call.get('command')!=contract['command']:continue
        if call.get('status')!='COMPLETED' or call.get('returncode')!=0 or not call.get('stdin'):
            raise StructureSelectionError('Failed/partial RNAfold invocation')
        raw=contained_path(root,call['stdin']['path'])
        data=gzip.decompress(raw.read_bytes())
        if hashlib.sha256(data).hexdigest()!=call['stdin']['uncompressed_sha256']:
            raise StructureSelectionError('Tampered RNAfold input')
        raw_calls.append((call,data.decode()))
    unique={}
    for ev in outcomes.values():unique[ev['cache_key']]=ev
    for ev in unique.values():
        for result in ev['strands']:
            detail=result['detail_json'];expected='>'+result['probe_id']+'\n'+detail['probe_seq_full']+'\n'
            matching=[call for call,data in raw_calls if data==expected]
            if len(matching)!=1 or matching[0].get('stdout_sha256')!=hashlib.sha256(detail['stdout'].encode()).hexdigest() or matching[0].get('stderr_sha256')!=hashlib.sha256(detail['stderr'].encode()).hexdigest():
                raise StructureSelectionError('Missing/altered full-oligo execution evidence')
    if len(raw_calls)!=2*len(unique):
        raise StructureSelectionError('Unexpected/missing RNAfold evaluations')
    summary=json.loads((root/'r5_selection_summary.json').read_text())
    if summary.get('contract')!=contract or summary.get('rounds')!=[json.loads(r['trace_json']) for r in traces]:
        raise StructureSelectionError('Summary/DB scientific contract mismatch')
    if summary['summary']['subset_candidate_count']!=len(final) or summary['summary']['scientific_cap'] is not None:
        raise StructureSelectionError('Final count/cap mismatch')
    result=json.loads((root/'result_stub.json').read_text())
    if result.get('status')!='completed' or result.get('design_defaults_snapshot')!=context['design_defaults_snapshot'] or result['display_candidate_subset_summary']!=summary['summary']:
        raise StructureSelectionError('False completed/effective snapshot mismatch')
    verify_native_exports(root,conn,run_id,{r['candidate_id'] for r in final})
    return 'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'


def validate_export_rows(root, rows, settings, *, independent=False):
    """New-mode export boundary: verify before bytes are written; legacy is untouched."""
    if independent:
        from split_probe_designer.provenance import verify_saved_result
        verification=verify_saved_result(root)
    else:
        from split_probe_designer.provenance import verify_run
        verification=verify_run(root)
    if verification['run_status']!='completed' or verification['scientific_database']!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
        raise StructureSelectionError('Incomplete/unqualified R5 run cannot export')
    with sqlite3.connect((root/'run_db.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True) as conn:
        conn.row_factory=sqlite3.Row
        from .annotation_integrity import authority, equal, canonical_export_order
        expected=authority(conn)
    ids=[r.get('candidate_id') for r in rows]
    if len(set(ids))!=len(ids) or any(cid not in expected for cid in ids):
        raise StructureSelectionError('Export rejected/unknown/duplicate candidate')
    if settings.get('scope','all')=='all' and set(ids)!=set(expected):
        raise StructureSelectionError('Capped/incomplete all-selection export')
    canonical_export_order(expected, ids)
    for row in rows:
        wanted_row=expected[row['candidate_id']]
        if settings.get('include_rank'):
            displayed=str(row.get('final_rank_display') or row.get('final_rank') or row.get('rank') or '').strip()
            if displayed!=str(wanted_row['rank_index']):
                raise StructureSelectionError('Missing/modified authoritative export rank')
        equal(row.get('target_id'),wanted_row['target_id'],'export target ID')
        for key in ('tile_start_1based','tile_end_1based'):
            if key in row:equal(row[key],wanted_row[key],'export '+key)
        for key in ('final_rank','rank'):
            if key in row:equal(row[key],wanted_row['rank_index'],'export '+key)
        if row.get('final_rank_display') and str(row['final_rank_display'])!=str(wanted_row['rank_index']):
            raise StructureSelectionError('Export rank display mismatch')
        for key in ('target_display','target_name'):
            if key in row and row[key]!=wanted_row['target_name']:
                raise StructureSelectionError('Export target name mismatch')
        for side,display in (('left','p1_display_full'),('right','p2_display_full')):
            seq=row.get(display) or row.get(side+'_augmented_seq') or row.get(side+'_probe_seq')
            uses_full_oligo=bool(row.get(display) or row.get(side+'_augmented_seq'))
            wanted=expected[row['candidate_id']][side+('_augmented_seq' if uses_full_oligo else '_probe_seq')]
            if type(seq) is not str or seq.upper()!=wanted.upper():
                raise StructureSelectionError('Export full-oligo/arm nucleotide mismatch')


def existing_run_guard(root, run_id):
    """Read-only, idempotent completed CLI replay. Incomplete runs need a new ID."""
    from split_probe_designer.provenance import verify_run
    db=root/'run_db.sqlite3'
    attempted=(root/'run_identity.json').exists() or (root/'.provenance').exists()
    if not attempted and (root/'worker_status.json').is_file():
        try:
            status_record=json.loads((root/'worker_status.json').read_text())
            attempted=type(status_record) is not dict or status_record.get('status') in ('failed','aborted','completed','running')
        except ValueError:
            attempted=True
    file_marker=(root/'r5_selection_summary.json').exists() or (root/'r5_scientific_identity.json').exists()
    if not db.is_file() and not attempted and not file_marker:
        return None  # Pristine prepared input, including GUI pending status.
    try:
        context=json.loads((root/'run_context.json').read_text()) if (root/'run_context.json').is_file() else {}
    except ValueError as exc:
        print('[design-run][R5] preserved corrupted existing context; retry with a NEW run identity:',exc,flush=True)
        return 1
    marker=file_marker
    if db.is_file():
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
            marker=marker or any(row[0].startswith('r5_') for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    try:
        new_mode=enabled(context)
    except ValueError as exc:
        if attempted or marker:
            print('[design-run][R5] preserved malformed existing attempt; retry with a NEW run identity:',exc,flush=True)
            return 1
        raise
    if not marker and not new_mode:return None
    if not db.is_file():
        print('[design-run][R5] preserved interrupted pre-database attempt; retry with a NEW run identity',flush=True)
        return 1
    try:
        verified=verify_run(root)
        if verified.get('run_id')!=run_id or verified.get('run_status')!='completed' or verified.get('scientific_database')!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
            raise StructureSelectionError('Existing R5 run is incomplete or identity differs')
    except ValueError as exc:
        print('[design-run][R5] preserved existing incomplete run; retry with a NEW run identity:',exc,flush=True)
        return 1
    print('[design-run][R5] verified existing completed run; idempotent read-only replay',flush=True)
    return 0


def archive_native_export(root, conn, out_file, payload):
    """Keep native bytes inside the run manifest; generic/legacy format unchanged."""
    from split_probe_designer.provenance import file_identity
    sha=payload['export_sha256'];data=out_file.read_bytes()
    if hashlib.sha256(data).hexdigest()!=sha:raise StructureSelectionError('Export changed before archival')
    from .annotation_integrity import native_bytes
    native_bytes(root,conn,data,payload['source_candidate_ids_in_export_order'],payload['settings'],payload.get('header_contract'))
    name='r5_native_export_'+sha+'.fa';path=root/name
    if path.is_symlink():raise StructureSelectionError('Unsafe native export archive')
    if path.exists():
        if file_identity(path)['sha256']!=sha:raise StructureSelectionError('Immutable export archive collision')
    else:path.write_bytes(data)
    evidence=dict(run_id=payload['run_id'],artifact=name,sha256=sha,
                  ids=payload['source_candidate_ids_in_export_order'],settings=payload['settings'],header_contract=payload.get('header_contract'))
    conn.execute('CREATE TABLE IF NOT EXISTS r5_native_export_evidence (export_id TEXT PRIMARY KEY,evidence_json TEXT NOT NULL)')
    conn.execute('INSERT OR REPLACE INTO r5_native_export_evidence VALUES (?,?)',(str(out_file),canonical(evidence)))


def verify_native_exports(root, conn, run_id, final_ids):
    """Independent F6 proof of exported eligibility, completeness and native sequence bytes."""
    from split_probe_designer.provenance import contained_path, file_identity
    traces=list(conn.execute("SELECT * FROM provenance_export_trace WHERE export_type='FASTA'"))
    if not traces:return
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='r5_native_export_evidence'").fetchone():
        raise StructureSelectionError('Missing archived native export evidence')
    for trace in traces:
        evidence=conn.execute('SELECT evidence_json FROM r5_native_export_evidence WHERE export_id=?',(trace['export_id'],)).fetchone()
        if not evidence:raise StructureSelectionError('Orphan exported selection')
        ev=json.loads(evidence[0]);ids=ev['ids'];source_ids=json.loads(trace['source_candidate_ids_json'])
        if trace['run_id']!=run_id or ev['run_id']!=run_id or len(set(ids))!=len(ids) or any(type(cid) is not str or cid not in final_ids for cid in ids) or sorted(ids)!=source_ids:
            raise StructureSelectionError('Exported rejected/unknown/duplicate candidate')
        if ev['settings'].get('scope','all')=='all' and set(ids)!=set(final_ids):
            raise StructureSelectionError('Cap-censored complete export')
        path=contained_path(root,ev['artifact'])
        if file_identity(path)['sha256']!=trace['export_sha256'] or ev['sha256']!=trace['export_sha256']:
            raise StructureSelectionError('Native export byte identity mismatch')
        from .annotation_integrity import native_bytes
        native_bytes(root,conn,path.read_bytes(),ids,ev['settings'],ev.get('header_contract'))
        lines=path.read_text().splitlines()
        if len(lines)!=4*len(ids):raise StructureSelectionError('Missing/extra exported oligos')
        for index,cid in enumerate(ids):
            parent=conn.execute('SELECT * FROM candidate_primer3_eval WHERE candidate_id=?',(cid,)).fetchone()
            for side,arm,offset in (('left','P1',0),('right','P2',2)):
                header,seq=lines[4*index+offset:4*index+offset+2]
                key=side+'_augmented_seq'
                if not header.startswith('>') or not header.endswith('|'+arm) or seq.upper()!=parent[key].upper():
                    raise StructureSelectionError('Exported full-oligo sequence/arm mismatch')
                from .annotation_integrity import HEADER_CONTRACT, escape
                encoded_id = escape(cid) if ev.get('header_contract') == HEADER_CONTRACT else cid
                if ev['settings'].get('include_candidate_id') and 'candidate='+encoded_id not in header.split('|'):
                    raise StructureSelectionError('Exported candidate header mismatch')
