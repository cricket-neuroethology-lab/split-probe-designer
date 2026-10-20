"""R5 semantic annotation checks from retained inputs; no expensive tool reruns."""
from __future__ import annotations
import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

HEADER_CONTRACT = 'R5_FIX2_PERCENT_HEADER_V1'

def fail(message):
    from .structure_selection import StructureSelectionError
    raise StructureSelectionError('Annotation integrity: '+message)

def escape(value):
    # Keep ordinary historical bytes intact; percent must escape first.
    return str(value).replace('%','%25').replace('|','%7C').replace('\r','%0D').replace('\n','%0A')

def unescape(value):
    return unquote(value)

def equal(actual, expected, field):
    from .structure_selection import number
    if type(expected) in (int,float):
        number(actual)
        if type(expected) is int and type(actual) is not int:fail('integer type '+field)
    elif expected is None:
        if actual is not None:fail('unexecuted value '+field)
    elif type(actual) is not type(expected):fail('type '+field)
    if type(expected) is dict:
        if set(actual)!=set(expected):fail('keys '+field)
        for key,value in expected.items():equal(actual[key],value,field+'.'+key)
    elif type(expected) is list:
        if len(actual)!=len(expected):fail('length '+field)
        for i,value in enumerate(expected):equal(actual[i],value,field+'.'+str(i))
    if actual != expected:fail('recomputed mismatch '+field)

def targets(root, conn):
    capture=root/'r5_scientific_identity.json'
    record=json.loads(capture.read_text()) if capture.is_file() else {}
    rows=record.get('target_mapping')
    saved={r['target_id']:dict(r) for r in conn.execute('SELECT * FROM target_input')}
    if record.get('schema')=='R5_FIX2_SCIENTIFIC_IDENTITY_V2' and type(rows) is not list:
        fail('NOT_VERIFIABLE: missing FIX2 target capture')
    if rows is None:
        # Historical producer deleted inputs. Bind sequences/IDs to the original
        # FASTA hash where canonical reconstruction is supported; display name
        # authority remains run DB, explicitly weaker than FIX2 capture.
        identity=json.loads((root/'run_identity.json').read_text())
        text=''.join('>'+cid+'\n'+row['sequence']+'\n' for cid,row in saved.items())
        if hashlib.sha256(text.encode()).hexdigest()!=identity.get('target_fasta_identity',{}).get('sha256'):
            fail('NOT_VERIFIABLE: historical target input serialization')
        rows=[dict(target_id=cid,target_name=row['target_name'],sequence=row['sequence']) for cid,row in saved.items()]
    mapped={}
    for row in rows:
        cid=row.get('target_id')
        if not cid or cid in mapped:fail('duplicate/missing retained target')
        if record.get('schema') == 'R5_FIX2_SCIENTIFIC_IDENTITY_V2':
            from split_probe_designer.io._owned_directory import validate_query_id
            try: validate_query_id(cid)
            except ValueError as exc: fail('retained query ID contract: ' + str(exc))
        mapped[cid]=row
    saved={r['target_id']:dict(r) for r in conn.execute('SELECT * FROM target_input')}
    if set(saved)!=set(mapped):fail('target population differs')
    for cid,row in saved.items():
        original=mapped[cid]
        for key in ('target_name','sequence'):
            equal(row[key],original[key],'target '+key)
        equal(row['length_nt'],len(original['sequence']),'target length')
    return saved

def candidate_inputs(root,conn,children):
    from . import design_run_stub as w
    mapping=targets(root,conn)
    rev=lambda s:s.translate(str.maketrans('ACGT','TGCA'))[::-1]
    for row in children:
        target=mapping.get(row['target_id'])
        if target is None:fail('orphan candidate target')
        for side in ('left','right'):
            start,end=row[side+'_start_1based'],row[side+'_end_1based']
            if type(start) is not int or type(end) is not int or not 1<=start<=end<=target['length_nt']:fail('candidate interval')
            seq=target['sequence'][start-1:end]
            for key,value in ((side+'_target_seq',seq),(side+'_seq',rev(seq)),(side+'_len_nt',end-start+1),
                              (side+'_low_complexity_score',round(w._dinucleotide_entropy(rev(seq)),4))):
                equal(row[key],value,key)
        if row['gap_start_1based']!=row['left_end_1based']+1 or row['gap_end_1based']!=row['right_start_1based']-1:fail('gap coordinates')
    return mapping

