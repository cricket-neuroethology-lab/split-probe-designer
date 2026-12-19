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
    """Raised when a database cannot be admitted for side-effect-free reading."""


def _observation(path: Path, *, required: bool) -> tuple | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if required:
            raise ReadonlyDatabaseError("READONLY_DATABASE_MISSING")
        return None
    try:
        initial = os.fstat(fd)
        if not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1:
            raise ReadonlyDatabaseError("READONLY_REGULAR_SINGLE_LINK_REQUIRED")
        digest = hashlib.sha256()
        while True:
            data = os.read(fd, 1024 * 1024)
            if not data:
                break
            digest.update(data)
        final = os.fstat(fd)

        def identity(value):
            return (
                value.st_dev,
                value.st_ino,
                value.st_mode,
                value.st_nlink,
                value.st_size,
                value.st_mtime_ns,
                value.st_ctime_ns,
                value.st_uid,
                value.st_gid,
            )

        if identity(initial) != identity(final):
            raise ReadonlyDatabaseError("READONLY_DATABASE_RACED")
        return (*identity(initial), digest.hexdigest())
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


def _admitted_path(db_path: str | Path) -> Path:
    """Reject caller-controlled symlinks while normalizing macOS root aliases."""
    lexical = Path(os.path.abspath(Path(db_path).expanduser()))
    macos_root_aliases = {
        Path("/var"): Path("/private/var"),
        Path("/tmp"): Path("/private/tmp"),
    }
    for part in (lexical, *lexical.parents):
        if not part.is_symlink():
            continue
        expected_target = macos_root_aliases.get(part)
        if expected_target is None or part.resolve() != expected_target:
            raise ReadonlyDatabaseError("READONLY_SYMLINK_REFUSED")
    return lexical.resolve(strict=False)


@contextmanager
def readonly_database(db_path: str | Path):
    """Open an existing standalone SQLite database without write side effects.

    The function does not create parents, migrate schemas, acquire a writable
    fallback, checkpoint sidecars, or recover journals. ``immutable=1`` is used
    only after required WAL or hot-journal state has been rejected. The exact
    database and sidecar observations are repeated after the connection closes.
    """
    path = _admitted_path(db_path)
    before = _state(path)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        yield connection
    finally:
        connection.close()
        if _state(path) != before:
            raise ReadonlyDatabaseError("READONLY_DATABASE_OR_SIDECAR_CHANGED")
