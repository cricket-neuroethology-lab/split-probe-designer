# Execution snapshots and integrity

New worker executions require complete resolved candidate, search, Primer3 and
scoring settings. Missing sections/required values, invalid domains and conflicts
with recorded sweep/search sections fail before candidate generation or tools.
This validation is not invoked when reading historical runs. Explicit valid zeros
are preserved. Optional structure-only settings are required when that engine runs.

Fresh default BLAST identity is 85 percent. No-Apply uses the saved application
settings and records those same effective values. Apply uses the selected working
preset/settings. Existing saved 95 percent is retained: there is no reliable way
to distinguish an old implicit default from an intentional setting, so no migration
is performed. Equivalent effective settings retain the same scientific decisions.

When both a genome FASTA path and SHA-256 are explicitly declared, a new execution
verifies them before generation/search. Absent historical identity is not treated
as a mismatch. Matching FASTA identity does not prove Bowtie2/BLAST build ancestry;
unknown ancestry remains UNAVAILABLE/LEGACY_NOT_RECORDED.

After cleanup, targets.fasta is DELETED_AFTER_PARSE even when its sequence remains
in target_input. The recorded original checksum is retained. Manifest verification
checks listed files and refuses nonempty WAL residue for listed SQLite databases.
Empty WAL/shared-memory files remain compatible with normal SQLite readers.
Other added files are reported as untracked_artifacts, not authenticated evidence.
Legacy runs without manifests retain their legacy read status.

Finalization and immutable local revisions provide byte-integrity evidence, not
cryptographic authenticity. A party with write access can modify and re-finalize a
run. No signed external trust anchor is claimed. F5 decision ledgers and final-byte
manifests remain the existing sources of truth. INDETERMINATE still aborts the whole
run; this policy and all scoring/selection/P1/P2/Plate Export packing rules are unchanged.

The Plate Export CLI returns a concise nonzero error for invalid export provenance. Use
--debug for the original traceback. Native desktop and installed distribution
metadata acceptance are separate post-prerelease gates.
