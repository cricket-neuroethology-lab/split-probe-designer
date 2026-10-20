"""Independent manuscript identity checks; unsigned evidence is not authentication."""
from __future__ import annotations
import gzip
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from contextlib import closing

LEGACY_SCHEMA = 'R5_FIX1_SCIENTIFIC_IDENTITY_V1'
SCHEMA = 'R5_FIX2_SCIENTIFIC_IDENTITY_V2'
REGISTERED_SCHEMA = 'R5_REGISTERED_ADAPTOR_SCIENTIFIC_IDENTITY_V1'
DEFAULT_TM = dict(tm_min=61.5, tm_pref=64.0, tm_max=66.5)
FIXED_CHEMISTRY = dict(salt_monovalent_mM=50.0, salt_divalent_mM=1.5, dntp_mM=.6,
                       dna_concentration_nM=50.0, tm_formula=1, salt_corrections=1)
# Kept as the complete qualified default for callers/tests that construct a
# snapshot. Tm values are user-selectable and are validated by range/order,
# while the remaining Primer3 chemistry stays fixed.
APPROVED = {**DEFAULT_TM, **FIXED_CHEMISTRY}
TAGS = dict(tm_min='PRIMER_MIN_TM', tm_pref='PRIMER_OPT_TM', tm_max='PRIMER_MAX_TM',
            salt_monovalent_mM='PRIMER_SALT_MONOVALENT', salt_divalent_mM='PRIMER_SALT_DIVALENT',
            dntp_mM='PRIMER_DNTP_CONC', dna_concentration_nM='PRIMER_DNA_CONC',
            tm_formula='PRIMER_TM_FORMULA', salt_corrections='PRIMER_SALT_CORRECTIONS')
FRAGMENTS = ('GGTACGCGAaa', 'aaAGGTAGGTGTAA')

def fail(message):
    from .structure_selection import StructureSelectionError
    raise StructureSelectionError('Scientific identity: '+message)

def chemistry(primer):
    if type(primer) is not dict:
        fail('missing Primer3 settings')
    for key in DEFAULT_TM:
        x = primer.get(key)
        if type(x) not in (int, float) or not math.isfinite(x) or not 0.0 <= x <= 120.0:
            fail('invalid/missing/incorrectly typed Primer3 '+key)
    if not primer['tm_min'] <= primer['tm_pref'] <= primer['tm_max']:
        fail('Primer3 Tm values must satisfy tm_min <= tm_pref <= tm_max')
    for key, value in FIXED_CHEMISTRY.items():
        x = primer.get(key)
        if type(x) not in (int, float) or not math.isfinite(x) or x != value:
            fail('unapproved/missing/incorrectly typed Primer3 '+key)
        if key in ('tm_formula', 'salt_corrections') and type(x) is not int:
            fail('Primer3 enum must be an integer: '+key)

def _legacy_context_identity(context, run_id):
    if type(context) is not dict or type(context.get('design_defaults_snapshot')) is not dict:
        fail('malformed context/effective snapshot')
    if type(run_id) is not str or not run_id.strip() or context.get('run_id') != run_id:
        fail('context run ID differs')
    chemistry(context.get('design_defaults_snapshot', {}).get('primer3'))
    if context.get('selected_adaptor_pair_id') != 'ISHpalette_A161':
        fail('unapproved adaptor pair')
    ids = [context.get('adaptor_5p_id'), context.get('adaptor_3p_id')]
    if any(type(x) is not str or not x.strip() for x in ids) or ids[0] == ids[1]:
        fail('invalid adaptor asset identities')
    expected = [dict(asset_id=ids[i], probe_side=side, sequence=FRAGMENTS[i]) for i,side in enumerate(('5p','3p'))]
    if context.get('adaptor_records') != expected:
        fail('adaptor orientation/sequence/asset identity mismatch')
    assets = context.get('selected_sequence_assets')
    if type(assets) is not list or len(assets) != 2:
        fail('missing registered asset snapshot')
    for i, asset in enumerate(assets):
        expected_fields = dict(asset_id=ids[i], asset_kind=('adaptor_5p','adaptor_3p')[i],
            raw_sequence=FRAGMENTS[i], normalized_sequence=FRAGMENTS[i].upper(), spacer_seq='AA',
            spacer_start_1based=(10,1)[i], spacer_end_1based=(11,2)[i],
            validation_status='valid', is_enabled=1)
        if type(asset) is not dict or any(type(asset.get(k)) is not type(v) or asset[k] != v for k,v in expected_fields.items()):
            fail('registered A161 sequence/spacer snapshot differs')
    primer = context['design_defaults_snapshot']['primer3']
    return dict(run_id=run_id, pair_id='ISHpalette_A161', asset_ids=ids,
                fragments=list(FRAGMENTS), fragment_sha256=[hashlib.sha256(s.encode()).hexdigest() for s in FRAGMENTS],
                primer3={key: primer[key] for key in APPROVED},
                effective_snapshot=context['design_defaults_snapshot'])

