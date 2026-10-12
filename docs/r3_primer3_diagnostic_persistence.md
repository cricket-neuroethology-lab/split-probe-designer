# Primer3 Diagnostic Persistence V1

New runs declare `F6_PRIMER3_MEASUREMENTS_V1` in `run_identity.json`. The existing
`provenance_candidate_trace.primer3_summary_json` holds the versioned, typed
measurement record; no table, migration or sidecar is added. Subsequent candidate
trace enrichment preserves this column.

Production runs also declare `F6_PRIMER3_PARENT_V1`. Their writer requires one
matching `provenance_run_identity` and resolves every Primer3 candidate against
`child_candidate`, including exact target and anchor identity, before writing any
row. Parent-free helper use requires explicit `standalone=True` and is permitted
only when both run identity and child-candidate tables are empty; absence of a
lookup result never implicitly enables standalone behavior.

Each record identifies schema, run, candidate and target and contains exactly the
ten persisted `base_*` measurements. Each measurement is one of:

- `{"kind":"FINITE","value":55.0}`: finite original value, including legitimate
  finite sentinel values, unchanged in SQL.
- `{"kind":"NULL"}`: original missing measurement; SQL NULL.
- `{"kind":"NAN"}`, `{"kind":"POS_INF"}`, `{"kind":"NEG_INF"}`: authorized
  nonfinite diagnostic; explicitly converted to SQL NULL on a private row copy.

Strict JSON disallows duplicate keys, untagged nonfinite numbers, unknown fields,
extra values and ambiguous tags. Metadata is limited to 64 KiB per candidate.
Candidate IDs may not repeat within a batch or overwrite an existing measurement.
Validity flags accept native bool, integer 0/1 or None according to producer state;
measurement, penalty and screen flag fields do not accept bool as a number.

The writer validates all rows before mutation, using the existing Primer3 metric
validity helper and producer evaluation order. Missing Tm takes precedence over
other invalid measurements; invalid Tm leaves structural validity unevaluated.
Only completed rows have both validity flags true and the existing rounded sum
of structural metrics as penalty. No universal 0..100 or nonnegative-Tm rule is
introduced. Finite sentinel rejection and candidate-level outcomes are unchanged.
The in-memory rows used for scoring are not normalized or mutated.

Measurement INSERT and existing-F6-column INSERT/UPDATE share one savepoint. Both
roll back together on failure and never commit the caller transaction. New-write
run and existing parent/trace identities must agree. Optional explicit diagnostic
records must exactly match the typed original input; they cannot override it.

F6 hashes the containing SQLite database, and on reopen independently verifies
metadata types, all field/value links, producer status relationships and orphan
records for marker-bearing runs. It refuses missing/malformed tags even after a
caller attempts re-finalization with fresh hashes. Cleanup retains this database
and its diagnostics. Interrupted finalization remains explicitly INCOMPLETE;
the worker records FAILED and re-raises rather than reporting successful completion.

Old runs without the new marker retain their original NULL/Inf and historical
read/export behavior. F6 labels their diagnostic origin `LEGACY_ORIGIN_UNKNOWN`;
it never infers that an old NULL was NaN. There is no retrospective migration.
For diagnostic-contract runs whose candidate ancestry is genuinely unavailable,
measurement tags are still validated but parent linkage is reported as
`LEGACY_PARENT_UNKNOWN`. When ancestry exists, F6 independently resolves every
measurement row to `child_candidate`; an orphan or target/anchor mismatch fails
verification even when its JSON tag is internally self-consistent.
Ordinary F6 hash verification is integrity, not proof of artifact authenticity.

P1/P2 validation covers the real producer, direct boundary and real-tool worker
paths separately. Native macOS/Ubuntu desktop and installed-distribution acceptance
remain separate gates; offscreen Qt tests do not certify real desktop operation.
