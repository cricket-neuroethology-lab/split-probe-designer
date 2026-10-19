"""Private native-export publication journal; not a public headless service.

Scientific verification stays in provenance._verify_run_science. This module
adds application publication ownership, durable detection and idempotent replay.
POSIX owner-only writers are the stated threat model; no process is signalled.
"""
from __future__ import annotations
from contextlib import closing, contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

_SCHEMA = 'R5_EXPORT_PUBLICATION_V1'
_IDENTITY = 'H5_FIX1_PUBLICATION_INTENT_V1'
_SAVED_RESULT = 'SAVED_SCIENTIFIC_RESULT_NEW_EXPORT_V1'
_FOLDER = '.export_publication'
_DECLARATION = '.export_publication_contract.json'
_owner = ContextVar('private_export_registration_owner', default=None)


def _fault(stage):
    """Fault-test hook, inert in production."""


def _error(message):
    from split_probe_designer.provenance import ProvenanceError
    raise ProvenanceError('Export publication: ' + message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def _save(path, value, immutable=False):
    from split_probe_designer.provenance import atomic_json
    # Reject NaN and malformed operational records rather than guess recovery.
    json.dumps(value, allow_nan=False)
    atomic_json(path, value, immutable=immutable)
    _sync_dir(path.parent)


def _read(path):
    if path.is_symlink(): _error('symlink journal/receipt')
    try: value = json.loads(path.read_text())
    except (OSError, ValueError) as exc: _error('unreadable journal/receipt: ' + str(exc))
    if type(value) is not dict: _error('journal/receipt must be an object')
    return value


def _context(root):
    return _read(root / 'run_context.json')


def _journal(root, path):
    j = _read(path)
    required = {'schema','id','run_id','state','ids','settings','destination','stage','text','sha256','context_sha256','parent_identity','stage_inode','archive_preexisted','historical_traces'}
    if (not required <= j.keys() or type(j.get('text')) is not str
            or type(j.get('destination')) is not str or type(j.get('parent_identity')) is not list
            or len(j.get('parent_identity', [])) != 2
            or any(type(x) is not int or x < 0 for x in j['parent_identity'])
            or type(j.get('historical_traces')) is not list):
        _error('incomplete/incorrectly typed journal')
    if (j.get('schema') != _SCHEMA or not re.fullmatch('[0-9a-f]{32}', str(j.get('id', '')))
            or path.name != j['id'] + '.json' or j.get('run_id') != _context(root).get('run_id')
            or j.get('state') not in ('INTENT', 'STAGED', 'PUBLISHED', 'REGISTERING', 'COMMITTED')
            or type(j.get('ids')) is not list or len(set(j['ids'])) != len(j['ids'])
            or any(type(x) is not str or not x for x in j['ids'])
            or type(j.get('settings')) is not dict):
        _error('invalid/cross-run journal identity')
    if 'verification_scope' in j and j['verification_scope'] != _SAVED_RESULT:
        _error('unknown export verification scope')
    dest = Path(j['destination'])
    if not dest.is_absolute() or '..' in dest.parts or dest.name in ('', '.', '..'):
        _error('invalid destination')
    if j['stage'] != '.spd-export-' + j['id'] + '.stage': _error('stage ownership differs')
    data = j['text'].encode('utf-8')
    if _sha(data) != j['sha256']: _error('journal byte digest differs')
    if _sha((root / 'run_context.json').read_bytes()) != j['context_sha256']:
        _error('scientific context changed during publication')
    return j


def _marker(dest):
    return dest.with_name(dest.name + '.publication.json')


def _expected_marker(root, j):
    marker = dict(schema=_SCHEMA, root=str(root), id=j['id'], destination=j['destination'], sha256=j['sha256'])
    contract = j.get('identity_contract')
    if contract is not None:
        if contract != _IDENTITY: _error('unknown publication identity contract')
        intent = {key: j[key] for key in ('id', 'run_id', 'destination', 'parent_identity',
                  'context_sha256', 'sha256', 'ids', 'settings', 'stage',
                  'archive_preexisted', 'historical_traces')}
        if 'verification_scope' in j:
            intent['verification_scope'] = j['verification_scope']
        marker.update(identity_contract=_IDENTITY, intent_sha256=_sha(
            json.dumps(intent, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()))
    return marker


def _declaration(root):
    p = root / _DECLARATION
    return _read(p) if p.exists() or p.is_symlink() else None


def _traces(root):
    db = root / 'run_db.sqlite3'
    if not db.is_file(): return []
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn, conn:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='provenance_export_trace'").fetchone(): return []
        return [dict(x) for x in conn.execute("SELECT * FROM provenance_export_trace WHERE export_type='FASTA'")]


def _commit_receipt(root, j):
    return root / _FOLDER / (j['id'] + '.commit')


def _receipt(root, j):
    from split_probe_designer.provenance import _export_source_identity_core, file_identity
    if j.get('identity_contract') == _IDENTITY and j['state'] == 'COMMITTED':
        if _read(_commit_receipt(root, j)) != j:
            _error('committed journal differs from immutable commit receipt')
    dest = Path(j['destination'])
    _parent(j)
    if (type(j.get('stage_inode')) is not list or len(j['stage_inode']) != 2
            or any(type(x) is not int or x < 0 for x in j['stage_inode'])
            or [dest.lstat().st_dev, dest.lstat().st_ino] != j['stage_inode']):
        _error('committed destination inode differs')
    if dest.is_symlink() or not dest.is_file() or file_identity(dest)['sha256'] != j['sha256']:
        _error('published destination missing/substituted')
    if _read(_marker(dest)) != _expected_marker(root, j): _error('publication marker differs')
    source = _export_source_identity_core(dest)
    if source.get('linkage_status') != 'CAPTURED' or source.get('run_id') != j['run_id']:
        _error('sidecar absent or belongs to another run')
    p = _read(dest.with_suffix(dest.suffix + '.provenance.json'))
    if (p.get('publication_id') != j['id'] or p.get('publication_root') != str(root)
            or p.get('publication_contract') != _SCHEMA
            or p.get('source_candidate_ids_in_export_order') != j['ids']
            or p.get('settings') != j['settings']
            or p.get('verification_scope') != j.get('verification_scope')):
        _error('sidecar publication/settings/identity differs')
    rows = [x for x in _traces(root) if x['export_id'] == str(dest)]
    if (len(rows) != 1 or rows[0]['run_id'] != j['run_id']
            or rows[0]['export_sha256'] != j['sha256']
            or rows[0]['transform_contract_version'] != 'F6_EXPORT_PROVENANCE_V1/R5PUB:' + j['id']
            or json.loads(rows[0]['source_candidate_ids_json']) != sorted(j['ids'])):
        _error('DB registration differs')
    # Public/reopened receipt verification independently checks canonical F6 bytes.
    from split_probe_designer.jobs.annotation_integrity import native_bytes
    archive = root / ('r5_native_export_' + j['sha256'] + '.fa')
    if archive.is_symlink() or not archive.is_file() or file_identity(archive) != file_identity(dest):
        _error('committed native archive differs')
    with closing(sqlite3.connect((root/'run_db.sqlite3').as_uri()+'?mode=ro', uri=True)) as conn, conn:
        conn.row_factory = sqlite3.Row
        native_bytes(root, conn, dest.read_bytes(), j['ids'], j['settings'], p.get('header_contract'))
        native_bytes(root, conn, archive.read_bytes(), j['ids'], j['settings'], p.get('header_contract'))
    if j.get('revision'):
        revision = root / j['revision']
        if revision.parent != root / '.provenance' or file_identity(revision)['sha256'] != j['revision_sha256']:
            _error('committed revision missing/changed')


def _check_run(root):
    """Public verification gate: pending/corrupt/new unjournaled exports refuse."""
    root = Path(root).resolve()
    folder = root / _FOLDER
    if folder.is_symlink(): _error('journal directory substituted')
    paths = sorted(folder.glob('*.json')) if folder.is_dir() else []
    declaration = _declaration(root)
    tagged = [x for x in _traces(root) if '/R5PUB:' in x['transform_contract_version']]
    if not paths and declaration is None and not tagged: return 'HISTORICAL_NOT_RECORDED'
    if (not declaration or declaration.get('schema') != _SCHEMA
            or declaration.get('run_id') != _context(root).get('run_id') or not paths):
        _error('publication declaration/evidence missing')
    known = {}
    for path in paths:
        j = _journal(root, path)
        if j['state'] != 'COMMITTED': _error('incomplete publication requires recovery: ' + j['id'])
        _receipt(root, j)
        if j['destination'] in known: _error('duplicate publication destination')
        known[j['destination']] = j
    historical = declaration['historical_traces']
    for row in _traces(root):
        if row['export_id'] in known: continue
        old = next((x for x in historical if x['export_id'] == row['export_id']), None)
        if old != row: _error('unjournaled/substituted export trace')
    return 'VERIFIED_DURABLE_PUBLICATION'


def _metadata_classification(root):
    records = [_journal(root, path) for path in sorted((root/_FOLDER).glob('*.json'))]
    contracts = {j.get('identity_contract') for j in records}
    if contracts == {_IDENTITY}: return _IDENTITY
    if contracts == {None}: return 'LEGACY_V1_LIVE_PARENT_AND_F6_VALIDATED'
    return 'MIXED_LEGACY_V1_AND_H5_FIX1_VALIDATED'


def _check_external(dest):
    dest = Path(dest).absolute()
    dest = dest.parent.resolve() / dest.name
    marker = _marker(dest)
    if not marker.exists() and not marker.is_symlink():
        sidecar = dest.with_suffix(dest.suffix + '.provenance.json')
        if sidecar.is_file():
            # Existing legacy sidecar symlinks were a read-only supported input.
            # Only the new publication contract requires an owned plain sidecar.
            legacy_payload = json.loads(sidecar.read_text())
            if isinstance(legacy_payload, dict) and legacy_payload.get('publication_contract') == _SCHEMA:
                _error('publication marker missing')
        return
    m = _read(marker)
    if m.get('schema') != _SCHEMA or m.get('destination') != str(dest): _error('external marker identity differs')
    if not re.fullmatch('[0-9a-f]{32}', str(m.get('id', ''))):
        _error('invalid external publication ID')
    root = Path(m['root'])
    if not root.is_absolute() or '..' in root.parts:
        _error('invalid external publication root')
    j = _journal(root, root / _FOLDER / (m['id'] + '.json'))
    if m != _expected_marker(root, j):
        _error('external marker belongs to another publication')
    if j['state'] != 'COMMITTED': _error('Plate Export/source publication incomplete')
    _receipt(root, j)
    if j.get('verification_scope') == _SAVED_RESULT:
        from split_probe_designer.provenance import verify_saved_result
        proof = verify_saved_result(root)
        if proof.get('run_status') != 'completed' or proof.get('scientific_database') != 'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
            _error('saved scientific run is not qualified')


def _active(root):
    owner = _owner.get()
    if owner is not None and owner['root'] == str(Path(root).resolve()):
        os.fstat(owner['fd'])  # A closed/recycled unsupported owner is not authority.
        return owner
    return None


def _verification_for_registration(root):
    from split_probe_designer.provenance import _verify_run_science, verify_run
    if _active(root) is None:
        # Plate registration owns the same run lease. Only the explicit new
        # independent-native source scope may avoid unrelated historical receipts.
        from split_probe_designer.export.plate_order_integrity import _registration
        plate = _registration.get() or {}
        if not plate.get(Path(root).resolve(), {}).get('_independent_native_source'):
            return verify_run(root)
    proof = _verify_run_science(root)  # Every original scientific check still runs.
    return {**proof, 'export_publication': 'PENDING_INTERNAL_NOT_EXPORT_SUCCESS'}


def _publication_fields(root):
    owner = _active(root)
    if not owner: return {}
    fields = dict(publication_contract=_SCHEMA, publication_id=owner['id'], publication_root=owner['root'])
    if owner.get('verification_scope'):
        fields['verification_scope'] = owner['verification_scope']
    return fields


@contextmanager
def _lease(root):
    root = Path(root).resolve()
    info = root.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        _error('run root allows unowned writers')
    folder = root / _FOLDER
    if folder.is_symlink(): _error('journal directory symlink')
    folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder / 'owner.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_nlink != 1: _error('ambiguous lease ownership')
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: _error('another export publisher is active')
        yield fd
    finally: os.close(fd)


def _parent(j):
    p = Path(j['destination']).parent
    if p.is_symlink(): _error('destination parent symlink')
    info = p.lstat()
    if [info.st_dev, info.st_ino] != j['parent_identity']: _error('destination parent changed')
    if info.st_uid != os.getuid() or info.st_mode & 0o022: _error('destination parent allows unowned writers')
    return p


def _stage(j):
    parent = _parent(j)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if j.get('stage_inode') is None:
            raw = os.open(j['stage'], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            os.close(raw)
            info = os.stat(j['stage'], dir_fd=fd, follow_symlinks=False)
            j['stage_inode'] = [info.st_dev, info.st_ino]
        return fd
    except BaseException:
        os.close(fd)
        raise


def _advance(root, path, j, register, recovery, fd):
    dest = Path(j['destination'])
    _parent(j)
    _save(root / _DECLARATION,
          dict(schema=_SCHEMA, run_id=j['run_id'], historical_traces=j['historical_traces']), immutable=True)
    _save(_marker(dest), _expected_marker(root, j), immutable=True)
    _fault('before_native_write')
    parent_fd = _stage(j)
    try:
        _save(path, j)  # Persist stage inode before any content write.
        info = os.stat(j['stage'], dir_fd=parent_fd, follow_symlinks=False)
        if [info.st_dev, info.st_ino] != j['stage_inode']: _error('stage file substituted')
        stage_path = dest.parent / j['stage']
        data = j['text'].encode('utf-8')
        if stage_path.is_symlink(): _error('stage symlink')
        if not dest.exists():
            raw = os.open(j['stage'], os.O_WRONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
            with os.fdopen(raw, 'wb') as stream:
                stream.truncate(0)
                stream.write(data[:len(data)//2])
                _fault('during_temporary_write')
                stream.write(data[len(data)//2:])
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(parent_fd)
            j['state'] = 'STAGED'; _save(path, j)
            _fault('after_temporary_flush')
            _parent(j); _fault('before_final_publication')
            os.link(j['stage'], dest.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
            os.fsync(parent_fd)
        elif (dest.is_symlink() or not recovery
              or [dest.lstat().st_dev, dest.lstat().st_ino] != j['stage_inode']
              or _sha(dest.read_bytes()) != j['sha256']):
            _error('destination collision/substitution; never overwrite')
        if _sha(dest.read_bytes()) != j['sha256']: _error('published bytes changed')
        j['state'] = 'PUBLISHED'; _save(path, j)
        _fault('after_final_publication')
    finally: os.close(parent_fd)
    _parent(j)
    token = _owner.set(dict(root=str(root), id=j['id'], fd=fd,
                            verification_scope=j.get('verification_scope')))
    try:
        if recovery:
            _fault('during_recovery')
            # Repair only this attempt's new archive, never a pre-existing one.
            archive = root / ('r5_native_export_' + j['sha256'] + '.fa')
            if archive.is_symlink(): _error('archive symlink')
            if archive.exists() and _sha(archive.read_bytes()) != j['sha256']:
                if j['archive_preexisted']: _error('prior committed archive changed')
                from split_probe_designer.jobs.annotation_integrity import native_bytes, HEADER_CONTRACT
                with closing(sqlite3.connect((root/'run_db.sqlite3').as_uri()+'?mode=ro',uri=True)) as conn, conn:
                    conn.row_factory=sqlite3.Row
                    native_bytes(root,conn,j['text'].encode(),j['ids'],j['settings'],HEADER_CONTRACT)
                temporary = root / ('.archive-recovery-' + j['id'])
                with temporary.open('xb') as stream:
                    stream.write(j['text'].encode());stream.flush();os.fsync(stream.fileno())
                os.replace(temporary, archive);_sync_dir(root)
            with closing(sqlite3.connect(root / 'run_db.sqlite3')) as conn, conn:
                busy, _, _ = conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                if busy: _error('recovery checkpoint busy')
            from split_probe_designer.provenance import finalize_run
            finalize_run(root,run_id=j['run_id'],status='completed')
        j['state']='REGISTERING';_save(path,j);_fault('before_db_registration')
        register(dest, [{'candidate_id': x} for x in j['ids']], j['settings'], j['text'])
        _fault('after_db_registration');_fault('during_sidecar_manifest')
        _parent(j)
        for file in (dest, dest.with_suffix(dest.suffix+'.provenance.json'),root/'run_db.sqlite3',root/'provenance_manifest.json',root/('r5_native_export_'+j['sha256']+'.fa')):
            raw=os.open(file,os.O_RDONLY|os.O_NOFOLLOW)
            try:os.fsync(raw)
            finally:os.close(raw)
        _sync_dir(dest.parent);_sync_dir(root);_sync_dir(root/'.provenance')
        revisions=dest.parent/'.provenance-exports'
        if revisions.is_dir():_sync_dir(revisions)
        _fault('before_final_verification')
        _verification_for_registration(root)
        _receipt(root,j)
        pointer=_read(root/'provenance_manifest.json')
        committed = dict(j, revision=pointer['revision'], revision_sha256=pointer['sha256'], state='COMMITTED')
        # Immutable final record precedes the mutable journal pointer. Recovery
        # recognizes only the precise REGISTERING-without-revision closing window.
        _save(_commit_receipt(root, committed), committed, immutable=True)
        _fault('after_commit_receipt_before_journal')
        j = committed; _save(path,j)
    finally:_owner.reset(token)
    if j.get('verification_scope') == _SAVED_RESULT:
        # A fresh save proves its own receipt, never repairs older destinations.
        _receipt(root, j)
    else:
        _check_run(root)
    return dest.with_suffix(dest.suffix+'.provenance.json')


def _recover(root, register):
    root=Path(root).resolve()
    folder=root/_FOLDER
    if not folder.exists():return []
    result=[]
    with _lease(root) as fd:
        for path in sorted(folder.glob('*.json')):
            j=_journal(root,path)
            if j.get('verification_scope') == _SAVED_RESULT and j['state'] != 'COMMITTED':
                _error('interrupted independent save: preserve its evidence and choose a new path; automatic legacy recovery is not authorized')
            if j['state']=='COMMITTED':
                _receipt(root,j);_fault('during_repeated_recovery');continue
            sealed = _commit_receipt(root, j)
            if j.get('identity_contract') == _IDENTITY and sealed.exists():
                if j['state'] != 'REGISTERING' or 'revision' in j or 'revision_sha256' in j:
                    _error('committed transaction state was altered')
                committed = _read(sealed)
                if (committed.get('state') != 'COMMITTED'
                        or {k: v for k, v in committed.items() if k not in ('revision', 'revision_sha256', 'state')}
                           != {k: v for k, v in j.items() if k != 'state'}):
                    _error('closing-window immutable record differs')
                _receipt(root, committed)
                _save(path, committed)
                result.append(Path(committed['destination']).with_suffix(Path(committed['destination']).suffix+'.provenance.json'))
                continue
            result.append(_advance(root,path,j,register,True,fd))
    _check_run(root)
    return result


def _publish(root, dest, ids, settings, text, register, *, independent=False):
    from split_probe_designer.provenance import verify_run
    root=Path(root).resolve();dest=Path(dest).absolute()
    if dest.is_symlink(): _error('destination symlink')
    dest=dest.parent.resolve()/dest.name
    if not ids or not text.strip():
        _error('zero selection is VERIFIED_ZERO_NO_EXPORT, not a published FASTA')
    if independent:
        from split_probe_designer.provenance import verify_saved_result
        proof=verify_saved_result(root)
    else:
        _recover(root,register)
        proof=verify_run(root)
    if proof.get('run_status')!='completed' or proof.get('scientific_database')!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':
        _error('scientific run not qualified for publication')
    with _lease(root) as fd:
        for path in ([] if independent else sorted((root/_FOLDER).glob('*.json'))):
            j=_journal(root,path)
            if j['destination']==str(dest):
                if j['state']=='COMMITTED' and j['sha256']==_sha(text.encode()) and j['ids']==ids and j['settings']==settings:
                    _receipt(root,j);return dest.with_suffix(dest.suffix+'.provenance.json')
                _error('existing publication identity differs')
        if dest.exists() or dest.is_symlink() or dest.with_suffix(dest.suffix+'.provenance.json').exists() or dest.with_suffix(dest.suffix+'.provenance.json').is_symlink() or _marker(dest).exists() or _marker(dest).is_symlink():
            _error('pre-existing destination/sidecar/marker; choose a new path')
        if '..' in dest.parts or dest.parent.is_symlink():_error('ambiguous destination path')
        info=dest.parent.lstat()
        if info.st_uid!=os.getuid() or info.st_mode & 0o022:_error('destination parent allows unowned writers')
        ident=uuid.uuid4().hex;sha=_sha(text.encode());archive=root/('r5_native_export_'+sha+'.fa');declaration=_declaration(root)
        historical=declaration['historical_traces'] if declaration else _traces(root)
        j=dict(schema=_SCHEMA,identity_contract=_IDENTITY,id=ident,run_id=_context(root)['run_id'],context_sha256=_sha((root/'run_context.json').read_bytes()),
               destination=str(dest),parent_identity=[info.st_dev,info.st_ino],sha256=sha,text=text,ids=list(ids),settings=dict(settings),
               stage='.spd-export-'+ident+'.stage',stage_inode=None,state='INTENT',archive_preexisted=archive.exists(),historical_traces=historical)
        if independent:
            j['verification_scope'] = _SAVED_RESULT
        path=root/_FOLDER/(ident+'.json');_save(path,j,immutable=True)
        return _advance(root,path,j,register,False,fd)
