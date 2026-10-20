"""Test-only F2 oracle for controlled fixtures, NOT a security/authorization API.

SQLite attribution is established by delegated real calls, immutable product bytes,
read-only source parameters, a Python write observer and separate safety checks.
Byte matching alone is deliberately insufficient. Nothing here writes live SHM.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import ctypes
import hashlib
import json
import os
import platform
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from unittest.mock import patch
import _sqlite3
import probe_plate_layout.history as history
from probe_plate_layout.history import HistoryStore
from probe_plate_layout.models import ContractError

PERMITTED = 'PERMITTED_SQLITE_COORDINATION'
NO_CHANGE = 'NO_CHANGE'
NOT_QUALIFIED = 'NOT_QUALIFIED'
SOURCE_ID = '2026-07-24 19:02:57 bf7c7f30031888f4e796e429ab3978879485813aaca6f641c7b33e4e09459bcc'
HISTORY_SHA = '040ebe66129904b1c3bcfc2f994a3bbcf0a721e026e53fdc4f5c7d7cc1e78809'
LAYOUT_REFERENCE = 'SQLite3.53.4/wal.c:0c0467f7c4de773512b3327b0d3973fc31d50cf74603d6aec0e3b3e1c787e217'


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


@dataclass(frozen=True)
class Runtime:
    version: str
    source_id: str
    vfs: str
    system: str
    machine: str
    byteorder: str


QUALIFIED_RUNTIME = Runtime('3.53.4', SOURCE_ID, 'unix', 'Darwin', 'arm64', 'little')


def runtime():
    # Environment characterization only; called before any measured fixture.
    c = sqlite3.connect(':memory:')
    source_id = c.execute('SELECT sqlite_source_id()').fetchone()[0]
    c.close()
    vfs = 'UNAVAILABLE'
    try:
        class Vfs(ctypes.Structure):
            _fields_ = [('version', ctypes.c_int), ('size', ctypes.c_int),
                        ('max_path', ctypes.c_int), ('next', ctypes.c_void_p),
                        ('name', ctypes.c_char_p)]
        lib = ctypes.CDLL(_sqlite3.__file__)
        lib.sqlite3_vfs_find.argtypes = [ctypes.c_char_p]
        lib.sqlite3_vfs_find.restype = ctypes.POINTER(Vfs)
        vfs = lib.sqlite3_vfs_find(None).contents.name.decode()
    except (OSError, AttributeError, ValueError) as exc:
        vfs = 'UNAVAILABLE:' + type(exc).__name__
    return Runtime(sqlite3.sqlite_version, source_id, vfs, platform.system(),
                   platform.machine(), sys.byteorder)


@dataclass(frozen=True)
class Files:
    db: bytes | None
    wal: bytes | None
    shm: bytes | None


def capture(db):
    def read(path):
        return path.read_bytes() if path.exists() else None
    return Files(read(db), read(Path(str(db) + '-wal')), read(Path(str(db) + '-shm')))


def offsets(a, b):
    a, b = a or b'', b or b''
    return [i for i in range(max(len(a), len(b)))
            if i >= len(a) or i >= len(b) or a[i] != b[i]]


# Version-scoped layout, established by the pinned source and native struct check.
# The semantic contract is NOT an offset-104 rule for arbitrary SQLite versions.
@dataclass(frozen=True)
class Layout:
    info_size: int = 48
    checkpoint_prefix_size: int = 4
    mark_width: int = 4
    mark_count: int = 5

    def mark_offset(self, index):
        return self.info_size * 2 + self.checkpoint_prefix_size + index * self.mark_width


LAYOUTS = {QUALIFIED_RUNTIME: Layout()}


@dataclass(frozen=True)
class Proof:
    runtime: Runtime
    origin: str
    history_sha: str
    source_ro: bool
    sql_events: tuple
    python_writes: tuple
    logical_equal: bool
    integrity_ok: bool
    peer_safe: bool = False


@dataclass(frozen=True)
class Decision:
    category: str
    reason: str


def classify(before, after, proof):
    """Classify a controlled observed fixture; never authenticate an untrusted actor."""
    def reject(reason):
        return Decision(NOT_QUALIFIED, reason)
    if before.db != after.db or before.wal != after.wal:
        return reject('PERSISTENT_DB_OR_WAL_CHANGED')
    if proof.python_writes:
        return reject('APPLICATION_LEVEL_DIRECT_WRITE_OBSERVED')
    if not proof.logical_equal or not proof.integrity_ok:
        return reject('PERSISTENT_SAFETY_NOT_ESTABLISHED')
    if before.shm == after.shm:
        return Decision(NO_CHANGE, 'SHM_BYTES_IDENTICAL; attribution/safety remain separate requirements')
    layout = LAYOUTS.get(proof.runtime)
    if layout is None:
        return reject('UNRECOGNIZED_RUNTIME_OR_VFS_LAYOUT')
    if before.shm is None or after.shm is None:
        return reject('SHM_CREATION_OR_REMOVAL_OUTSIDE_NARROW_TRANSITION_TEMPLATES')
    if (proof.origin != 'CONTROLLED_PRODUCT_BACKUP' or proof.history_sha != HISTORY_SHA
            or not proof.source_ro):
        return reject('SQLITE_ATTRIBUTION_NOT_ESTABLISHED')
    matching = [e for e in proof.sql_events
                if e['sql'] == 'PRAGMA quick_check' and e['role'] == 'source'
                and e['before'] == digest(before.shm) and e['after'] == digest(after.shm)
                and e['returned_successfully']]
    if len(matching) != 1:
        return reject('NO_MATCHING_REAL_SQLITE_BOUNDARY_EVIDENCE')
    a, b, wal = before.shm, after.shm, before.wal
    if len(a) != len(b) or len(a) < 136 or wal is None or len(wal) < 32:
        return reject('MALFORMED_OR_INCOMPLETE_WAL_INDEX')
    u32 = lambda data, pos: int.from_bytes(data[pos:pos + 4], proof.runtime.byteorder)
    if a[:48] != a[48:96] or b[:48] != b[48:96] or a[:100] != b[:100]:
        return reject('WAL_INDEX_HEADER_CHANGED_OR_INCONSISTENT')
    if u32(a, 0) != 3007000 or a[12] != 1:
        return reject('UNRECOGNIZED_WAL_INDEX_FORMAT')
    magic, version, page_size = struct.unpack('>III', wal[:12])
    if magic not in (0x377f0682, 0x377f0683) or version != 3007000:
        return reject('UNRECOGNIZED_WAL_FORMAT')
    page_size = 65536 if page_size == 1 else page_size
    mx = u32(a, 16)
    if (page_size < 512 or (len(wal) - 32) % (page_size + 24)
            or (len(wal) - 32) // (page_size + 24) != mx or mx == 0):
        return reject('READER_MARK_INCONSISTENT_WITH_RECORDED_WAL')
    if a[32:40] != wal[16:24] or u32(a, 96) != 0 or u32(a, 128) > mx:
        return reject('WAL_SALT_OR_CHECKPOINT_STATE_INCONSISTENT')
    final_frame = 32 + (mx - 1) * (page_size + 24)
    if int.from_bytes(wal[final_frame + 4:final_frame + 8], 'big') == 0:
        return reject('NO_FINAL_COMMIT_FRAME')
    # Only two already observed, state-dependent templates are qualified here.
    templates = [(1, 0, 2, 2)]
    if proof.peer_safe:
        templates.append((2, 0xffffffff, 4, 4))
    for index, old, new, frame in templates:
        pos = layout.mark_offset(index)
        if (mx == frame and u32(a, pos) == old and u32(b, pos) == new
                and offsets(a, b) and set(offsets(a, b)) <= set(range(pos, pos + 4))):
            if index == 2 and u32(a, layout.mark_offset(1)) != 2:
                continue
            return Decision(PERMITTED, f'QUALIFIED_READER_MARK_{index}_TRANSITION;{LAYOUT_REFERENCE}')
    return reject('UNVERIFIED_READER_TRANSITION_OR_OUTSIDE_VERIFIED_FIELD')


_WATCH = []


def _audit_open(event, args):
    if event != 'open' or not _WATCH or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    path = os.path.abspath(os.fsdecode(args[0]))
    flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
        for watched, events in _WATCH:
            if path == watched:
                events.append({'kind': 'PYTHON_DIRECT_WRITE', 'path': path, 'flags': flags})


sys.addaudithook(_audit_open)


def observe_python_writes(path, action):
    """Used only on a detached negative-test specimen, never live SHM."""
    events = []
    item = (os.path.abspath(path), events)
    _WATCH.append(item)
    try:
        action()
    finally:
        _WATCH.remove(item)
    return tuple(events)


def logical_copy(files, directory):
    """Verify static copies AFTER the window; never prime the measured source."""
    directory.mkdir(parents=True)
    p = directory / 'copy.sqlite3'
    p.write_bytes(files.db)
    if files.wal is not None:
        Path(str(p) + '-wal').write_bytes(files.wal)
    c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        integrity = c.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        dump = '\n'.join(c.iterdump())
        names = [r[0] for r in c.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
        counts = {n: c.execute('SELECT count(*) FROM "' + n.replace('"', '""') + '"').fetchone()[0]
                  for n in names}
        return dump, integrity, counts
    finally:
        c.close()


@dataclass
class Result:
    mode: str
    before: Files
    after: Files
    proof: Proof
    returned: object
    error: object
    destination: Path
    actor_preserved: bool
    stages: tuple
    link_events: tuple
    before_names: tuple
    after_names: tuple
    counts_before: dict
    counts_after: dict
    peer: dict
    window: dict
    teardown: Files

    def summary(self):
        describe = lambda x: {k: {'exists': getattr(x, k) is not None,
                                  'size': len(getattr(x, k)) if getattr(x, k) is not None else None,
                                  'sha256': digest(getattr(x, k))} for k in ('db', 'wal', 'shm')}
        dec = classify(self.before, self.after, self.proof)
        return {'mode': self.mode, 'before': describe(self.before), 'after': describe(self.after),
                'shm_byte_differences': [{'offset': i,
                    'before': f'{self.before.shm[i]:02x}' if self.before.shm is not None and i < len(self.before.shm) else 'MISSING',
                    'after': f'{self.after.shm[i]:02x}' if self.after.shm is not None and i < len(self.after.shm) else 'MISSING'}
                    for i in offsets(self.before.shm, self.after.shm)],
                'runtime': self.proof.runtime.__dict__, 'classification': dec.__dict__,
                'sqlite_events': self.proof.sql_events, 'python_source_shm_writes': self.proof.python_writes,
                'logical_equal': self.proof.logical_equal, 'integrity_ok': self.proof.integrity_ok,
                'returned': str(self.returned) if self.returned is not None else None,
                'error': str(self.error) if self.error else None,
                'destination_exists': self.destination.exists(), 'actor_preserved': self.actor_preserved,
                'owned_stage_residue': [str(p) for p in self.stages], 'link_events': self.link_events,
                'counts_before': self.counts_before, 'counts_after': self.counts_after,
                'before_names': self.before_names, 'after_names': self.after_names,
                'peer': self.peer, 'window': self.window,
                'final_holder_teardown_outside_window': describe(self.teardown)}


def record(name, data):
    root = os.environ.get('PPLD_F2_EVIDENCE_DIR')
    if root:
        p = Path(root); p.mkdir(parents=True, exist_ok=True)
        (p / (name + '_' + uuid.uuid4().hex + '.json')).write_text(json.dumps(data, indent=2))


def run_backup_probe(directory, mode='fail', initialized=False):
    """Actual unmodified HistoryStore.backup with source-only SQL attribution."""
    rt = runtime()  # Before fixture creation/window.
    directory = Path(directory); directory.mkdir()
    db = directory / 'history.sqlite3'; dest = directory / 'backup.sqlite3'
    store = HistoryStore(db)
    original_connect = sqlite3.connect; original_link = os.link
    holder = original_connect(db, timeout=5)
    holder.execute('PRAGMA journal_mode=WAL'); holder.execute('PRAGMA wal_autocheckpoint=0')
    insert = "INSERT INTO history_audit(entity_type,entity_id,action,occurred_at,details_json) VALUES ('DATABASE',?,'COMPACT','now','{}')"
    holder.execute(insert, ('initial',)); holder.commit()
    if initialized:
        holder.execute('SELECT * FROM history_audit').fetchall()  # Explicit setup, not a hidden baseline read.
    peer = None; peer_result = {}; peer_safe = False
    if mode == 'concurrent':
        code = """import sqlite3,sys,json
