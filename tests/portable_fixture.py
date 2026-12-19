"""Synthetic TEST-only capture authority, writer lock, catalog and domain oracle.
No production input, original path or authorization is read or manufactured.
"""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import threading
import uuid

from split_probe_designer import portable_snapshot as ps

SOURCE = '4c7c56abd35999b7243cb2ad5c19679414660b1875594bd841e8d92625783882'


def domain(payload, images):
    """Independent synthetic schema oracle; never asserts real SPD science."""
    byrole = {x['role']:images[x['logical_path']] for x in payload['logical_files']}
    o, c = payload['original'], payload['capture']
    epoch, run = c['application_epoch'], o['run_id']
    for role in ['RUN_CONTEXT','EXECUTION_CONTRACT','RUN_IDENTITY','RECEIPT','PUBLICATION_JOURNAL','PUBLICATION_MARKER','EXPORT_MANIFEST','EXPORT_PROVENANCE']:
        doc = ps.parse(byrole[role])
        ps.require(doc['run_id']==run and doc['epoch']==epoch and doc['source']==payload['source']['sha256'], 'TEST_DOMAIN_RUN_EPOCH_SOURCE')
    receipt = ps.parse(byrole['RECEIPT'])
    ps.require(receipt['db_sha256']==ps.sha(byrole['ORIGINAL_RUN_DB']) and receipt['output_dir']==o['observed_root']['absolute_path'], 'TEST_RECEIPT_BINDING')
    dest=o['bound_destinations'][0]
    ps.require(dest['destination']==o['observed_root'] and dest['parent']['absolute_path']=='/TEST_ORIGINAL_PARENT', 'TEST_DESTINATION_IDENTITY')
    conn=sqlite3.connect(':memory:')
    try:
        conn.deserialize(byrole['ORIGINAL_RUN_DB'])
        ps.require(conn.execute('SELECT run_id,epoch FROM run_identity').fetchall()==[(run,epoch)], 'TEST_DB_IDENTITY')
        selected=conn.execute('SELECT name,sequence FROM selected_pair ORDER BY ordinal').fetchall()
        ps.require(selected==[('pair1','ACGTACGT')], 'TEST_SELECTED_PAIRS')
    finally:conn.close()
    ps.require(byrole['NATIVE_FASTA']==b'>pair1\nACGTACGT\n' and byrole['PLATE_CSV']==b'Name,Sequence\npair1,ACGTACGT\n', 'TEST_EXPORT_SEQUENCES')
    export=ps.parse(byrole['EXPORT_MANIFEST'])
    ps.require(export['fasta_sha256']==ps.sha(byrole['NATIVE_FASTA']) and export['csv_sha256']==ps.sha(byrole['PLATE_CSV']), 'TEST_EXPORT_LINKAGE')
    provenance=ps.parse(byrole['EXPORT_PROVENANCE'])
    ps.require(provenance['receipt_sha256']==ps.sha(byrole['RECEIPT']), 'TEST_PROVENANCE_RECEIPT')


