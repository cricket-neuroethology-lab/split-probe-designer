"""Exclusive-create helper reused by saved-result visual exports.

This IU-04 subset does not implement plate export; it only publishes a
pre-rendered file set without replacing a successful destination.
"""

from __future__ import annotations

import os
from pathlib import Path

from split_probe_designer.provenance import ProvenanceError


def publish_bytes(contents):
    """Exclusive-create a pre-rendered file set; roll back owned partial files."""
    paths = [Path(path) for path in contents]
    if any(os.path.lexists(path) for path in paths):
        raise FileExistsError("Export destination exists; choose a new filename")
    created = []
    try:
        for path, data in contents.items():
            path = Path(path)
            with path.open("xb") as stream:
                info = os.fstat(stream.fileno())
                created.append((path, info.st_dev, info.st_ino))
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
    except BaseException:
        _remove_created(created)
        raise


def _remove_created(created):
    for path, device, inode in reversed(created):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (info.st_dev, info.st_ino) != (device, inode):
            raise ProvenanceError(
                "Export rollback found a replaced file; preserve for recovery"
            )
        path.unlink()
