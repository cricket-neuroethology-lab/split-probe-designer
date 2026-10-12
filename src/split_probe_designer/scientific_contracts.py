"""New-run input contracts; historical result readers must not enforce these."""
import math

BLAST_FIELDS = ('qseqid', 'sseqid', 'sstart', 'send', 'sstrand', 'length',
                'pident', 'mismatch', 'gapopen', 'qstart', 'qend', 'evalue', 'bitscore')
BLAST_OUTFMT = '6 ' + ' '.join(BLAST_FIELDS)
SCORING_WEIGHTS = ('tm_quality_weight', 'primer3_quality_weight',
                   'repeat_quality_weight', 'structure_quality_weight')
SELECTION_SCORING_WEIGHTS = SCORING_WEIGHTS[:3]
SCORING_WEIGHT_MIN = 0.0
SCORING_WEIGHT_MAX = 100.0
PRIMER3_CHEMISTRY = {
    'salt_monovalent_mM': 50.0,
    'salt_divalent_mM': 1.5,
    'dntp_mM': 0.6,
    'dna_concentration_nM': 50.0,
    'tm_formula': 1,
    'salt_corrections': 1,
}


def validate_blast_outfmt(value: object) -> None:
    if not isinstance(value, str) or value.split() != BLAST_OUTFMT.split():
        raise ValueError(f'Invalid blast_short.outfmt: required field sequence is {BLAST_OUTFMT}')


def validate_scoring_weight(key: str, value: object) -> None:
    # Bounds precede isfinite so arbitrarily large Python integers also fail cleanly.
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not SCORING_WEIGHT_MIN <= value <= SCORING_WEIGHT_MAX
            or not math.isfinite(value)):
        raise ValueError(f'scoring.{key} must be a finite number in '
                         f'[{SCORING_WEIGHT_MIN:g}, {SCORING_WEIGHT_MAX:g}].')


def validate_scoring_weights(scoring: dict) -> None:
    for key in SCORING_WEIGHTS:
        validate_scoring_weight(key, scoring.get(key))
    if not any(scoring[key] > 0 for key in SELECTION_SCORING_WEIGHTS):
        raise ValueError(
            'At least one of the Tm, Primer3, or Repeat scoring weights must be greater '
            'than 0 for a new run; structure-only scoring is not supported.'
        )


def validate_new_run_policy(search: dict, scoring: dict) -> None:
    value = search.get('max_qualifying_loci')
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError('max_qualifying_loci must be an integer >= 1 for a new run.')
    validate_scoring_weights(scoring)
