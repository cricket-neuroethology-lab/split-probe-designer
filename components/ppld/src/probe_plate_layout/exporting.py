"""Vendor-neutral serialization with trusted-plan semantic readback.

A manifest/hash is evidence integrity, not cryptographic authenticity. Verification
requires the current trusted in-memory ExportPlan and fresh source snapshots.
"""
from dataclasses import asdict
from pathlib import Path
import csv
import ctypes
import errno
import json
import os
import sys
import tempfile
import zipfile
from xml.etree import ElementTree
from .snapshot_validation import validate_snapshot
from .models import (ContractError, ExportPlan, LEGACY_PLACEMENT_ALGORITHM,
                     INPUT_ORDER_PLACEMENT_ALGORITHM)
from .fasta import assert_fresh, sha256, load_source
from .placement import build_plan

COLUMNS = ['Plate', 'Well', 'Name', 'Sequence']
MAPPING_COLUMNS = ['Source ID', 'Ordinal', 'Target', 'Candidate', 'Side', 'Original Name', 'Output Name', 'Plate', 'Well', 'Sequence SHA256']
OWNERSHIP_FILE = '.ppld-export-owner.json'
OWNERSHIP_SCHEMA = 'PPLD_EXPORT_EVENT_OWNERSHIP_V1'


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def plan_payload(plan):
    payload = {'schema': 'PPLD_EXPORT_V1', 'naming_contract': 'SPD_HEADER_V1',
            'placement': asdict(plan.layout.policy), 'naming': asdict(plan.layout.naming),
            'overrides': [asdict(o) for o in plan.layout.overrides], 'formats': list(plan.formats),
            'sources': [{'id': s.instance_id, 'path': s.path, 'sha256': s.sha256,
                         'sidecar_sha256': sha256(s.sidecar_bytes) if s.sidecar_bytes is not None else None,
                         'header_contract': s.header_contract} for s in plan.layout.sources],
            'mapping': [asdict(a) for a in plan.layout.assignments]}
    if plan.layout.algorithm_version != LEGACY_PLACEMENT_ALGORITHM:
        payload['algorithm_version'] = plan.layout.algorithm_version
    return payload


def validate_export_plan(plan):
    if not plan.formats or len(set(plan.formats)) != len(plan.formats) or not set(plan.formats) <= {'csv', 'tsv', 'xlsx'}:
        raise ContractError('Choose distinct CSV/TSV/XLSX formats')
    if not plan.layout.assignments:
        raise ContractError('No assigned probes to export')
    for source in plan.layout.sources:
        assert_fresh(source)
    reparsed = tuple(load_source(s.path, s.instance_id) for s in plan.layout.sources)
    expected = build_plan(reparsed, plan.layout.policy, plan.layout.naming, plan.layout.overrides)
    if expected != plan.layout:
        raise ContractError('Layout differs from fresh source/naming/placement authority')


def plate_rows(plan):
    result = {}
    for a in plan.layout.assignments:
        result.setdefault(a.plate, []).append([a.plate, a.well, a.output_name, a.sequence])
    if plan.layout.algorithm_version == LEGACY_PLACEMENT_ALGORITHM:
        # Preserve old receipt semantics; current exports retain assignment order.
        for rows in result.values():
            rows.sort(key=lambda r: ('ABCDEFGH'.index(r[1][0]), int(r[1][1:])))
    return result


def mapping_rows(plan):
    return [[a.source_id, a.record_ordinal, a.target, a.candidate, a.side, a.original_name,
             a.output_name, a.plate, a.well, sha256(a.sequence.encode())] for a in plan.layout.assignments]


