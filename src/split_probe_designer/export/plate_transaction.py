"""Collision-safe plate publication; never replace a successful destination.

Caught failures remove only files created by this attempt. A process crash may
leave an incomplete new set, which is not success and blocks a same-name retry.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import tempfile
from pathlib import Path

from split_probe_designer.provenance import ProvenanceError


def pending_for(sidecar):
    sidecar = Path(sidecar)
    return sidecar.parent / '.plate-export-transactions' / (hashlib.sha256(sidecar.name.encode()).hexdigest() + '.json')


def publish_bytes(contents):
    """Exclusive-create a pre-rendered file set; roll back owned partial files."""
    paths = [Path(p) for p in contents]
    if any(os.path.lexists(p) for p in paths):
        raise FileExistsError('Plate Export destination exists; choose a new output stem')
    created = []
    try:
        for path, data in contents.items():
            path = Path(path)
            with path.open('xb') as stream:
                info = os.fstat(stream.fileno())
                created.append((path, info.st_dev, info.st_ino))
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
    except BaseException:
        _remove_created(created)
        raise


def _remove_created(created):
    for path, dev, ino in reversed(created):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (info.st_dev, info.st_ino) != (dev, ino):
            raise ProvenanceError('Plate Export rollback found a replaced file; preserve for recovery')
        path.unlink()


def publish_plate(assignments, output_stem, fmt, sources):
    from split_probe_designer.export.idt_plate.idt_delimited import write_idt_delimited
    from split_probe_designer.export.idt_plate.plate_serialization import write_manifest_csv
    from split_probe_designer.export.plate_order_integrity import plate_registration, register_plate_export
    from split_probe_designer.provenance import export_source_identity, file_identity, record_export

    stem = Path(output_stem)
    parent = stem.parent.resolve(strict=True)
    if not stem.name or stem.name in ('.', '..'):
        raise ProvenanceError('Invalid Plate Export output stem')
    lock = parent / ('.plate-export-' + hashlib.sha256(stem.name.encode()).hexdigest() + '.lock')
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    created = []
    try:
        if os.fstat(fd).st_nlink != 1:
            raise ProvenanceError('Ambiguous Plate Export lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ProvenanceError('Another Plate Export owns this output stem') from exc
        # Run/status checks and all contributing-root locks precede output writes.
        with plate_registration(sources):
            with tempfile.TemporaryDirectory(prefix='.plate-export-stage-', dir=parent) as temporary:
                stage = Path(temporary)
                staged_stem = stage / stem.name
                if fmt == 'xlsx':
                    from split_probe_designer.export.idt_plate.idt_workbook import write_idt_workbook
                    written = [staged_stem.with_name(stem.name + '.xlsx')]
                    write_idt_workbook(assignments, written[0])
                else:
                    written = write_idt_delimited(assignments, staged_stem, fmt=fmt)
                manifest = stage / (stem.name + '_manifest.csv')
                write_manifest_csv(assignments, manifest)
                if [export_source_identity(Path(s['path'])) for s in sources] != sources:
                    raise ProvenanceError('Source FASTA/provenance changed during Plate Export')
                sidecar = stage / (stem.name + '.provenance.json')
                record_export(sidecar, dict(schema='F6_IDT_EXPORT_V1', format=fmt, sources=sources,
                    artifacts=[{'path': p.name, **file_identity(p)} for p in [*written, manifest]],
                    transform_contract='existing_idt_plate_assignment_unchanged'))
                # Publish sidecar last. No existing payload, manifest or sidecar is replaced.
                files = [*written, manifest, *sorted((stage / '.provenance-exports').glob('*.json')), sidecar]
                targets = [(p, parent / p.relative_to(stage)) for p in files]
                pending = pending_for(parent / sidecar.name)
                if os.path.lexists(pending):
                    raise ProvenanceError('Interrupted Plate Export requires explicit recovery/new output stem')
                for source, dest in targets:
                    if os.path.lexists(dest):
                        # Immutable identical revisions may be shared; visible outputs may not.
                        if dest.parent.name != '.provenance-exports' or dest.is_symlink() or dest.read_bytes() != source.read_bytes():
                            raise FileExistsError(f'Plate Export destination exists: {dest}; choose a new output stem')
                revision_dir = parent / '.provenance-exports'
                if revision_dir.is_symlink():
                    raise ProvenanceError('Plate Export revision directory is a symbolic link')
                revision_dir.mkdir(exist_ok=True)
                try:
                    if pending.parent.is_symlink():
                        raise ProvenanceError('Plate Export transaction directory is a symbolic link')
                    pending.parent.mkdir(exist_ok=True)
                    with pending.open('xb') as stream:
                        info = os.fstat(stream.fileno())
                        created.append((pending, info.st_dev, info.st_ino))
                        stream.write(b'{"schema":"SPD_PLATE_EXPORT_PENDING_V1","status":"INCOMPLETE"}\n')
                        stream.flush(); os.fsync(stream.fileno())
                    for source, dest in targets:
                        if dest.parent == revision_dir and dest.exists():
                            continue
                        os.link(source, dest, follow_symlinks=False)
                        info = dest.lstat()
                        created.append((dest, info.st_dev, info.st_ino))
                    register_plate_export(parent / sidecar.name)
                    pending.unlink()
                    # Flush published names before reporting success; no Wrote message earlier.
                    for folder in (parent, revision_dir, pending.parent):
                        directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(directory)
                        finally:
                            os.close(directory)
                except BaseException:
                    _remove_created(created)
                    raise
                return [parent / p.name for p in [*written, manifest]]
    finally:
        os.close(fd)
