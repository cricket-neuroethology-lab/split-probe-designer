# B07 F2 backup failure-invariance contract

Status: owner-authorized F2 contract/test remediation, 2026-10-16. This document
supersedes only the literal SHM byte-invariance portion of the earlier B07:
"DB/WAL/SHM remain unchanged on failure." Historical failed tests/evidence remain
valid historical observations. Product backup and snapshot code are unchanged.

## Persistent state and operation window

For a qualified injected publication failure, DB and WAL must be byte-identical,
logical data and schema must be identical, integrity must remain valid, and no
application-owned persistent history record may change. The measured window
starts immediately before HistoryStore.backup and ends after it returns or raises,
including its source/target connection closure, publication attempt and cleanup.
A separate fixture holder keeps the source WAL active. Fixture creation,
deliberate reader-mark initialization, preparatory commits/checkpoints, post-window
logical verification and final-holder teardown are separate named phases. Their
effects cannot be silently included/excluded to hide a backup mutation. No
checkpoint is introduced inside the measured window. Static captured DB+WAL
copies are used for complete post-window logical comparison without priming the
measured connection. Missing files and empty files are distinct states.

## SQLite coordination: semantic, limited qualification

A source SHM difference is permitted only if attributable to real SQLite execution,
its field/layout/transition semantics are established for the actual runtime/VFS,
logical data and WAL-index consistency are preserved, readers and writers remain
operational, no application-level direct SHM manipulation occurred, and it does
not conceal failed/incomplete publication. Byte matching alone proves none of
these attribution properties. The test-only classifier is a controlled regression
oracle, not a product security or authorization mechanism.

Current qualification reference: root-cause audit
ppld_b07_root_cause_20261016_080106, SQLite 3.53.4 source ID
2026-07-24 19:02:57 bf7c7f30031888f4e796e429ab3978879485813aaca6f641c7b33e4e09459bcc,
macOS arm64 little-endian default unix VFS. Official versioned wal.c SHA256:
0c0467f7c4de773512b3327b0d3973fc31d50cf74603d6aec0e3b3e1c787e217.
Its WalIndexHdr is48 bytes; two copies precede WalCkptInfo, whose u32 reader array
begins at100. The observed aReadMark[1] low byte at104 changes00->02 (u32 0->2)
with mxFrame2, triggered by PRAGMA quick_check in _validate_v2_connection. This
is a state-dependent instance, not a universal offset or unconditional allowance.
Tests derive offsets from the version-scoped layout and reject unrecognized
versions, source IDs, VFSes, platforms or endianness when a mutation occurs.

No-change state is classified NO_CHANGE, with separate persistent-state and
no-direct-write checks. Unknown attribution, direct application writes, changes
outside established reader fields, inconsistent WAL state and unsupported runtime
layouts are NOT_QUALIFIED. For an already initialized mark, no further change is
needed. A concurrent older reader can require a different reader slot; qualification
requires its established layout, the actual traced update and snapshot/liveness
checks. The recorded audit establishes the unused aReadMark[2] ->4 case at
mxFrame4 while reader[1] remains2. A missing SHM can be reconstructed by SQLite;
the narrow classifier records it conservatively as NOT_QUALIFIED because full
WAL-index reconstruction is outside its two reader-transition templates, even
when SQLite attribution and data safety are observed. It is not forced into PASS.

## Publication and ownership remain unchanged

Successful backups must contain validated complete SQLite data and report success.
Failures must not produce a successful return/receipt or history entry. Existing
and concurrently created destinations remain byte-identical. Publication remains
atomic no-replace within supported filesystem assumptions. Staging is destination-
local; owned staging is cleaned after failure, unowned replacements are preserved,
and unsupported EXDEV publication fails safely. After-link durability/crash errors
can leave a complete backup, never an incomplete one; such files are not silently
deleted. Existing collision, failure-injection, crash and ownership coverage stays.

## Prohibited workarounds and acceptance boundary

Never restore/readjust reader marks, delete live SHM, suppress errors, disable
source validation, switch the backup API just to avoid a byte delta, ignore all SHM
differences, or weaken DB/WAL assertions. Negative classification tests mutate
only detached byte snapshots/specimens, never live SQLite sidecars. Contract/test
changes do not change scientific exports, snapshot semantics, schema or migration.
Passing implementation gates permits only pending-independent-audit status. No
commit/push/tag/release or independent acceptance is authorized in this phase.
