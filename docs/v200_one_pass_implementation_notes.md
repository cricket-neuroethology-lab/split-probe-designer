# v2.0.0 One-Pass Implementation Notes

Status: implementation plus C2 historical-run compatibility validation.

This note records the implementation contracts tightened after the v2.0.0
legacy/dead-configuration audit.

## Configuration Writes

New design-parameter preset writes no longer emit runtime-dead sweep metadata:
`half_len_pref`, `probe_len_min`, `probe_len_pref`, or `probe_len_max`.
The S1 migration still recognizes exact historical seeds containing those
fields, but migrated/current preset payloads use only active sweep controls:
`half_len_min`, `half_len_max`, `scan_step`, and explicit `gap_nt`.

The old Bowtie2 `report_all_alignments` setting is no longer written by fresh
settings payloads. Existing legacy payloads may still contain the key; runtime
screening continues to use the fixed `-k` tile-screening contract.

## Explicit Numeric Defaults

Runtime configuration readers now distinguish missing values from explicit
zero values. Legal zero values such as `gc_min_fraction=0.0`,
`low_complexity_entropy_min=0.0`, `structure_alert_threshold=0.0`, and zero
quality weights are preserved. Strictly positive candidate-generation values
such as `gap_nt`, `anchor_step_nt`, and arm lengths reject zero explicitly.

## Bowtie2 Tile Geometry

Split-probe arms are stored as antisense sequences relative to the target.
The Bowtie2 tile query for a contiguous target span is therefore assembled as:

```text
right_probe_antisense + N_gap + left_probe_antisense
```

This is the reverse-complement order of the target span
`left_target + gap + right_target`. It replaces the previous
`left_probe_antisense + N_gap + right_probe_antisense` ordering, which did not
represent a contiguous target interval.

## Primer3 And Tm Identity

Primer3 `check_primers` records now explicitly set primer size limits from the
actual candidate arm lengths and Tm limits from the frozen run-context Design
Parameters. No new salt, magnesium, concentration, or thermodynamic model
defaults are introduced here.

Tm filtering now includes `candidate_id` in the left/right identity keys and
rejects rows missing candidate identity. This prevents one candidate sharing an
anchor/coordinates/sequence from validating another candidate's Tm result.

## No-Apply Run Defaults

Run setup now creates a complete run-ready design snapshot even when the user
has not opened or applied the Design Parameters dialog. The snapshot includes
candidate generation, search defaults, Primer3/Tm defaults, scoring defaults,
and structure-QC defaults.

## C2 Historical Compatibility And Output Cleanup

Fresh output schemas and exports no longer write the legacy
`candidate_eval.rank_score`, `candidate_eval.rank_order`, or
`candidate_eval_summary.top_rank_score` fields. These values were confirmed to
be dead output-only metadata rather than the Results display source of truth.

Results remains backward-compatible with old run databases. When
`display_candidate_subset.rank_index` is present as a complete, positive,
unique 1..N rank sequence for the displayed candidates, Results preserves that
persisted order exactly for both historical and current runs. If the saved
subset rank metadata is missing, duplicated, or inconsistent, Results falls
back to the previous deterministic ordering path (`selection_score` for current
runs with `candidate_score`, or `primer3_penalty` for pre-score legacy runs)
instead of silently inventing ranks.
