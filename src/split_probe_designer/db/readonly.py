"""Verification-only standalone SQLite reads without schema or SHM writes.

Nonempty WAL or rollback journal is a refusal, never omitted logical data.
This is a bounded read-side-effect guard, not proof of application quiescence.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import sqlite3
import stat


class ReadonlyDatabaseError(ValueError):
    pass


def _observation(path: Path, *, required: bool) -> tuple | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if required:
            raise ReadonlyDatabaseError("READONLY_DATABASE_MISSING")
        return None
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
            raise ReadonlyDatabaseError("READONLY_REGULAR_SINGLE_LINK_REQUIRED")
        digest = hashlib.sha256()
        while True:
            data = os.read(fd, 1024 * 1024)
            if not data:
                break
            digest.update(data)
        end = os.fstat(fd)
        identity = lambda x: (x.st_dev, x.st_ino, x.st_mode, x.st_nlink, x.st_size,
                              x.st_mtime_ns, x.st_ctime_ns, x.st_uid, x.st_gid)
        if identity(s) != identity(end):
            raise ReadonlyDatabaseError("READONLY_DATABASE_RACED")
        return (*identity(s), digest.hexdigest())
    finally:
        os.close(fd)


def _state(path: Path) -> tuple:
    main = _observation(path, required=True)
    sides = []
    for suffix in ("-wal", "-shm", "-journal"):
        side = _observation(Path(str(path) + suffix), required=False)
        if suffix != "-shm" and side is not None and side[4] != 0:
            raise ReadonlyDatabaseError("READONLY_UNCHECKPOINTED_WAL_OR_JOURNAL")
        sides.append(side)
    return main, *sides


@contextmanager
def readonly_database(db_path: str | Path):
    """No create/mkdir/migration/lock/checkpoint; repeat exact observations.

    immutable=1 is used only after rejecting required WAL/hot journal, with
    hash+metadata checks before and after. It is not a live-WAL reader or a
    production freeze adapter. Symbolic path ancestors are refused.
    """
    path = Path(os.path.abspath(Path(db_path).expanduser()))
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ReadonlyDatabaseError("READONLY_SYMLINK_REFUSED")
    before = _state(path)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        yield conn
    finally:
        conn.close()
        if _state(path) != before:
            raise ReadonlyDatabaseError("READONLY_DATABASE_OR_SIDECAR_CHANGED")
