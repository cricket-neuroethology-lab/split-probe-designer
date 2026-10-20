"""Validation of resolved NEW-RUN settings, never a historical reader/migration."""
from __future__ import annotations

import math
from split_probe_designer.scientific_contracts import (
    PRIMER3_CHEMISTRY,
    validate_blast_outfmt,
    validate_new_run_policy,
)
from split_probe_designer.application.structure_qc_contract import effective_r5_structure_qc_settings


def validate_snapshot(
    context: dict,
    *,
    max_arm_length: int,
    target_lengths: dict[str, int] | None = None,
) -> None:
    def section(parent, key, prefix):
        value = parent.get(key)
        if not isinstance(value, dict) or not value:
            raise ValueError(f"Incomplete run snapshot: {prefix}{key} must be a nonempty object.")
        return value

    def number(values, key, prefix, low, high=None, *, integer=False):
        value = values.get(key)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < low
                or (high is not None and value > high)
                or (integer and not isinstance(value, int))):
            raise ValueError(f"Invalid or missing run snapshot {prefix}.{key}: {value!r}")
        return value

    def choice(values, key, prefix, allowed):
        value = values.get(key)
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"Invalid or missing run snapshot {prefix}.{key}: {value!r}")

    snapshot = section(context, 'design_defaults_snapshot', '')
    candidate = section(snapshot, 'candidate_generation', '')
    search = section(snapshot, 'search_defaults', '')
    bt = section(search, 'bowtie2', 'search_defaults.')
    blast = section(search, 'blast_short', 'search_defaults.')
    primer = section(snapshot, 'primer3', '')
    score = section(snapshot, 'scoring', '')
    validate_blast_outfmt(blast.get('outfmt'))
    validate_new_run_policy(blast, score)
    engine = context.get('full_probe_qc_engine', snapshot.get('full_probe_qc_engine', 'none'))
    if not isinstance(engine, str) or engine.strip().lower() not in {'none', 'viennarna', 'rnastructure'}:
        raise ValueError(f'Unsupported full_probe_qc_engine for a new run: {engine!r}')
    if snapshot.get('scientific_selection_mode') == 'structure_aware_uncapped_v1':
        effective_r5_structure_qc_settings(context)
    for key in ('gap_nt', 'anchor_step_nt', 'half_len_min_nt', 'half_len_max_nt',
                'max_homopolymer_nt', 'repeat_motif_min_repeats_2mer',
                'repeat_motif_min_repeats_3mer', 'repeat_motif_min_repeats_4mer'):
        number(candidate, key, 'candidate_generation', 1, integer=True)
    if candidate['half_len_min_nt'] > candidate['half_len_max_nt']:
        raise ValueError('half_len_min_nt must be <= half_len_max_nt')
    if candidate['half_len_max_nt'] > max_arm_length:
        raise ValueError(f"Primer3 supports target-complementary arm lengths up to {max_arm_length} nt")
    for key in ('gc_min_fraction', 'gc_max_fraction'):
        number(candidate, key, 'candidate_generation', 0, 1)
    number(candidate, 'low_complexity_entropy_min', 'candidate_generation', 0, 4)
    if candidate['gc_min_fraction'] > candidate['gc_max_fraction']:
        raise ValueError('candidate_generation GC minimum exceeds maximum')
    choice(bt, 'alignment_mode', 'bowtie2', ('end-to-end', 'local'))
    choice(bt, 'sensitivity_preset', 'bowtie2', ('very-fast', 'fast', 'sensitive', 'very-sensitive'))
    if not isinstance(bt.get('no_unaligned'), bool):
        raise ValueError('Invalid or missing run snapshot bowtie2.no_unaligned')
    choice(blast, 'task', 'blast_short', ('blastn-short', 'blastn', 'megablast', 'dc-megablast'))
    choice(blast, 'dust', 'blast_short', ('yes', 'no'))
    choice(blast, 'soft_masking', 'blast_short', ('true', 'false'))
    for key in ('perc_identity', 'qcov_hsp_perc'):
        number(blast, key, 'blast_short', 0, 100)
    number(blast, 'max_qualifying_loci', 'blast_short', 1, integer=True)
    for values, name in ((blast, 'blast_short'), (bt, 'bowtie2')):
        if 'threads' in values:
            number(values, 'threads', name, 1, integer=True)
    for key in ('tm_min', 'tm_pref', 'tm_max'):
        number(primer, key, 'primer3', -273.15)
    if not primer['tm_min'] <= primer['tm_pref'] <= primer['tm_max']:
        raise ValueError('primer3 requires tm_min <= tm_pref <= tm_max')
    for key in ('gc_min', 'gc_max'):
        number(primer, key, 'primer3', 0, 100)
    if primer['gc_min'] > primer['gc_max']:
        raise ValueError('primer3 GC minimum exceeds maximum')
    for key, expected in PRIMER3_CHEMISTRY.items():
        value = primer.get(key, expected)
        if isinstance(expected, int):
            valid = type(value) is int and value == expected
        else:
            valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value) and float(value) == expected)
        if not valid:
            raise ValueError(
                f'primer3.{key} must equal the owner-approved fixed value {expected!r}; got {value!r}'
            )
    for key in ('tm_quality_weight', 'primer3_quality_weight', 'repeat_quality_weight', 'structure_quality_weight'):
        number(score, key, 'scoring', 0)
    number(score, 'primer3_penalty_reference_max', 'scoring', 0)
    if score['primer3_penalty_reference_max'] <= 0:
        raise ValueError('scoring.primer3_penalty_reference_max must be positive')
    # Optional structure-only controls are needed only when that engine is selected.
    if context.get('full_probe_qc_engine', snapshot.get('full_probe_qc_engine', 'none')) != 'none':
        number(score, 'structure_alert_threshold', 'scoring', 0)
        number(score, 'structure_score_reference', 'scoring', 0)
        if score['structure_score_reference'] <= 0:
            raise ValueError('scoring.structure_score_reference must be positive')
        if score['structure_alert_threshold'] > score['structure_score_reference']:
            raise ValueError('scoring.structure_alert_threshold must be <= structure_score_reference')
    if 'score_contract_version' in score and score['score_contract_version'] != 'weighted_score_v1':
        raise ValueError('Unsupported scoring contract')

    annotations = context.get('target_annotations', [])
    if not isinstance(annotations, list):
        raise ValueError('target_annotations must be a list for a new run')
    for index, row in enumerate(annotations):
        if not isinstance(row, dict):
            raise ValueError(f'target_annotations[{index}] must be an object')
        target_id = row.get('target_id')
        if not isinstance(target_id, str) or not target_id.strip():
            raise ValueError(f'target_annotations[{index}].target_id must be a nonempty string')
        if type(row.get('exclude_design')) is not bool:
            raise ValueError(f'target_annotations[{index}].exclude_design must be a boolean')
        start = row.get('start_1based')
        end = row.get('end_1based')
        if type(start) is not int or type(end) is not int or start < 1 or end < start:
            raise ValueError(f'target_annotations[{index}] has invalid closed coordinates')
        if target_lengths is not None:
            target_length = target_lengths.get(target_id.strip())
            if target_length is None:
                raise ValueError(f'target_annotations[{index}] references unknown target_id {target_id!r}')
            if end > target_length:
                raise ValueError(
                    f'target_annotations[{index}] ends beyond target {target_id!r} length {target_length}'
                )

    def same(recorded, key, effective, effective_key, label, scale=1):
        if key not in recorded:
            return
        value = recorded[key]
        expected = effective[effective_key]
        if isinstance(expected, bool):
            equal = isinstance(value, bool) and value == expected
        elif isinstance(expected, (int, float)):
            equal = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value) and math.isclose(value * scale, expected, rel_tol=0, abs_tol=1e-10))
        else:
            equal = value == expected
        if not equal:
            raise ValueError(f"Conflicting recorded/effective run snapshot: {label}.{key}")

    for name in ('sweep', 'search'):
        if name in snapshot and not isinstance(snapshot[name], dict):
            raise ValueError(f'Invalid recorded snapshot section: {name}')
    sweep = snapshot.get('sweep', {})
    for key, effective_key in (('half_len_min', 'half_len_min_nt'), ('half_len_max', 'half_len_max_nt'),
                               ('gap_nt', 'gap_nt'), ('scan_step', 'anchor_step_nt'),
                               ('max_homopolymer_nt', 'max_homopolymer_nt'),
                               ('low_complexity_entropy_min', 'low_complexity_entropy_min'),
                               ('repeat_motif_min_repeats_2mer', 'repeat_motif_min_repeats_2mer'),
                               ('repeat_motif_min_repeats_3mer', 'repeat_motif_min_repeats_3mer'),
                               ('repeat_motif_min_repeats_4mer', 'repeat_motif_min_repeats_4mer')):
        same(sweep, key, candidate, effective_key, 'sweep')
    for key, effective_key in (('gc_min', 'gc_min_fraction'), ('gc_max', 'gc_max_fraction')):
        same(primer, key, candidate, effective_key, 'primer3', .01)
    recorded = snapshot.get('search', {})
    for key, effective_key in (('percent_identity', 'perc_identity'), ('query_coverage', 'qcov_hsp_perc'),
                               ('max_qualifying_loci', 'max_qualifying_loci'), ('blast_dust', 'dust'),
                               ('blast_soft_masking', 'soft_masking')):
        same(recorded, key, blast, effective_key, 'search')
    for key, effective_key in (('bowtie2_alignment_mode', 'alignment_mode'),
                               ('bowtie2_sensitivity_preset', 'sensitivity_preset'), ('bowtie2_no_unaligned', 'no_unaligned')):
        same(recorded, key, bt, effective_key, 'search')
