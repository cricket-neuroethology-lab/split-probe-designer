# A3-R2 New-Run Contracts

Version remains 2.0.0. These checks apply to new scientific runs and new or
updated presets, not stored results or historical exports.

- `scientific_contracts.BLAST_FIELDS` defines the complete ordered BLAST TSV
  schema. Snapshot preflight and the command builder reject missing or altered
  formats; the parser names columns using the same definition. Equivalent
  whitespace is accepted. Existing saved noncanonical formats must be corrected,
  not silently converted at execution time.
- Maximum qualifying genomic loci is an integer >= 1, default 1. The GUI range
  is 1..2147483647. An old zero-valued preset is still readable and remains stored
  unchanged. The editor displays a validation message and requires Apply/save
  to use the displayed valid value. Execution of an unchanged zero snapshot fails.
- All four scoring weights must be finite and within the existing GUI range
  0..100, and at least one must be positive. Individual zeros remain valid.
  R3 applies this range at preset, snapshot and worker boundaries as well;
  no sum-to-one rule is introduced. The existing
  active-weight normalized `weighted_score_v1` formula and scheduling are unchanged.
- An absent genome path/checksum pair (including empty GUI placeholders) remains
  optional. A readable path alone is hashed and recorded as `CALCULATED`; this is
  not a verified declared checksum or proof of index ancestry. Explicit invalid
  hashes are `INVALID_DECLARATION`; missing/unreadable references are
  `REFERENCE_UNAVAILABLE`; valid unequal hashes are `MISMATCH`. Only a matching
  declared hash is `VERIFIED`. Failures occur before scientific tool invocations.
- Plate Export sidecars must be JSON objects with a valid matching `export_sha256`.
  Optional linkage fields must have their expected types. Legacy FASTA without
  a sidecar remains supported. Malformed JSON, encoding, checksum, and revision
  errors produce controlled nonzero CLI errors before any output, including
  dry-run. `--debug` explicitly enables traceback diagnostics. Readable symlink
  sidecars remain supported subject to the same checksum/revision validation.

No historical ranking, sequence, score, locus decision, S1 migration, P1/P2,
or Plate Export packing is recalculated. Stored identity95 is preserved, since a legacy
default cannot reliably be distinguished from an intentional user override.
Integrity verification is not authenticity; reference/index ancestry that was
not recorded remains unavailable. Offscreen tests are not native desktop acceptance.

## R3 Boundary Clarification

Preset construction intentionally overlays supplied values onto authoritative
defaults. An omitted maximum-loci value becomes 1; an omitted scoring weight
becomes 1.0. These are completed defaults, not explicit user overrides. Explicit
invalid values (including null, booleans, non-finite numbers, out-of-range weights
and all-zero weights) are rejected after completion and before persistence.
The complete effective sections are saved. Preset update validates the resulting
effective sections too; existing readers and S1 migration are unchanged.

A completed new-run snapshot is a different boundary: all required scientific
values must already be present. Missing weights or maximum-loci values are errors,
not invitations to fill defaults. The worker independently validates this snapshot
before candidate generation or scientific-tool execution. Existing historical
results are not subjected to new-run validation or recalculated.

Calculated scoring components, accumulators, final scores, scheduling inputs/totals
and score persistence boundaries reject NaN/Inf with an explicit failed run and
failure provenance. The weighted mean, component definitions, candidate eligibility,
scheduling recurrence and tie-breaking are unchanged for valid inputs. Existing
Primer3 invalid-metric/sentinel classification remains separate and unchanged.
The editor marks invalid stored weights and blocks Apply/save until corrected;
merely reading an old preset does not rewrite it or clamp its stored values.

## R3-FIX2 selected-result and weight-editor boundaries

Selected rows are validated after scheduling, before sorting/truncation or numeric
conversion, and independently as a complete batch before display-subset writes.
Selection scores and scheduler weights/penalties are finite numbers in 0..100;
normalized component scores are in 0..1. Booleans, strings, absent scores and
NULL are not numeric scores. Selected rows require eligibility=1, nonempty
candidate/target identities and valid intervals. Rank is assigned by the selector
after scheduling; an already supplied rank, and every persisted rank, must be a
positive integer. Primer3 penalty is a finite sum of TH metrics, not a percentage.
Failures roll back the uncommitted stage before failure-provenance finalization.
Previously committed upstream evidence remains available. Valid empty selections
still complete. Historical readers are not subject to these new-write guards.

The four scoring-weight controls use round-trip float text (`repr`/`float`),
including scientific notation and subnormal values, rather than fixed decimal
quantization. Apply and preset save validate finite values in 0..100 and reject
an all-zero vector. Arrow steps are explicit edits of 1.0, bounded to 0..100.
Invalid typed values remain visible and block Apply/save; opening and applying a
valid stored preset does not change its effective weights. Defaults, formulas,
normalization and scientific policies are unchanged.

The legacy missing-Primer3-penalty fallback is retained. The current builder
initializes a numeric penalty and only marks rows completed after metric
validation, then assigns the numeric sum. Current production does not deliver
missing completed penalties to the selector. Historical reading behavior is
unchanged; removal of compatibility fallback is not part of this repair.
