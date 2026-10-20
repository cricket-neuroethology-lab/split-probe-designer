# TEST capture publication and recovery contract

These APIs are TEST-only. They do not configure production Tier B, authenticate
historical originals, replace strict RN02, grant catalog authority or prove science.
The caller supplies the same immutable PreparedCapture and externally pinned
TestPolicy to publish_test_capture or explicit recover_test_capture.

All payload and manifest files, private pending marker and directories are synced
before a no-replace hard link creates COMPLETE.json. Cooperative publishers and
recovery serialize using flock on the destination parent inode. Unsupported locking
or linking refuses; existing snapshot directories are never adopted by publish.

Visibility linearizes at unlink of .complete.pending, leaving the full final marker
as its only link. Verification before that refuses the pending/duplicate-link state.
Successful publish returns a Path only after child and parent directory fsyncs.
An OS acknowledgement is not a physical power-loss guarantee. The final verifier
checks byte/trust integrity; it does not independently attest previous fsync calls.

After visibility commit the publisher never rolls back COMPLETE.json. An error
raises CapturePublicationOutcome: committed=True and status
COMMITTED_DURABILITY_UNCONFIRMED, or COMMITTED_DURABLE when OS syncs already
acknowledged. snapshot_root binds the outcome. The chained original error remains.
If the syscall succeeds before an exception is delivered, owned marker/link state
is checked before deciding whether commitment occurred. Inability to observe it
returns COMMIT_STATE_UNVERIFIED with committed=None. These are explicit outcomes,
not claims that no publication occurred. Do not blindly retry publish or delete.

Recover with the same prepared bytes and TEST policy. Recovery validates exact
inventory, every payload/manifest byte, external catalog and domain/source bindings
before changing anything. Complete pending marker may be linked and committed;
an interrupted two-link marker may finish only if both names are the same expected
inode. Existing valid committed state is revalidated/resynced without byte rewriting.
Repeated recovery is idempotent. Missing/partial/foreign/tampered inputs refuse;
recovery never repairs payload, replaces a foreign marker, enrolls a catalog or
upgrades Tier C. Prevalidation refusal is not proof that an old commit never existed.

A caught precommit error can roll back only the final link this invocation owns.
Cleanup denial is explicit PUBLICATION_CLEANUP_FAILED and leaves evidence for
validated recovery. After hard process termination no Python outcome is returned;
inspect/recover the durable on-disk state, never infer status from the dead parent.
Owner-only cooperative writers are the scope; a hostile same-user actor or kernel
can still change evidence and must cause refusal/independent review.
