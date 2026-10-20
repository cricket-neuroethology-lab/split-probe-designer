from pathlib import Path
from probe_plate_layout.fasta import load_source


def record(target, candidate, side, sequence=None, extra=''):
    return f'>{target}|rank=1|candidate={candidate}{extra}|{side}\n{sequence or ("aaCG" if side == "P1" else "TTgg")}\n'


def fasta(targets, prefix='C', reverse=False):
    result = ''
    for i, target in enumerate(targets):
        for side in (('P2', 'P1') if reverse else ('P1', 'P2')):
            result += record(target, f'{prefix}{i}', side)
    return result


def source(directory, targets, name='input.fa', prefix=None, reverse=False):
    path = Path(directory) / name
    path.write_text(fasta(targets, prefix or name, reverse), encoding='utf-8')
    return load_source(path, name)
