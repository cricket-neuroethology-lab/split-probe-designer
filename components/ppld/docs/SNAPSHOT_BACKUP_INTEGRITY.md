# Snapshot and backup integrity

History admission and immutable snapshot export/verification validate embedded
FASTA identities, complete arms and source-scoped candidate order, canonical
paired-row coordinates, monotonic allocation with the recorded block/plate
boundaries, effective per-source settings, and globally unique output names.
The checker reads the stored assignments without generating, sorting, repairing
or replacing them, calling the placement engine, or consulting original files.
Invalid snapshots fail explicitly; SQLite schema remains v2.

History backups stage through SQLite's Backup API on the destination filesystem,
validate SQLite/schema integrity, fsync the completed file, and publish using
os.link with no overwrite fallback. Existing files, directories and symlinks,
including objects created after preflight, cause controlled failure. The parent
directory is fsynced before and after publication. Unsupported link/fsync/staging
operations fail closed. Cleanup removes only the original temporary inode.
A crash before publication may leave a private-named staging file; it does not
publish an incomplete backup. A crash or durability error after linking can leave
a complete backup at the destination. Such a file is never automatically removed.
Cross-device link errors are rejected; staging beside the destination avoids
requiring a link from the source database filesystem.

The owner-approved B07 F2 failure-invariance contract is normative in
[B07_F2_CONTRACT.md](B07_F2_CONTRACT.md). Persistent DB/WAL bytes, logical
history, integrity, no-clobber publication and cleanup guarantees remain strict
within the documented operation window. Only independently established,
SQLite-attributed coordination activity may be qualified; arbitrary SHM changes
are rejected. Source validation and the online backup implementation are
unchanged. The previous literal SHM-byte assertion failed historically and that
evidence remains unchanged. F2 does not grant independent/release acceptance.