def context_identity(context, run_id, *, schema=SCHEMA):
    """Keep historical A161 contracts exact; validate new registered DNA pairs.

    Compatibility is an in-silico DNA/terminal-spacer contract, not biological
    initiator qualification. Every selected full oligo still undergoes the
    configured structure engine and unchanged reject/reselection rules.
    """
    if schema in (SCHEMA, LEGACY_SCHEMA):
        return _legacy_context_identity(context, run_id)
    if schema != REGISTERED_SCHEMA:
        fail('unsupported scientific identity schema')
    if type(context) is not dict or type(context.get('design_defaults_snapshot')) is not dict:
        fail('malformed context/effective snapshot')
    if type(run_id) is not str or not run_id.strip() or context.get('run_id') != run_id:
        fail('context run ID differs')
    primer = context['design_defaults_snapshot'].get('primer3')
    chemistry(primer)
    pair_id = context.get('selected_adaptor_pair_id')
    ids = [context.get('adaptor_5p_id'), context.get('adaptor_3p_id')]
    if type(pair_id) is not str or not pair_id.strip():
        fail('select an enabled registered adaptor pair')
    if any(type(x) is not str or not x.strip() for x in ids) or ids[0] == ids[1]:
        fail('invalid adaptor asset identities')
    assets = context.get('selected_sequence_assets')
    if type(assets) is not list or len(assets) != 2:
        fail('missing registered asset snapshot')
    fragments = []
    for i, asset in enumerate(assets):
        side = ('5p', '3p')[i]
        if type(asset) is not dict:
            fail('missing registered '+side+' adaptor')
        raw = asset.get('raw_sequence')
        if type(raw) is not str or len(raw) < 3 or any(c not in 'ACGTacgt' for c in raw):
            fail(side+' adaptor requires canonical DNA with one terminal lowercase 2-nt spacer')
        start, end = ((len(raw)-1, len(raw)) if i == 0 else (1, 2))
        lower = [j for j, c in enumerate(raw, 1) if c.islower()]
        if lower != [start, end]:
            fail(side+' adaptor spacer must be exactly 2 lowercase bases at '+('the 3-prime end' if i == 0 else 'the 5-prime end')+'; re-register a compatible DNA adaptor')
        expected = dict(asset_id=ids[i], asset_kind='adaptor_'+side,
                        normalized_sequence=raw.upper(), spacer_seq=raw[start-1:end].upper(),
                        spacer_start_1based=start, spacer_end_1based=end,
                        validation_status='valid', is_enabled=1)
        if any(type(asset.get(k)) is not type(v) or asset[k] != v for k,v in expected.items()):
            fail(side+' registered sequence/spacer/enabled snapshot differs')
        fragments.append(raw)
    records = [dict(asset_id=ids[i], probe_side=side, sequence=fragments[i])
               for i,side in enumerate(('5p','3p'))]
    if context.get('adaptor_records') != records:
        fail('adaptor orientation/sequence/asset identity mismatch')
    adaptor_contract = dict(schema='REGISTERED_DNA_TERMINAL_SPACER_V1', pair_id=pair_id,
                            asset_ids=ids, fragments=fragments)
    return dict(run_id=run_id, pair_id=pair_id, asset_ids=ids,
                fragments=fragments,
                fragment_sha256=[hashlib.sha256(x.encode()).hexdigest() for x in fragments],
                primer3={key: primer[key] for key in APPROVED},
                effective_snapshot=context['design_defaults_snapshot'],
                adaptor_contract=adaptor_contract)