c=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=5);c.execute('BEGIN')
def rows():return [r[0] for r in c.execute('SELECT entity_id FROM history_audit ORDER BY audit_id')]
print(json.dumps(rows()),flush=True)
sys.stdin.readline();print(json.dumps(rows()),flush=True)
sys.stdin.readline();c.rollback();print(json.dumps(rows()),flush=True);c.close()
"""
        peer = subprocess.Popen([sys.executable, '-B', '-c', code, str(db)], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        ready = json.loads(peer.stdout.readline()); assert ready == ['initial']
        holder.execute(insert, ('second',)); holder.commit()
    actor = b'EXTERNAL ACTOR DESTINATION: PRESERVE EXACTLY'
    if mode == 'existing':
        dest.write_bytes(actor)
    sql_events = []; writes = []; link_events = []; source_ro = []
    shm = Path(str(db) + '-shm')
    def shm_data():
        return shm.read_bytes() if shm.exists() else None
    class Connection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            a = shm_data() if self.role == 'source' else None
            result = super().execute(sql, *args, **kwargs)
            if self.role == 'source':
                b = shm_data()
                if a != b:
                    sql_events.append({'role': self.role, 'sql': sql, 'before': digest(a),
                                       'after': digest(b), 'returned_successfully': True})
            return result
    def connect(*args, **kwargs):
        name = str(args[0])
        if name == ':memory:':
            return original_connect(*args, **kwargs)
        role = 'source' if name.startswith('file:' + str(db) + '?') else 'target'
        if role == 'source':
            source_ro.append(kwargs.get('uri') is True and name.endswith('?mode=ro'))
        c = original_connect(*args, factory=Connection, **kwargs); c.role = role
        return c
    def link(src, dst, **kwargs):
        link_events.append({'stage': str(src), 'destination': str(dst),
                            'destination_local': Path(src).parent == Path(dst).parent,
                            'same_device': Path(src).stat().st_dev == Path(dst).parent.stat().st_dev})
        if mode != 'success' and mode != 'collision':
            raise OSError(18, 'injected EXDEV at publication')
        if mode == 'collision':
            Path(dst).write_bytes(actor)
        return original_link(src, dst, **kwargs)
    before = capture(db); before_names = tuple(sorted(p.name for p in directory.iterdir()))
    begin = time.monotonic_ns(); returned = None; error = None
    watch = (os.path.abspath(shm), writes); _WATCH.append(watch)
    try:
        with patch.object(history.sqlite3, 'connect', side_effect=connect), patch.object(history.os, 'link', side_effect=link):
            try:
                returned = store.backup(dest)
            except ContractError as exc:
                error = exc
    finally:
        _WATCH.remove(watch)
    end = time.monotonic_ns(); after = capture(db)
    after_names = tuple(sorted(p.name for p in directory.iterdir()))
    stages = tuple(directory.glob('.ppld-history-backup-*'))
    # All SQL below is outside the measured window, on captured copies or explicit liveness controls.
    first, ok1, counts1 = logical_copy(before, directory / 'verification_before')
    second, ok2, counts2 = logical_copy(after, directory / 'verification_after')
    if peer:
        peer.stdin.write('held\n'); peer.stdin.flush(); held = json.loads(peer.stdout.readline())
        holder.execute(insert, ('third',)); holder.commit()
        peer.stdin.write('fresh\n'); peer.stdin.flush(); fresh = json.loads(peer.stdout.readline())
        assert peer.wait(timeout=15) == 0
        peer.stdin.close(); peer.stdout.close()
        peer_result = {'held_snapshot_after_failure': held, 'writer_post_window_commit': True,
                       'refreshed_snapshot': fresh}
        peer_safe = held == ['initial'] and fresh == ['initial', 'second', 'third']
    holder.close(); teardown = capture(db)
    proof = Proof(rt, 'CONTROLLED_PRODUCT_BACKUP', digest(Path(history.__file__).read_bytes()),
                  bool(source_ro) and all(source_ro), tuple(sql_events), tuple(writes),
                  first == second, ok1 and ok2, peer_safe)
    result = Result(mode, before, after, proof, returned, error, dest,
                    dest.exists() and dest.read_bytes() == actor if mode in ('collision', 'existing') else False,
                    stages, tuple(link_events), before_names, after_names, counts1, counts2,
                    peer_result, {'start_ns': begin, 'end_ns': end,
                        'definition': 'before backup call through return/raise including internal closure/publication/cleanup',
                        'holder_kept_open': True, 'setup_mark_initialized': initialized,
                        'post_window_verification_and_holder_teardown_excluded': True}, teardown)
    record('product_' + mode, result.summary())
    return result


def assert_product_contract(test, result, category):
    test.assertEqual(result.before.db, result.after.db, 'DB byte invariance')
    test.assertEqual(result.before.wal, result.after.wal, 'WAL byte invariance')
    test.assertTrue(result.proof.logical_equal)
    test.assertTrue(result.proof.integrity_ok)
    test.assertEqual(result.counts_before, result.counts_after, 'no false history event')
    test.assertFalse(result.proof.python_writes)
    test.assertFalse(result.stages)
    test.assertEqual(classify(result.before, result.after, result.proof).category, category)
    if result.mode == 'success':
        test.assertIsNone(result.error); test.assertEqual(result.returned, result.destination)
        c = sqlite3.connect(result.destination)
        try:
            test.assertEqual(c.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            test.assertEqual(c.execute('SELECT entity_id FROM history_audit').fetchall(), [('initial',)])
        finally:
            c.close()
        test.assertEqual(set(result.after_names) - set(result.before_names), {result.destination.name})
    else:
        test.assertIsInstance(result.error, ContractError)
        test.assertIsNone(result.returned, 'no false success receipt')
        if result.mode in ('collision', 'existing'):
            test.assertTrue(result.actor_preserved)
        else:
            test.assertFalse(result.destination.exists(), 'no incomplete destination')
            test.assertEqual(result.before_names, result.after_names, 'no success/receipt artifact')
    for event in result.link_events:
        test.assertTrue(event['destination_local']); test.assertTrue(event['same_device'])
    if result.mode == 'concurrent':
        test.assertTrue(result.proof.peer_safe)
