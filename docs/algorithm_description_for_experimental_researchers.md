# Split Probe Designer scientific algorithm

## Scope

SPD designs paired antisense DNA binding arms around a configurable gap in a
target sequence. It generates candidates, applies hard scientific filters,
evaluates surviving candidates, selects a weighted non-overlapping subset, and
performs structure-aware rejection and reselection. It is deterministic for a
fixed request, reference data, dependency set, and tool output.

## Candidate generation

For each allowed gap position, SPD evaluates the full cross-product of left and
right arm lengths within the configured bounds. Both binding arms are reverse
complements of their target segments. Equal minimum and maximum lengths produce
a fixed-length search; different bounds allow the two arms to vary
independently.

Candidate filters include canonical DNA, GC range, homopolymers, tandem
repeats, dinucleotide entropy, optional excluded annotation intervals, binding
arm Tm, and reference-genome similarity.

## Thermodynamics and specificity

Primer3 evaluates the target-binding arms using the documented fixed chemistry.
Bowtie2 screens combined target tiles and nucleotide BLAST evaluates individual
arms against the researcher-supplied reference. These stages operate on the
binding arms; adaptor sequences are not added to binding-arm Tm or genomic
specificity queries.

Specificity results are limited by the supplied reference, index construction,
external-tool behavior, and configured thresholds. They are not proof of
exhaustive off-target exclusion.

## Adaptor and full-oligonucleotide construction

Each run resolves and freezes one enabled registered adaptor pair. The 5′ asset
contains the P1 adaptor with its terminal spacer; the 3′ asset contains the P2
terminal spacer and adaptor. SPD constructs:

- P1: 5′ adaptor/spacer + left target-binding arm
- P2: right target-binding arm + 3′ spacer/adaptor

The same canonical P1 and P2 strings are used for full-oligonucleotide
structure evaluation, saved-result verification, and synthesis-oriented FASTA
and Plate export. Missing, disabled, malformed, or inconsistent pairs are
rejected; SPD does not silently substitute another adaptor pair.

## Scoring and non-overlapping selection

Surviving candidates receive a weighted score derived from configured
non-structure quality components. SPD uses weighted interval scheduling on
1-based inclusive candidate footprints to choose an overlap-free set.

When structure evaluation is enabled, SPD evaluates the selected full P1 and
P2 oligonucleotides with ViennaRNA or optional RNAstructure. A rejected pair is
removed and the same weighted non-overlapping selection is repeated until the
selected set is stable. Structure settings do not change the binding-arm
candidate domain, Primer3 chemistry, specificity inputs, or the underlying
weighted scheduling objective.

## Reproducibility and provenance

At launch, SPD writes a frozen run context containing targets, effective
settings, reference identities, adaptor identities and sequences, and source
identity. Later edits to the live asset registry do not alter that run. Tool
invocations, candidate decisions, saved results, exports, and provenance
sidecars are linked by checksums and run identifiers.

Historical saved results are reopened under their recorded contracts. SPD does
not recalculate them with current registry values or current defaults.

## Interpretation

SPD is a computational design aid. It does not predict experimental assay
success, compensate for incomplete references, or replace experimental
validation.