def fixture(root):
    root.mkdir(); (root/'objects').mkdir()
    lock=threading.Lock()
    @contextmanager
    def freeze():
        with lock:yield ('TEST_AUTHORIZATION','TEST_EPOCH_1')
    schema=ps._schema('manifest')
    def fill(s):
        if '$ref' in s:return fill(schema['$defs'][s['$ref'].rsplit('/',1)[1]])
        if 'const' in s:return s['const']
        if 'enum' in s:return s['enum'][0]
        if 'anyOf' in s:
            if any(x.get('type')=='null' for x in s['anyOf']):return None
            return fill(s['anyOf'][0])
        t=s['type']
        if t=='object':return {k:fill(v) for k,v in s['properties'].items()}
        if t=='array':return []
        if t=='integer':return s.get('minimum',1)
        if t=='string':
            pat=s.get('pattern','')
            if '64' in pat:return '0'*64
            if '[89ab]' in pat:return str(uuid.uuid4())
            if 'objects/' in pat:return 'objects/placeholder'
            if '0|[1-9]' in pat:return '1'
            if '[0-9]{4}' in pat:return '2026-01-01T00:00:00Z'
            if '^0[0-7]' in pat:return '0600'
            return 'TEST_VALUE'
        if t=='null':return None
        raise AssertionError(s)
    m=fill(schema);p=m['payload'];p['snapshot_id']=str(uuid.uuid4())
    p['scope']='FROZEN_RUN_BUNDLE';p['requested_assurance']='AUTHENTICATED_CAPTURE'
    o=p['original'];o.update(run_id='TEST_RUN',attempt_id='TEST_ATTEMPT',strict_result_at_capture='STRICT_ORIGINAL_VERIFIED',original_identity_attestation='TRUSTED_CAPTURE_OBSERVATION',historical_preservation_claim='NO_HISTORICAL_EXCEPTION_CLAIM')
    identity={k:('0600' if k=='mode_octal' else '1') for k in schema['$defs']['observed_identity']['properties']};identity['absolute_path']='/TEST_ORIGINAL_PARENT/TEST_RUN'
    o['observed_root']=identity
    c=p['capture'];c.update(started_utc='2026-01-01T00:00:00Z',completed_utc='2026-01-01T00:00:01Z',capture_authorization_id='TEST_AUTHORIZATION',authority_id='TEST_AUTHORITY',operator_id='TEST_OPERATOR',trust_policy_id='TEST_POLICY',authentication_profile='OWNER_PINNED_CATALOG_V1',capture_sequence='1',nonce_hex='1'*64,application_epoch='TEST_EPOCH_1',writer_state='QUIESCENT_LOCKED',bundle_coherence='PROVEN_SINGLE_EPOCH',creation_tool_name='TEST_TOOL',creation_tool_version='1',creation_tool_source_sha256=SOURCE,host_platform='TEST_HOST',sqlite_version=sqlite3.sqlite_version,expires_utc=None)
    db=root/'objects/run.sqlite3'
    conn=sqlite3.connect(db)
    try:
        conn.executescript("CREATE TABLE run_identity(run_id TEXT,epoch TEXT);INSERT INTO run_identity VALUES('TEST_RUN','TEST_EPOCH_1');CREATE TABLE selected_pair(ordinal INT,name TEXT,sequence TEXT);INSERT INTO selected_pair VALUES(1,'pair1','ACGTACGT');")
        conn.commit()
    finally:conn.close()
    database_bytes=db.read_bytes()
    common={'run_id':o['run_id'],'epoch':c['application_epoch'],'source':SOURCE}
    files={'ORIGINAL_RUN_DB':('objects/run.sqlite3',database_bytes)}
    def add(role,name,obj):files[role]=(f'objects/{name}',obj if isinstance(obj,bytes) else ps.canonical(obj))
    for role in ['RUN_CONTEXT','EXECUTION_CONTRACT','RUN_IDENTITY','PUBLICATION_JOURNAL','PUBLICATION_MARKER']:
        add(role,role.lower()+'.json',dict(common))
    add('RECEIPT','receipt.json',dict(common,db_sha256=ps.sha(database_bytes),output_dir=identity['absolute_path']))
    add('NATIVE_FASTA','probe.fasta',b'>pair1\nACGTACGT\n');add('PLATE_CSV','plate.csv',b'Name,Sequence\npair1,ACGTACGT\n')
    add('EXPORT_MANIFEST','export.json',dict(common,fasta_sha256=ps.sha(files['NATIVE_FASTA'][1]),csv_sha256=ps.sha(files['PLATE_CSV'][1])))
    add('EXPORT_PROVENANCE','provenance.json',dict(common,receipt_sha256=ps.sha(files['RECEIPT'][1])))
    pkg=Path(ps.__file__).parent
    registry=(pkg/'qualified_source_registry.json').read_bytes();pin=(pkg/'qualified_registry.py').read_bytes();reg=json.loads(registry)
    add('SOURCE_MANIFEST','source.json',json.loads(Path(__file__).with_name('portable_gen23_source_manifest.json').read_text()))
    add('QUALIFIED_REGISTRY','registry.json',registry);add('SOURCE_PIN_BYTES','pin.py',pin)
    add('CAPTURE_REPORT','capture.json',dict(run_id=o['run_id'],epoch=c['application_epoch'],authorization=c['capture_authorization_id'],result='TEST_STRICT_CAPTURE_OBSERVED'))
    add('SCIENTIFIC_REPORT','science.json',dict(db_sha256=ps.sha(database_bytes),run_id=o['run_id'],epoch=c['application_epoch']))
    h=dict(history_database_original_path='/TEST_HISTORY_MUST_NOT_OPEN.sqlite3',history_database_sha256='a'*64,history_run_id=o['run_id'],history_record_output_dir=identity['absolute_path'],capture_binding_report_path='objects/history.json')
    row=dict(run_id=o['run_id'],output_dir=identity['absolute_path'],history_database_path=h['history_database_original_path'])
    h['history_row_domain_sha256']=ps.domain_hash('SPD_CAPTURED_HISTORY_ROW_V1',row);o['history_binding']=h
    add('HISTORY_BINDING_REPORT','history.json',dict(row,epoch=c['application_epoch'],history_database_sha256=h['history_database_sha256'],row_sha256=h['history_row_domain_sha256']))
    o.update(run_context_sha256=ps.sha(files['RUN_CONTEXT'][1]),execution_contract_sha256=ps.sha(files['EXECUTION_CONTRACT'][1]),strict_capture_report_path=files['CAPTURE_REPORT'][0],receipt_logical_paths=[files['RECEIPT'][0]],bound_destinations=[dict(destination=identity,parent=dict(identity,absolute_path='/TEST_ORIGINAL_PARENT'),receipt_logical_path=files['RECEIPT'][0])])
    c['freeze_report_path']=files['CAPTURE_REPORT'][0]
    s=p['source'];s.update(sha256=SOURCE,digest_file_count=82,identity_scheme='GIT_CHECKOUT',package_version='2.0.0',source_manifest_path=files['SOURCE_MANIFEST'][0],qualified_registry_generation=reg['generation'],qualified_registry_sha256=ps.sha(registry),qualified_pin_sha256=ps.sha(pin),registry_logical_path=files['QUALIFIED_REGISTRY'][0],pin_logical_path=files['SOURCE_PIN_BYTES'][0],qualification_assurance='QUALIFIED_LOCAL_IU06_SOURCE_BYTES_GIT_CLAIMS_INFORMATIONAL')
    d=p['database'];d.update(logical_path=files['ORIGINAL_RUN_DB'][0],original_db_logical_path=files['ORIGINAL_RUN_DB'][0],source_journal_mode='DELETE',source_wal_state='ABSENT',source_wal_sha256=None,consistency_strategy='QUIESCENT_CHECKPOINTED_BYTE_COPY',integrity_check_report_path=files['SCIENTIFIC_REPORT'][0],domain_validation_report_path=files['SCIENTIFIC_REPORT'][0],transformation_report_path=None)
    p['logical_files']=[]
    for role,(name,data) in files.items():
        (root/name).write_bytes(data)
        p['logical_files'].append(dict(logical_path=name,role=role,file_type='REGULAR',size_bytes=len(data),sha256=ps.sha(data),original_path='/TEST_CAPTURE_INPUT/'+name,original_sha256=ps.sha(data),transformation='BYTE_COPY'))
    a=m['authentication'];a.update(profile='OWNER_PINNED_CATALOG_V1',payload_sha256=ps.domain_hash(ps.DOMAIN,p),catalog_entry_id=str(uuid.uuid4()),catalog_entry_sha256='0'*64,key_id=None,key_fingerprint_sha256=None,signature_base64url=None)
    policy=ps.TestPolicy('TEST_AUTHORITY','TEST_OPERATOR','TEST_HOST','TEST_AUTHORIZATION','TEST_POLICY','TEST_RUN','1','1'*64,SOURCE,ps.sha(registry),ps.sha(pin),b'','0'*64,p['snapshot_id'],domain)
    return m,policy,freeze,lock


def admit_test_catalog(m,policy):
    """Separate fixture-operator action, never invoked by capture/verify."""
    p=m['payload'];e=dict(format='SPD_TRUSTED_CAPTURE_CATALOG_ENTRY',version=ps.VERSION,entry_id=m['authentication']['catalog_entry_id'],snapshot_id=p['snapshot_id'],payload_domain_sha256=ps.domain_hash(ps.DOMAIN,p),authority_id='TEST_AUTHORITY',capture_sequence=p['capture']['capture_sequence'],policy_id='TEST_POLICY',received_utc='2026-01-01T00:00:02Z',original_binding_domain_sha256=ps.domain_hash('SPD_ORIGINAL_BINDING_V1',p['original']),source_sha256=p['source']['sha256'],strict_capture_report_sha256=next(x['sha256'] for x in p['logical_files'] if x['role']=='CAPTURE_REPORT'),key_id=None,revocation_epoch='0',status='ACTIVE')
    raw=ps.canonical(e);m['authentication']['payload_sha256']=e['payload_domain_sha256'];m['authentication']['catalog_entry_sha256']=ps.sha(raw)
    return replace(policy,catalog_bytes=raw,catalog_pin=ps.sha(raw))

