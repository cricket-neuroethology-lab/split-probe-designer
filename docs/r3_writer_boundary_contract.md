# R3-W1/W2 New-Write Boundaries

These guards apply only to new writes in `jobs/design_run_stub.py`. Historical
readers, S1 migration, scientific producers, scoring and export are unchanged.

## Qualified Boundaries

- `search_hit_raw`: typed identifiers, optional numeric measurements, finite
  supplied measurements, percentages in [0,100], nonnegative counts/evalue,
  positive supplied 1-based coordinates and alignment lengths, nonnegative
  0-based coordinates, consistent paired coordinate origins, SAM strand +/- or
  BLAST strand plus/minus, and
  integer full-length flag. NULL measurement fields remain valid. Reverse
  endpoint order is not rejected: raw alignments are not candidate intervals.
  Repeated raw HSPs remain distinct evidence. This is a legacy helper without a
  current production caller, not a claim about current raw-artifact coverage.
- `candidate_eval`: typed IDs and parent identity when present, positive arm
  lengths, integer binary flags, nonnegative aggregate counts and lengths,
  optional mismatch count, and the producer's eligibility/BLAST conjunction
  and count/risk summary equations.
  Endpoint counts retain -1 for unmeasured halves. A missing standalone parent
  is not rejected: these helpers historically also support isolated tables.
- `tile_bowtie_screen`: typed identity, nonnegative gap, positive arm/tile lengths,
  additive tile length, pending (-1 count/0 pass) or the existing <=1-hit tile
  acceptance decision and matching status. Bowtie2 policy is not changed.
- `half_blast_screen`: typed identity and L/R side, positive ordered length
  bounds, safe-max zero or within the range, integer pass flags, nonnegative
  assessed counts and backoff count, or the producer's pending sentinels.
  Persisted summaries do not contain the configured locus limit or complete
  per-length decisions. Guards must not reconstruct PASS from count <=1 or
  assume percentage screening is monotonic in length.

All four validate the entire batch before SQL and use the existing savepoint
executor. A failed batch rolls back its own changes, preserving the caller's
earlier pending work. The helper never commits. Worker exception handling owns
outer rollback, failed status and failure provenance. A VERIFIED failed manifest
is evidence integrity, not successful scientific completion.

Existing conflict contracts remain: raw INSERT appends, while the three summary
writers use INSERT OR REPLACE. Repeated keys retain last-write behavior; no new
deduplication or historical-read guard is introduced.

## Primer3 Policy Hold

`_insert_candidate_primer3_rows` is unchanged. The production producer explicitly
retains invalid thermodynamic measurements under `invalid_primer3_tm` and
`invalid_primer3_metric`; validity flags can be native bool, and unmeasured values
can be NULL. A diagnostic NaN becomes NULL in SQLite; infinity and a finite
sentinel can remain diagnostic evidence. Blanket finite rejection would turn
an existing candidate-level rejection into whole-run failure. Replacing values,
adding a diagnostic sidecar or changing the schema needs an explicit persistence
policy decision. No such scientific or storage policy is invented here.

Primer3 penalty and Tm are not 0-100 selection scores. This hold does not certify
the unchanged writer as safe against arbitrary direct malformed input. Its
typed/domain and independent batch-atomicity qualification remains open.

Native macOS/Ubuntu desktop acceptance, installed package metadata and
RNAstructure remain separate qualification gates, not offscreen-test claims.
