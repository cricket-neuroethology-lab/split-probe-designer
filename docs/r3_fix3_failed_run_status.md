# R3-FIX3 failed-run Results presentation

ResultsTab retains the existing right to inspect and export committed rows from
a failed historical run. The summary now explicitly labels failed runs as
`FAILED / incomplete` and states that retained rows are not a finalized
successful probe set. This also applies when the requested failed run has no
selected rows. Requested-run ownership and no-fallback behavior are unchanged.

Status is read from the requested run's worker status, run identity, result
summary and historical run record. Any recorded failure takes precedence over
stale intermediate completed metadata. Metadata identifying another run is not
used. When completion cannot be established, the summary says so instead of
implying success. No new Qt signal connection is introduced.

Export eligibility, sequences, rank order and existing FASTA/Plate Export transformations
are unchanged. Exports continue to record the requested run and candidate IDs.
Export provenance re-finalization preserves a failed run's failed status.
Runtime validation uses disposable copies, never production history databases.

Automated offscreen window/event-loop validation is not native macOS or Ubuntu
desktop acceptance. Native desktop and installed-distribution metadata checks
remain separately gated after prerelease.
