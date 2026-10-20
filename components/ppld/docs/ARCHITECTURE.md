# Architecture and frozen owner contract

Stage A reference: owner specification dated 2026-10-15, and the prior
SPD_PLATE_SOURCE_AUDIT_20261015 evidence bundle. The new specification resolves
prior choices: Target Label is a grouping key without biological inference;
pair order is first arm appearance; A,B,A retains three runs; source boundaries
close blocks only in Target-separated; same physical input is rejected; equal
bytes at another path are warned; output names collide by exact Unicode string
and are rejected; CSV/TSV are per plate. SPD remains read-only.

models.py defines frozen SourceInstance, SourceRecord, ProbePair, TargetRun,
WellAssignment, LayoutPlan, NamingPolicy, PlacementPolicy, SourceOptions and
ExportPlan. Source records retain zero-based ordinals, original full header and
case-preserving concatenated FASTA sequence lines. Only canonical ACGT DNA is
accepted, case-insensitively; whitespace, ambiguity and modifications are
explicit errors rather than lossy normalization.

fasta.py snapshots bytes, sidecar bytes, checksum and physical identity. Pair
buckets preserve first occurrence; missing/duplicate arms and contradictory
metadata are errors. R5 decoding requires an explicit checksum-bound sidecar.
No auto-percent-decoding is applied to legacy names. Such a sidecar binds input
interpretation to bytes; it does not authenticate an external scientific run.

naming.py is an isolated versioned extraction/adaptation of the audited SPD
header field order/escape contract. It never imports SPD. Original name mode
preserves everything after the leading >. Regenerated names omit unavailable
metadata and always append P1/P2. There is no template language. Default naming
preserves Original Name; the six metadata flags default ON for regeneration.
New metadata is never fabricated. No ASCII sanitization/truncation occurs.

placement.py owns a monotonic pair-slot cursor and all eight modes. A source
with Disallow is preflighted as a whole, including ordered-run padding, against
current/fresh plate capacity. Names do not enter coordinate arithmetic. The
result is a frozen plan; invalid recalculations are not exportable.

session.py handles atomic import batches, physical duplicates, independent
source identities, source-list reorder and invalidation. A failed parse leaves
the prior source state untouched. A successfully parsed import with capacity or
name conflict remains visible but publishes no valid plan until corrected.

exporting.py serializes four columns and richer XLSX views/mapping/metadata.
The trusted ExportPlan and freshly reparsed source snapshots are the authority
for verification. Resealing arbitrary manifest bytes cannot override current
settings/mapping. Deterministic ZIP timestamps derive from the audited SPD
mechanism. An exclusive new export directory protects existing outputs.

GUI: independent PyQt6 model/controller and read-only circular 8x12 viewer. External file
URLs and internal source-ID reorder MIME types are distinct. Native file dialog
and external drop both use Session.import_paths. Source identity drives all well
highlights and survives reorder/navigation. viewer.py validates a LayoutPlan at
its boundary, maps assignments to 96 circular wells, builds outlines from actual
contiguous occupied regions and owns transient hover/pair emphasis. Colors use
source-scoped target identity and a deterministic categorical palette. Hover
never calls Session.recompute; selection and placement changes repaint from the
trusted plan. Qt widgets do not pair or allocate. The GUI does not use SPD
application data, databases, or scientific tools.

history.py owns schema version 2, immutable canonical layout snapshots, indexed
search, independently saved layouts, export events, recovery, deletion lifecycle,
storage management, integrity verification and SQLite Backup API use. One immutable
layout snapshot is referenced by zero or more export events.
Current export validates fresh FASTAs through the v0.2 path; re-export validates
stored bytes and assignments and never calls build_plan or reads original paths.
Completed rows and normalized children are protected by triggers and API checks.
Existing databases pass a no-write admission step before any live connection or
recovery: stable copies of the database and WAL/SHM sidecars are checked for
integrity, version, v1 table/column/constraint/index/trigger semantics and
foreign-key violations. Only an absent path enters the exclusive new-database
initialization path. Rejection raises a structured HistorySchemaError; the GUI
enters an explicit history-disabled mode and presents one controlled error.

Publication uses a private same-parent staging directory, semantic readback,
file fsync, and directory rename under a destination lock. PREPARING,
PUBLISHED_PENDING_VERIFICATION, COMPLETED, FAILED and RECOVERY_REQUIRED model
the filesystem/database boundary. Startup recovery verifies published evidence
before completion and retains unknown or invalid files for diagnosis. In v0.3.1,
the destination is reserved before an event row is created. A private marker in
the published directory binds the event ID, layout hash, canonical destination,
filesystem identity, reservation nonce, manifest hash and complete artifact
inventory to an independently stored SQLite event record. Recovery requires an
exact match plus semantic readback and cannot adopt another event's directory.

Schema-v1 databases are admitted and scientifically validated before a verified
backup and transactional v2 migration. Layout payload columns and normalized
children remain immutable. Delete/restore state is operational metadata. A
transaction-scoped permanent-deletion pathway temporarily removes only the
specific protection triggers needed for an already soft-deleted, dependency-free
record, restores them before commit, and never touches external artifacts.

This is v0.4 implementation qualification, not an independent release acceptance claim. Exact current
commands, tests, fixture hashes and gates are in the sibling evidence bundle.