def _canonical_xlsx(workbook, path):
    """Adapted SPD deterministic ZIP/core timestamp mechanism; no SPD imports."""
    raw = path.with_suffix('.raw')
    try:
        workbook.save(raw)
        with zipfile.ZipFile(raw) as source, zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as dest:
            for name in sorted(source.namelist()):
                data = source.read(name)
                if name == 'docProps/core.xml':
                    root = ElementTree.fromstring(data)
                    for node in root.iter():
                        if node.tag in {'{http://purl.org/dc/terms/}created', '{http://purl.org/dc/terms/}modified'}:
                            node.text = '1980-01-01T00:00:00Z'
                    data = ElementTree.tostring(root, encoding='utf-8')
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                dest.writestr(info, data)
    finally:
        raw.unlink(missing_ok=True)


def _text_row(sheet, values):
    if any(isinstance(v, str) and len(v) > 32767 for v in values):
        raise ContractError('XLSX cell exceeds 32767 characters; choose CSV/TSV')
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = 's'


def _write_workbook(plan, path):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for plate, rows in plate_rows(plan).items():
        sheet = wb.create_sheet(plate)
        _text_row(sheet, COLUMNS)
        for row in rows:
            _text_row(sheet, row)
        sheet.freeze_panes = 'A2'
        sheet.column_dimensions['C'].width = 55
        sheet.column_dimensions['D'].width = 65
        view = wb.create_sheet(plate + '_Layout')
        _text_row(view, [''] + list(range(1, 13)))
        lookup = {row[1]: row[2] for row in rows}
        for letter in 'ABCDEFGH':
            _text_row(view, [letter] + [lookup.get(f'{letter}{col}', '') for col in range(1, 13)])
    mapping = wb.create_sheet('Name Mapping')
    _text_row(mapping, MAPPING_COLUMNS)
    for row in mapping_rows(plan):
        _text_row(mapping, row)
    metadata = wb.create_sheet('Metadata')
    payload = plan_payload(plan)
    _text_row(metadata, ['Key', 'Value'])
    for key, value in payload.items():
        # Do not put arbitrarily large JSON into a single Excel cell. Full
        # source/mapping authority is in the adjacent JSON manifest.
        if key not in {'mapping', 'sources'}:
            _text_row(metadata, [key, canonical_json(value)])
    _text_row(metadata, ['plan_sha256', sha256(canonical_json(payload).encode())])
    for sheet in wb:
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str) and len(cell.value) > 32767:
                    raise ContractError('XLSX cell exceeds 32767 characters; choose CSV/TSV to preserve the complete value')
    _canonical_xlsx(wb, path)


def _artifact_names(plan):
    names = []
    for fmt in plan.formats:
        names.extend(['probe_plates.xlsx'] if fmt == 'xlsx' else [f'{p}.{fmt}' for p in plate_rows(plan)])
    return names


def _verify_bundle(directory, plan, *, require_fresh):
    directory = Path(directory)
    if require_fresh:
        validate_export_plan(plan)
    else:
        validate_snapshot(plan.layout)
        if not plan.formats or len(set(plan.formats)) != len(plan.formats) or not set(plan.formats) <= {'csv', 'tsv', 'xlsx'}:
            raise ContractError('Choose distinct CSV/TSV/XLSX formats')
    try:
        if (directory / 'manifest.json').is_symlink():
            raise ContractError('Manifest must be a plain file')
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        payload = plan_payload(plan)
        if manifest.get('plan') != payload or manifest.get('plan_sha256') != sha256(canonical_json(payload).encode()):
            raise ContractError('Manifest differs from trusted current source/settings/mapping')
        names = _artifact_names(plan)
        present = set(p.name for p in directory.iterdir())
        allowed = set(names + ['manifest.json'])
        if OWNERSHIP_FILE in present:
            marker = directory / OWNERSHIP_FILE
            if marker.is_symlink() or not marker.is_file():
                raise ContractError('Export ownership marker must be a plain file')
            allowed.add(OWNERSHIP_FILE)
        if present != allowed:
            raise ContractError('Missing/added export artifact')
        if set(manifest.get('artifacts', {})) != set(names):
            raise ContractError('Manifest artifact population mismatch')
        expected = plate_rows(plan)
        for name in names:
            path = directory / name
            if path.is_symlink() or not path.is_file():
                raise ContractError('Export artifact must be a plain file')
            if sha256(path.read_bytes()) != manifest['artifacts'][name]:
                raise ContractError('Artifact checksum differs: ' + name)
            if path.suffix in {'.csv', '.tsv'}:
                with path.open(encoding='utf-8', newline='') as handle:
                    rows = list(csv.reader(handle, delimiter=',' if path.suffix == '.csv' else '\t'))
                if rows != [COLUMNS] + expected[path.stem]:
                    raise ContractError('Delimited semantic readback mismatch: ' + name)
            else:
                _verify_workbook(path, plan, expected)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise ContractError('Export verification failed: ' + str(exc)) from exc
    if require_fresh:
        for source in plan.layout.sources:
            assert_fresh(source)
    return True