def score_rows(saved, ranked, outcomes, context, *, skipped=False):
    from . import design_run_stub as w
    cfg=w._score_contract_config(context)
    for cid,row in ranked.items():
        actual=saved[cid]
        for key in ('target_id','eligible_for_ranking','selection_score','tm_component_score',
                    'primer3_component_score','repeat_component_score','score_contract_version'):
            equal(actual[key],row[key],key)
        equal(json.loads(actual['normalization_params_json']),json.loads(row['normalization_params_json']),'normalization')
        weights=json.loads(row['component_weights_json']);quality=adjusted=None
        status='skipped' if skipped else 'not_requested'
        reason='structure_qc_mode_none' if skipped else None
        stage='final' if skipped else 'pre_structure'
        if cid in outcomes:
            status='completed';stage='final'
            quality=w._structure_component_quality(
                round(sum(q['score_raw'] for q in outcomes[cid]['strands'])/2, 4),
                reject_threshold=cfg['structure_score_reference'],
            )
            components=dict(tm=row['tm_component_score'],primer3=row['primer3_component_score'],repeat=row['repeat_component_score'],structure=quality)
            _,adjusted,weights=w._weighted_final_score(components,{k:cfg[k+'_quality_weight'] for k in components},mandatory_components=('tm','primer3','repeat'))
        for key,value in (('structure_component_score',quality),('structure_adjusted_score',adjusted),
                          ('structure_status',status),('structure_status_reason',reason),('stage',stage)):
            equal(actual[key],value,key)
        equal(json.loads(actual['component_weights_json']),weights,'weights')

def selected_rows(persisted,final):
    for actual,row in zip(persisted,final):
        for key in ('target_id','eligible_for_ranking','score_contract_version','selection_score','primer3_penalty'):
            equal(actual[key],row[key],'selected '+key)

def authority(conn):
    return {r['candidate_id']:dict(r) for r in conn.execute('''SELECT p.*,s.rank_index,s.tile_start_1based,s.tile_end_1based,
        t.target_name FROM candidate_primer3_eval p JOIN display_candidate_subset s USING(candidate_id)
        JOIN target_input t ON t.target_id=p.target_id''')}

def canonical_export_order(known, ids):
    """Check persisted rank evidence, never repair a caller-supplied ordering."""
    ranks = [row.get('rank_index') for row in known.values()]
    if (any(type(rank) is not int for rank in ranks)
            or sorted(ranks) != list(range(1, len(ranks) + 1))):
        fail('invalid canonical persisted export ranks')
    if (type(ids) is not list or any(type(cid) is not str for cid in ids)
            or len(ids) != len(set(ids)) or any(cid not in known for cid in ids)):
        fail('export unknown/duplicate candidate')
    wanted = [cid for cid in sorted(known, key=lambda cid: known[cid]['rank_index'])
              if cid in set(ids)]
    if ids != wanted:
        fail('noncanonical persisted selected-rank export order')

def label(context):
    pair=context.get('selected_adaptor_pair') or {}
    return str(context.get('selected_adaptor_pair_name') or pair.get('pair_name') or context.get('selected_adaptor_pair_id') or context.get('adapter_library_id') or 'Unknown').strip()

def expected_header(row,settings,context,arm,contract=None):
    encode=escape if contract==HEADER_CONTRACT else str
    fields=[]
    if settings.get('include_target'):
        name=row['target_name'].strip() or row['target_id']
        if settings.get('use_normalized_target_name') and str(settings.get('normalized_target_name') or '').strip():name=str(settings['normalized_target_name']).strip()
        fields.append(encode(str(settings.get('prefix') or '').strip()+name))
    if settings.get('include_rank'):fields.append('rank='+str(row['rank_index']))
    if settings.get('include_candidate_id'):fields.append('candidate='+encode(row['candidate_id']))
    if settings.get('include_tile'):fields.append('tile='+str(row['tile_start_1based'])+'-'+str(row['tile_end_1based']))
    if settings.get('include_penalty') and row['primer3_penalty']:fields.append('penalty='+str(row['primer3_penalty']))
    if settings.get('include_adapter'):fields.append('adapter='+encode(label(context)))
    fields.append(arm)
    if contract is None and any('|' in str(x) or '\n' in str(x) or '\r' in str(x) for x in (row['target_name'],row['candidate_id'],label(context))):fail('ambiguous legacy header NOT_VERIFIABLE')
    return '>'+'|'.join(fields)

def native_bytes(root,conn,data,ids,settings,contract=None):
    context=json.loads((root/'run_context.json').read_text());known=authority(conn)
    if contract not in (None,HEADER_CONTRACT):fail('unknown header contract')
    if len(ids)!=len(set(ids)) or any(cid not in known for cid in ids):fail('export unknown/duplicate candidate')
    if settings.get('scope','all')=='all' and set(ids)!=set(known):fail('incomplete export')
    canonical_export_order(known, ids)
    lines=data.decode('utf-8').splitlines()
    if len(lines)!=4*len(ids):fail('native record count')
    for i,cid in enumerate(ids):
        row=known[cid]
        for side,arm,offset in (('left','P1',0),('right','P2',2)):
            header,seq=lines[4*i+offset:4*i+offset+2]
            if header!=expected_header(row,settings,context,arm,contract):fail('native header '+cid+' '+arm)
            # include_adapter controls header metadata only; native R5 bodies are
            # always the full oligonucleotides used by structure qualification.
            key=side+'_augmented_seq'
            if seq!=row[key]:fail('native sequence '+cid+' '+arm)