def capture(root, context, run_id):
    from split_probe_designer.provenance import atomic_json, file_identity
    record = context_identity(context, run_id, schema=REGISTERED_SCHEMA)
    asset_path = Path(context['asset_db_path'])
    # Registry accessors can migrate/write on read; use read-only SQLite.
    with closing(sqlite3.connect(asset_path.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        pair = db.execute('SELECT * FROM adaptor_pair WHERE pair_id=?',(record['pair_id'],)).fetchone()
        if pair is None or pair['adaptor_5p_asset_id'] != record['asset_ids'][0] or pair['adaptor_3p_asset_id'] != record['asset_ids'][1] or pair['is_enabled'] != 1:
            fail('registered pair differs from submitted context')
        assets = [dict(db.execute('SELECT * FROM sequence_asset WHERE asset_id=?',(x,)).fetchone() or {}) for x in record['asset_ids']]
        for actual, supplied in zip(assets, context['selected_sequence_assets']):
            for k in ('asset_id','asset_kind','raw_sequence','normalized_sequence','spacer_seq','spacer_start_1based','spacer_end_1based','is_enabled','validation_status'):
                if actual.get(k) != supplied[k]: fail('live registered asset differs: '+k)
        record['registered_pair'] = dict(pair)
        record['registered_assets'] = assets
    import csv
    with (root/'targets.tsv').open(newline='') as stream:
        record['target_mapping'] = list(csv.DictReader(stream,delimiter='\t'))
    record.update(schema=REGISTERED_SCHEMA, context_sha256=file_identity(root/'run_context.json')['sha256'])
    atomic_json(root/'r5_scientific_identity.json', record, immutable=True)
    return record

def boulder_records(text):
    current = {}
    for line in text.splitlines():
        if line == '=':
            if current: yield current
            current = {}
        elif '=' in line:
            k,v = line.split('=',1)
            if k in current: fail('duplicate Primer3 raw input tag')
            current[k] = v
    if current: fail('unterminated Primer3 input')

def verify(root, conn, context, run_id):
    from split_probe_designer.provenance import contained_path, file_identity
    identity = json.loads((root/'run_identity.json').read_text())
    if type(identity) is not dict:
        fail('malformed run identity')
    marker = identity.get('scientific_identity_contract')
    expected = context_identity(context, run_id, schema=marker if marker is not None else SCHEMA)
    result=json.loads((root/'result_stub.json').read_text())
    if type(result) is not dict or result.get('run_id') != run_id:
        fail('result run identity differs')
    for name in ('worker_status.json','worker_phase.json'):
        path=root/name
        if path.exists() and json.loads(path.read_text()).get('run_id')!=run_id:
            fail('worker state run identity differs')
    identity = json.loads((root/'run_identity.json').read_text())
    if type(identity) is not dict or identity.get('run_id') != run_id or identity.get('effective_parameters') != context['design_defaults_snapshot']:
        fail('input identity/effective parameters disagree')
    stored_chemistry=identity.get('primer3_chemistry')
    if type(stored_chemistry) is not dict or any(k not in stored_chemistry for k in FIXED_CHEMISTRY):
        fail('missing original chemistry')
    chemistry({**expected['primer3'], **stored_chemistry})
    for table in ('provenance_run_identity','provenance_candidate_trace','provenance_tool_identity','provenance_reference_identity','provenance_export_trace'):
        if any(row[0] != run_id for row in conn.execute('SELECT DISTINCT run_id FROM '+table)):
            fail('cross-run ancestry in '+table)
    marker = identity.get('scientific_identity_contract')
    declaration = json.loads(conn.execute('SELECT contract_json FROM r5_selection_contract').fetchone()[0])
    if type(declaration) is not dict:fail('malformed persisted selection contract')
    contract_marker = declaration.get('identity_contract')
    path = root/'r5_scientific_identity.json'
    has_input_table=bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='r5_input_identity'").fetchone())
    if marker is not None or contract_marker is not None or path.exists() or has_input_table:
        if marker not in (SCHEMA,LEGACY_SCHEMA,REGISTERED_SCHEMA) or contract_marker != marker or not path.is_file():
            fail('missing/downgraded FIX1 input capture')
        saved = json.loads(path.read_text())
        if type(saved) is not dict:fail('malformed immutable input capture')
        if not has_input_table:fail('missing FIX1 persisted input identity')
        declarations=list(conn.execute('SELECT * FROM r5_input_identity'))
        from .structure_selection import canonical
        if len(declarations)!=1 or tuple(declarations[0])!=(run_id,marker,canonical(saved)):
            fail('input identity DB/file/run linkage differs')
        if saved.get('schema') != marker or any(saved.get(k) != v for k,v in expected.items()) or saved.get('context_sha256') != file_identity(root/'run_context.json')['sha256']:
            fail('FIX1 immutable input capture mismatch')
        pair = saved.get('registered_pair',{})
        if pair.get('pair_id') != expected['pair_id'] or [pair.get('adaptor_5p_asset_id'),pair.get('adaptor_3p_asset_id')] != expected['asset_ids'] or pair.get('is_enabled') != 1:
            fail('FIX1 registered pair mismatch')
        assets=saved.get('registered_assets',[])
        if len(assets)!=2: fail('missing registered assets')
        for actual,supplied in zip(assets,context['selected_sequence_assets']):
            for k in ('asset_id','asset_kind','raw_sequence','normalized_sequence','spacer_seq','spacer_start_1based','spacer_end_1based','is_enabled','validation_status'):
                if type(actual.get(k)) is not type(supplied[k]) or actual[k]!=supplied[k]:fail('registered capture identity mismatch')
    else:
        if identity.get('context_identity',{}).get('sha256') != file_identity(root/'run_context.json')['sha256']:
            fail('historical R5 context changed since input capture')
    rows = {r['candidate_id']:dict(r) for r in conn.execute('SELECT * FROM candidate_primer3_eval')}
    for row in rows.values():
        if [row['adaptor_5p_asset_id'],row['adaptor_3p_asset_id']] != expected['asset_ids']:
            fail('candidate uses different adaptor assets')
        if row['left_augmented_seq'] != expected['fragments'][0].upper()+row['left_probe_seq'] or row['right_augmented_seq'] != row['right_probe_seq']+expected['fragments'][1].upper():
            fail('candidate full oligo assembly differs')
    needed={cid for cid,row in rows.items() if row['screen_pass']==1}
    seen=set();journal=json.loads((root/'tool_invocations.json').read_text())
    for call in journal['calls']:
        if Path(call['command'][0]).name not in ('primer3_core','primer3') or not call.get('stdin'):continue
        if call.get('status')!='COMPLETED' or call.get('returncode')!=0:fail('incomplete Primer3 invocation')
        ref=call['stdin'];raw=gzip.decompress(contained_path(root,ref['path']).read_bytes())
        if hashlib.sha256(raw).hexdigest()!=ref.get('uncompressed_sha256'):fail('raw Primer3 hash differs')
        for record in boulder_records(raw.decode()):
            name=record.get('SEQUENCE_ID','')
            if not name.startswith('BASE::'):fail('Primer3 must evaluate target-complementary arms')
            cid=name[6:]
            if cid not in needed or cid in seen:fail('orphan/duplicate Primer3 calculation')
            seen.add(cid);row=rows[cid]
            if record.get('SEQUENCE_PRIMER')!=row['left_probe_seq'] or record.get('SEQUENCE_PRIMER_REVCOMP')!=row['right_probe_seq']:
                fail('Primer3 input includes incorrect arms')
            for key,tag in TAGS.items():
                try:value=float(record[tag])
                except (KeyError,ValueError,TypeError):fail('missing/invalid raw Primer3 '+tag)
                if not math.isfinite(value) or value!=expected['primer3'][key]:fail('unapproved actual Primer3 '+tag)
    if seen!=needed:fail('missing actual Primer3 input records')
    return marker if marker else 'R5_RETAINED_INPUT_IDENTITY_CHECKED_NO_FIX1_CAPTURE'