def verify_bundle(directory, plan):
    """Verify a current export against fresh source files and recomputation."""
    return _verify_bundle(directory, plan, require_fresh=True)


def verify_snapshot_bundle(directory, plan):
    """Verify an immutable history export without consulting original paths."""
    return _verify_bundle(directory, plan, require_fresh=False)


def _verify_workbook(path, plan, expected):
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=False, read_only=True)
    try:
        required = [n for p in expected for n in (p, p + '_Layout')] + ['Name Mapping', 'Metadata']
        if wb.sheetnames != required:
            raise ContractError('Workbook sheet population/order mismatch')
        for sheet in wb:
            for row in sheet:
                if any(cell.data_type == 'f' for cell in row):
                    raise ContractError('Unexpected formula in text export')
        for plate, rows in expected.items():
            actual = [list(row) for row in wb[plate].iter_rows(values_only=True)]
            if actual != [COLUMNS] + rows:
                raise ContractError('Workbook semantic readback mismatch: ' + plate)
            view = [list(row) for row in wb[plate + '_Layout'].iter_rows(values_only=True)]
            lookup = {row[1]: row[2] for row in rows}
            wanted = [[None] + list(range(1, 13))] + [[letter] + [lookup.get(f'{letter}{col}') for col in range(1, 13)] for letter in 'ABCDEFGH']
            if view != wanted:
                raise ContractError('Workbook plate-view mismatch')
        mapping = [list(row) for row in wb['Name Mapping'].iter_rows(values_only=True)]
        if mapping != [MAPPING_COLUMNS] + mapping_rows(plan):
            raise ContractError('Workbook name mapping mismatch')
        metadata = dict(list(wb['Metadata'].iter_rows(values_only=True))[1:])
        payload = plan_payload(plan)
        wanted = {k: canonical_json(v) for k, v in payload.items() if k not in {'mapping', 'sources'}}
        wanted['plan_sha256'] = sha256(canonical_json(payload).encode())
        if metadata != wanted:
            raise ContractError('Workbook metadata mismatch')
    finally:
        wb.close()


def _fsync_file(path):
    with Path(path).open('rb') as handle:
        os.fsync(handle.fileno())


