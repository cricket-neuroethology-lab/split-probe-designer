"""Read-only plate-order integrity shared by public run/CLI verification.

Historical F6 schema identifiers are retained solely for compatibility.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from split_probe_designer.provenance import ProvenanceError, file_identity

SCHEMA = 'SPD_PLATE_ORDER_INVENTORY_V1'
LEGACY_SCHEMA = 'F6_IDT_EXPORT_V1'
INVENTORY = '.plate_order_exports.json'


class PlateOrderIntegrityError(ProvenanceError):
    def __init__(self, classification: str, path: Path, detail: str):
        self.classification = classification
        self.artifact = str(path)
        super().__init__(f'Plate-order export {classification}: {path}: {detail}')


def _fail(kind, path, detail):
    raise PlateOrderIntegrityError(kind, Path(path), detail)


def _identity(path):
    path = Path(path)
    if path.is_symlink():
        _fail('CORRUPTED', path, 'symbolic link substituted for a required artifact')
    if not path.is_file():
        _fail('MISSING', path, 'required artifact is absent')
    try:
        return file_identity(path)
    except (OSError, ProvenanceError) as exc:
        _fail('UNVERIFIABLE', path, str(exc))


def _object(path):
    _identity(path)
    try:
        obj = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        _fail('CORRUPTED', path, f'invalid provenance JSON: {exc}')
    if type(obj) is not dict:
        _fail('CORRUPTED', path, 'expected an object')
    return obj


def _match(path, expected):
    if (type(expected) is not dict or set(expected) != {'sha256', 'size_bytes'}
            or type(expected.get('sha256')) is not str
            or len(expected['sha256']) != 64
            or any(c not in '0123456789abcdef' for c in expected['sha256'])
            or type(expected.get('size_bytes')) is not int or expected['size_bytes'] < 0):
        _fail('INCOMPLETE', path, 'required hash/size inventory is invalid')
    if _identity(path) != expected:
        _fail('CORRUPTED', path, 'recorded SHA256/size differs; preserve files and investigate')


def _payload(sidecar):
    from split_probe_designer.export.plate_transaction import pending_for
    pending = pending_for(sidecar)
    if (pending.exists() or pending.is_symlink()) and _registration.get() is None:
        _fail('INCOMPLETE', pending, 'Plate Export transaction is incomplete; preserve files for recovery')
    obj = _object(sidecar)
    if obj.get('schema') != LEGACY_SCHEMA:
        _fail('UNSUPPORTED', sidecar, 'unsupported plate-order provenance schema')
    if obj.get('format') not in ('csv', 'tsv', 'xlsx'):
        _fail('UNSUPPORTED', sidecar, 'unsupported plate-order format')
    if obj.get('transform_contract') != 'existing_idt_plate_assignment_unchanged':
        _fail('UNSUPPORTED', sidecar, 'unsupported plate assignment contract')
    revision = obj.get('revision')
    if type(revision) is not str or Path(revision).is_absolute() or '..' in Path(revision).parts:
        _fail('INCOMPLETE', sidecar, 'missing/unsafe immutable provenance revision')
    bare = {k: v for k, v in obj.items() if k != 'revision'}
    digest = hashlib.sha256(json.dumps(bare, sort_keys=True).encode()).hexdigest()
    required = str(Path('.provenance-exports') / f'{sidecar.name}-{digest}.json')
    if revision != required:
        _fail('CORRUPTED', sidecar, 'immutable revision reference differs')
    if _object(sidecar.parent / revision) != bare:
        _fail('CORRUPTED', sidecar, 'provenance differs from immutable revision')
    artifacts = obj.get('artifacts')
    if type(artifacts) is not list or len(artifacts) < 2:
        _fail('INCOMPLETE', sidecar, 'sequence/workbook and manifest inventory required')
    paths = []
    for row in artifacts:
        if type(row) is not dict or set(row) != {'path', 'sha256', 'size_bytes'}:
            _fail('INCOMPLETE', sidecar, 'invalid artifact inventory entry')
        name = row['path']
        if type(name) is not str or not name or Path(name).name != name or name in ('.', '..'):
            _fail('CORRUPTED', sidecar, 'artifact must be a contained filename')
        if name in paths:
            _fail('CORRUPTED', sidecar, 'duplicate artifact inventory entry')
        paths.append(name)
        _match(sidecar.parent / name, {k: row[k] for k in ('sha256', 'size_bytes')})
    # The writer always records one manifest plus >=1 ordered sequence payload.
    # Registered entries independently bind this entire list, including its count.
    if type(obj.get('sources')) is not list or not obj['sources']:
        _fail('INCOMPLETE', sidecar, 'source inventory required')
    from split_probe_designer.provenance import export_source_identity
    for source in obj['sources']:
        if type(source) is not dict or type(source.get('path')) is not str:
            _fail('INCOMPLETE', sidecar, 'invalid source identity')
        path = Path(source['path'])
        if not path.is_absolute():
            _fail('CORRUPTED', sidecar, 'source path must be absolute')
        try:
            actual = export_source_identity(path)
        except (OSError, ValueError, ProvenanceError) as exc:
            _fail('CORRUPTED', path, f'source identity cannot be verified: {exc}')
        if actual != source:
            _fail('CORRUPTED', path, 'source provenance identity differs')
    return obj


def _belongs(payload, run_id):
    return (type(payload.get('sources')) is list
            and any(type(x) is dict and x.get('run_id') == run_id for x in payload['sources']))


def verify_plate_export(sidecar, expected=None):
    """Verify one export without writes; optional registered identity is authoritative."""
    sidecar = Path(sidecar).absolute()
    if expected is not None:
        _match(sidecar, expected)
    obj = _payload(sidecar)
    return {'path': str(sidecar), **_identity(sidecar), 'artifact_count': len(obj['artifacts'])}


def _locations(root):
    folders = {root.parent}
    for path in (root / '.export_publication').glob('*.json'):
        j = _object(path)
        destination = j.get('destination')
        if type(destination) is str and Path(destination).is_absolute():
            folders.add(Path(destination).parent)
    return sorted(folders)


def verify_run_exports(root):
    """Check registered exports and discoverable legacy exports; never mutate."""
    root = Path(root).resolve()
    if not (root / 'run_context.json').exists() and not (root / INVENTORY).exists():
        return {'status': 'LEGACY_UNVERIFIABLE', 'exports': [], 'legacy_discovery_scope': []}
    context = _object(root / 'run_context.json')
    run_id = context.get('run_id')
    inventory = root / INVENTORY
    pending = root / '.provenance/finalization_pending.json'
    if pending.exists():
        _fail('INCOMPLETE', pending, 'run finalization is incomplete; explicit recovery required')
    pointer = root / 'provenance_manifest.json'
    if pointer.exists():
        ref = _object(pointer)
        revision = ref.get('revision')
        if type(revision) is not str or Path(revision).is_absolute() or '..' in Path(revision).parts:
            _fail('INCOMPLETE', pointer, 'missing/unsafe run provenance revision')
        revision_path = root / revision
        _match(revision_path, {k: ref.get(k) for k in ('sha256', 'size_bytes')})
        recorded = _object(revision_path).get('artifacts', [])
        for row in recorded:
            if type(row) is dict and row.get('path') == INVENTORY:
                _match(inventory, {k: row.get(k) for k in ('sha256', 'size_bytes')})
    known = {}
    registered = inventory.exists() or inventory.is_symlink()
    if registered:
        obj = _object(inventory)
        if obj.get('schema') != SCHEMA:
            _fail('UNSUPPORTED', inventory, 'unsupported inventory schema')
        if obj.get('run_id') != run_id or type(obj.get('exports')) is not list or not obj['exports']:
            _fail('INCOMPLETE', inventory, 'missing or cross-run export inventory')
        for entry in obj['exports']:
            if (type(entry) is not dict or set(entry) != {'path', 'sha256', 'size_bytes'}
                    or type(entry.get('path')) is not str or not Path(entry['path']).is_absolute()
                    or '..' in Path(entry['path']).parts or entry['path'] in known):
                _fail('CORRUPTED', inventory, 'invalid/duplicate export inventory')
            p = Path(entry['path'])
            verify_plate_export(p, {k: entry[k] for k in ('sha256', 'size_bytes')})
            if not _belongs(_object(p), run_id):
                _fail('CORRUPTED', p, 'export does not belong to this run')
            known[str(p)] = 'REGISTERED'
    # Archived writer revisions allow detection of a missing/corrupt legacy
    # sidecar without guessing from the extension of its sequence files.
    for folder in _locations(root):
        archive = folder / '.provenance-exports'
        if archive.is_symlink():
            _fail('CORRUPTED', archive, 'revision directory is a symbolic link')
        for path in sorted(archive.glob('*.json')):
            obj = _object(path)
            if obj.get('schema') != LEGACY_SCHEMA or not _belongs(obj, run_id):
                continue
            suffix = '-' + hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest() + '.json'
            if not path.name.endswith(suffix):
                _fail('CORRUPTED', path, 'immutable revision filename/hash differs')
            sidecar = folder / path.name[:-len(suffix)]
            if str(sidecar) not in known:
                verify_plate_export(sidecar)
                if not _belongs(_object(sidecar), run_id):
                    _fail('CORRUPTED', sidecar, 'export source run differs')
                known[str(sidecar)] = 'LEGACY_DISCOVERED'
    return {'status': 'VERIFIED_REGISTERED' if registered else ('VERIFIED_LEGACY_DISCOVERED' if known else 'LEGACY_UNVERIFIABLE'),
            'exports': sorted(known), 'legacy_discovery_scope': [str(p) for p in _locations(root)]}


def _contributing_roots(sources):
    roots = set()
    for source in sources:
        if source.get('linkage_status') != 'CAPTURED':
            continue  # Standalone historical FASTA remains supported.
        witness = _object(Path(source['sidecar']['path']).resolve())
        root = witness.get('publication_root')
        if not root:
            continue
        root = Path(root).resolve()
        if _object(root / 'run_context.json').get('run_id') != source.get('run_id'):
            _fail('CORRUPTED', root, 'source publication belongs to another run')
        roots.add(root)
    return sorted(roots)


from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
_registration = ContextVar('spd_plate_registration', default=None)


@contextmanager
def plate_registration(sources):
    """Lock and preflight all roots; restore this attempt's metadata on failure."""
    from split_probe_designer.provenance import verify_run
    from split_probe_designer.export._publication import _lease
    import os
    import tempfile
    roots = _contributing_roots(sources)
    active = _registration.get()
    if active is not None:
        if set(roots) != set(active):
            raise ProvenanceError('Plate Export registration root set changed')
        yield active
        return
    with ExitStack() as locks:
        for root in roots:
            locks.enter_context(_lease(root))
        proofs = {}
        for root in roots:
            # Newly independent native publications verify their own receipt and
            # full retained science. Unrelated historical FASTA destinations are
            # still checked by Strict RN02, not prerequisites of this new Plate.
            from split_probe_designer.export._publication import _SAVED_RESULT
            scoped = [source for source in sources
                      if source.get('linkage_status') == 'CAPTURED'
                      and _object(Path(source['sidecar']['path'])).get('publication_root') == str(root)]
            independent = bool(scoped) and all(
                _object(Path(source['sidecar']['path'])).get('verification_scope') == _SAVED_RESULT
                for source in scoped)
            if independent:
                from split_probe_designer.provenance import export_source_identity, verify_saved_result
                for source in scoped:
                    if export_source_identity(Path(source['path'])) != source:
                        _fail('CORRUPTED', root, 'independent source receipt differs')
                proof = verify_saved_result(root)
            else:
                proof = verify_run(root)
            if proof.get('status') != 'VERIFIED' or proof.get('run_status') != 'completed':
                _fail('INCOMPLETE', root, 'only an already completed verified run can register Plate Export')
            # LEGACY_PARENT_UNKNOWN remains legacy, never upgraded to strict R5.
            verify_run_exports(root)
            proofs[root] = dict(proof, _independent_native_source=independent)
        snapshots = {}
        for root in roots:
            for name in (INVENTORY, 'provenance_manifest.json', '.provenance/finalization_pending.json'):
                path = root / name
                if path.is_symlink():
                    _fail('CORRUPTED', path, 'registration metadata symbolic link')
                snapshots[path] = path.read_bytes() if path.exists() else None
        token = _registration.set(proofs)
        try:
            yield proofs
        except BaseException:
            try:
                for path, data in snapshots.items():
                    if data is None:
                        path.unlink(missing_ok=True)
                    else:
                        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                            temporary = Path(stream.name)
                            stream.write(data); stream.flush(); os.fsync(stream.fileno())
                        os.replace(temporary, path)
                for root in roots:
                    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                    try: os.fsync(fd)
                    finally: os.close(fd)
            except BaseException as recovery:
                raise ProvenanceError('Plate Export registration rollback incomplete; preserve state for recovery') from recovery
            raise
        finally:
            _registration.reset(token)


def register_plate_export(sidecar):
    """Register without changing contributing run status; reject incomplete runs."""
    from split_probe_designer.provenance import begin_finalization, finalize_run, atomic_json
    sidecar = Path(sidecar).absolute()
    obj = _payload(sidecar)
    with plate_registration(obj['sources']) as proofs:
        for root in _contributing_roots(obj['sources']):
            verify_run_exports(root)
            path = root / INVENTORY
            value = _object(path) if path.exists() else {'schema': SCHEMA, 'run_id': _object(root / 'run_context.json')['run_id'], 'exports': []}
            entry = {'path': str(sidecar), **_identity(sidecar)}
            previous = next((r for r in value['exports'] if r['path'] == str(sidecar)), None)
            if previous is not None:
                if previous != entry:
                    _fail('CORRUPTED', sidecar, 'registered export identity changed')
                continue  # Direct registration of identical verified bytes is idempotent.
            value['exports'] = sorted([*value['exports'], entry], key=lambda x: x['path'])
            begin_finalization(root)
            atomic_json(path, value)
            finalize_run(root, run_id=value['run_id'], status=proofs[root]['run_status'])
