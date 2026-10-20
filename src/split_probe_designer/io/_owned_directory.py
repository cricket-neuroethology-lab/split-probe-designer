"""Private GUI preparation ownership boundary (POSIX, trusted owner-only writers)."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid


def _phase(stage):
    """Fault-test observation point; production has no injected behavior."""


def _identity(st):
    return [st.st_dev, st.st_ino]


def validate_query_id(value):
    """Declared H1/FIX1 query grammar; display names have a separate contract."""
    if (type(value) is not str or not value or value != value.strip()
            or not value.isascii() or '@' in value or '>' in value
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
            or len(value.encode('utf-8')) > 128):
        raise ValueError('Invalid query ID: bounded printable ASCII without whitespace/control/@/>; Unicode display names remain supported')


def _validate_targets(targets):
    ids = set()
    for record in targets:
        value = record.target_id
        # FASTA/SAM query IDs are single non-whitespace tokens. Reserve space
        # for the existing anchor/arm suffix; this is an input identity limit.
        validate_query_id(value)
        if value in ids:
            raise ValueError('Duplicate query ID')
        if type(record.target_name) is not str or any(c in record.target_name for c in '\t\r\n'):
            raise ValueError('Target name cannot contain TSV/FASTA line controls')
        ids.add(value)


def _validate_binding(path, binding):
    path = Path(path)
    if _identity(path.parent.lstat()) != binding['parent'] or path.parent.is_symlink():
        raise RuntimeError('Preparation parent ownership changed')
    if _identity(path.lstat()) != binding['directory'] or path.is_symlink():
        raise RuntimeError('Preparation directory ownership changed')
    cookie = path / '.preparation_owner.json'
    if cookie.is_symlink():
        raise RuntimeError('Preparation owner cookie substituted')
    saved = json.loads(cookie.read_text())
    if saved['token'] != binding['token'] or saved['state'] != 'PREPARED':
        raise RuntimeError('Preparation owner cookie incomplete or differs')


class _RunDirectory:
    def __init__(self, path, run_id, expected_parent=None):
        self.path = Path(path)
        if (type(run_id) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', run_id)
                or self.path.name != run_id or '..' in self.path.parts):
            raise ValueError('Invalid run identity/path')
        self.expected_parent = expected_parent
        self.parent_fd = self.directory_fd = self.lock_fd = None
        self.token = uuid.uuid4().hex
        self.binding = None
        self.prepared = False

    def __enter__(self):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            self.parent_fd = os.open(self.path.parent, flags)
            info = os.fstat(self.parent_fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise RuntimeError('Preparation root must not be writable by other users')
            if self.expected_parent is not None and _identity(info) != list(self.expected_parent):
                raise RuntimeError('Preparation parent substituted before allocation')
            self.parent_identity = _identity(info)
            lock = '.prepare-' + hashlib.sha256(self.path.name.encode()).hexdigest() + '.lock'
            self.lock_fd = self._open_lock(lock)
            try:
                fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise FileExistsError('Concurrent same-ID preparation') from exc
            self._check_parent()
            _phase('before_allocate')
            os.mkdir(self.path.name, 0o700, dir_fd=self.parent_fd)
            self.directory_fd = os.open(self.path.name, flags, dir_fd=self.parent_fd)
            self.binding = dict(parent=self.parent_identity,
                                directory=_identity(os.fstat(self.directory_fd)), token=self.token)
            self._check()
            self._cookie('CREATED')
            _phase('after_allocate')
            self._check()
            return self
        except BaseException:
            self._close()
            raise

    def _open_lock(self, lock):
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        for attempt in range(3):
            try:
                return os.open(lock, flags, 0o600, dir_fd=self.parent_fd)
            except FileNotFoundError as exc:
                self._check_parent()
                if attempt == 2:
                    raise FileExistsError('Concurrent same-ID preparation lock could not be opened') from exc
                time.sleep(0.01)
        raise FileExistsError('Concurrent same-ID preparation lock could not be opened')

    def _check_parent(self):
        if self.path.parent.is_symlink() or _identity(self.path.parent.lstat()) != self.parent_identity:
            raise RuntimeError('Preparation parent ownership changed')

    def _check(self):
        self._check_parent()
        info = os.stat(self.path.name, dir_fd=self.parent_fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or _identity(info) != self.binding['directory']:
            raise RuntimeError('Preparation directory ownership changed')

    def write(self, name, text):
        self._check()
        if name not in ('run_context.json', 'targets.tsv', 'targets.fasta', 'setup_preview.txt'):
            raise ValueError('Unexpected preparation output')
        _phase('before_write:' + name)
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.directory_fd)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(text.encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        self._check()

    def _cookie(self, state):
        temporary = '.owner-' + uuid.uuid4().hex
        payload = dict(self.binding, state=state)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.directory_fd)
        with os.fdopen(fd, 'wb') as stream:
            stream.write((json.dumps(payload, sort_keys=True) + '\n').encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, '.preparation_owner.json',
                   src_dir_fd=self.directory_fd, dst_dir_fd=self.directory_fd)
        os.fsync(self.directory_fd)

    def finish(self):
        self._check()
        self._cookie('PREPARED')
        self.prepared = True
        os.fsync(self.parent_fd)
        return dict(self.binding)

    def _close(self):
        for name in ('directory_fd', 'lock_fd', 'parent_fd'):
            fd = getattr(self, name)
            if fd is not None:
                os.close(fd)
                setattr(self, name, None)

    def __exit__(self, typ, value, tb):
        # Never remove a directory or failed-attempt files. A crash leaves the
        # CREATED cookie and partial evidence; only PREPARED may be launched.
        self._close()
        return False