def _fsync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _rename_exclusive(source, destination):
    """Publish a directory without replacing a non-cooperating creator."""
    source_bytes = os.fsencode(source)
    destination_bytes = os.fsencode(destination)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        function = libc.renamex_np
        function.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        result = function(source_bytes, destination_bytes, 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        function = libc.renameat2
        function.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        result = function(-100, source_bytes, -100, destination_bytes, 0x00000001)  # RENAME_NOREPLACE
    else:
        # Unsupported platforms must not claim protection against the final
        # existence-check/rename race.
        raise ContractError('Exclusive directory publication is unavailable on this platform')
    if result != 0:
        error = ctypes.get_errno()
        if error in {errno.EEXIST, errno.ENOTEMPTY}:
            raise ContractError('Output appeared during publication; export was not published')
        raise OSError(error, os.strerror(error), str(destination))


def _export_bundle(directory, plan: ExportPlan, *, require_fresh, ownership=None,
                   publication_ready=None, reserved_lock=None):
    if require_fresh:
        validate_export_plan(plan)
    else:
        validate_snapshot(plan.layout)
        if not plan.formats or len(set(plan.formats)) != len(plan.formats) or not set(plan.formats) <= {'csv', 'tsv', 'xlsx'}:
            raise ContractError('Choose distinct CSV/TSV/XLSX formats')
    directory = Path(directory).absolute()
    if directory.exists() or directory.is_symlink():
        raise ContractError('Output already exists; choose a new export directory')
    if not directory.parent.is_dir():
        raise ContractError('Output parent directory does not exist')
    lock = directory.parent / ('.' + directory.name + '.ppld-lock')
    owns_lock = reserved_lock is None
    if owns_lock:
        try:
            lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise ContractError('Another export is already preparing this destination') from exc
    elif Path(reserved_lock) != lock:
        raise ContractError('Export reservation does not match destination')
    try:
        with tempfile.TemporaryDirectory(prefix='.ppld-export-', dir=directory.parent) as temp:
            staging = Path(temp)
            for fmt in plan.formats:
                if fmt == 'xlsx':
                    _write_workbook(plan, staging / 'probe_plates.xlsx')
                else:
                    for plate, rows in plate_rows(plan).items():
                        with (staging / f'{plate}.{fmt}').open('w', encoding='utf-8', newline='') as handle:
                            writer = csv.writer(handle, delimiter=',' if fmt == 'csv' else '\t')
                            writer.writerows([COLUMNS] + rows)
            payload = plan_payload(plan)
            manifest = {'plan': payload, 'plan_sha256': sha256(canonical_json(payload).encode()),
                        'artifacts': {n: sha256((staging / n).read_bytes()) for n in _artifact_names(plan)}}
            (staging / 'manifest.json').write_text(canonical_json(manifest) + '\n', encoding='utf-8')
            verifier = verify_bundle if require_fresh else verify_snapshot_bundle
            verifier(staging, plan)
            ownership_record = None
            if ownership is not None:
                stat = staging.stat()
                ownership_record = {
                    'schema': OWNERSHIP_SCHEMA,
                    'event_id': ownership['event_id'],
                    'layout_sha256': ownership['layout_sha256'],
                    'destination': ownership['destination'],
                    'reservation_nonce': ownership['reservation_nonce'],
                    'destination_identity': {'device': stat.st_dev, 'inode': stat.st_ino},
                    'artifacts': {**manifest['artifacts'],
                                  'manifest.json': sha256((staging / 'manifest.json').read_bytes())},
                    'manifest_sha256': sha256((staging / 'manifest.json').read_bytes()),
                }
                marker = staging / OWNERSHIP_FILE
                marker.write_text(canonical_json(ownership_record) + '\n', encoding='utf-8')
                verifier(staging, plan)
            for path in staging.iterdir():
                _fsync_file(path)
            _fsync_directory(staging)
            if publication_ready is not None:
                if ownership_record is None:
                    raise ContractError('Publication callback requires export ownership')
                publication_ready(ownership_record, sha256((staging / OWNERSHIP_FILE).read_bytes()))
            # The lock serializes cooperating exporters. On a same-filesystem
            # parent, directory rename publishes the fully verified bundle at once.
            if directory.exists() or directory.is_symlink():
                raise ContractError('Output already exists; choose a new export directory')
            _rename_exclusive(staging, directory)
            _fsync_directory(directory.parent)
            verifier(directory, plan)
        return directory
    finally:
        if owns_lock:
            os.close(lock_fd)
            lock.unlink(missing_ok=True)


def export_bundle(directory, plan: ExportPlan, *, ownership=None, publication_ready=None,
                  reserved_lock=None):
    return _export_bundle(directory, plan, require_fresh=True, ownership=ownership,
                          publication_ready=publication_ready, reserved_lock=reserved_lock)


def export_snapshot_bundle(directory, plan: ExportPlan, *, ownership=None, publication_ready=None,
                           reserved_lock=None):
    return _export_bundle(directory, plan, require_fresh=False, ownership=ownership,
                          publication_ready=publication_ready, reserved_lock=reserved_lock)
