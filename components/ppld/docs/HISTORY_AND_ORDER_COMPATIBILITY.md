# History compatibility and order contracts

Database user_version remains2; schemas/triggers/migration SQL are unchanged.
Manual Save Layout and verified export are already separate entities:
layouts.origin=EXPLICIT/EXPORT, layouts.visible/saved_at, history_audit.SAVE,
exports.state/verification_status and assignment_order provide the distinction.
No extra database field is necessary.

The existing snapshot and layouts.algorithm_version field is now operationally
bound to the immutable LayoutPlan. PPLD_PLACEMENT_V1 retains the original F2
validator, role-normalized assignments and well-sorted plate rows. Its manifest
payload is not extended, so existing receipts can still verify. New working
layouts use PPLD_PLACEMENT_INPUT_ORDER_V2, exact source/record ordinal order and
unsorted per-plate assignment rows; the export manifest records that algorithm.

Old history reads use embedded bytes and stored assignments, not source paths
or build_plan. A transient identity projection reuses the unchanged strict F2
coordinate/name/sequence checker for the new algorithm; it does not regenerate
or rewrite stored wells. The indexed algorithm column must match the snapshot.
Unknown algorithms, assignment reordering and corrupted names/sequences/wells
remain errors. New manual/working snapshot admission requires the current
algorithm; open old layouts read-only or choose Edit as New. Existing old export
re-export keeps its old layout identity and original semantics.

A real disposable F2-generated DB and CSV/TSV/XLSX receipt were retained before
source edits, then copied and read/verified/re-exported by the new candidate.
No owner history is used. Old v1→v2 migration tests remain in the suite. This
is forward read/re-export compatibility, not a promise that older executables
can interpret new input-order exports. No owner DB upgrade or rewrite is run.

Backup publication/SHM classification rules are unchanged. The source-hash pin
in the B07 test is rebound only after verifying HistoryStore.backup is byte
identical; classification templates/runtime identity/negative controls are not
relaxed. The new history module hash is recorded in the change evidence.

V1 Export/Re-export creates a new event with the original legacy row semantics;
it does not upgrade order. The current GUI has no V1-specific warning. Use Edit as New
for input-order placement; cross-gene arm interleave then requires a corrected new input
with complete contiguous gene blocks. This is a documented compatibility limit, not
a permission to reorder a saved snapshot.
