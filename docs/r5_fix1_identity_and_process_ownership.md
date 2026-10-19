# R5-FIX1 scientific identity and Linux ownership

This repair addresses the R5-IA counterexamples without changing generation,
eligibility, Primer3 chemistry, weighted scheduling, full-oligo RNAfold settings,
selection, or native/Plate Export export formats.

The independent verifier enforces author-approved arm chemistry/Tm as typed
finite values and integer Primer3 enums. It checks retained actual Primer3
Boulder input tags and target-complementary arm sequences. It checks context,
result, worker state, DB provenance ancestry, input capture, and export identity.
A161 requires the exact case-preserving fragments, orientations, spacer positions,
registered asset snapshots, candidate asset IDs, and full P1/P2 assembly.

New FIX1 runs capture the registered pair/assets through read-only SQLite before
calculation. A write-once JSON input record and a run-local SQLite witness bind
context bytes, effective settings and registration identity. The verifier rejects
missing/downgraded witnesses rather than inventing historical evidence.
Existing valid R5 runs get retained-input/context/chemistry/assembly checks but
are not retrospectively assigned the FIX1 registered-DB capture. RC2 retains its
documented verification/export semantics, including prior structure behavior.

## Trust boundary

Write-once capture and SHA256 detect inconsistencies and bind evidence; neither
is a digital signature or an external immutable trust anchor. An actor able to
replace all provenance, databases, retained tool evidence, code and external
ledgers can fabricate a self-consistent permitted run. Standalone F6 therefore
continues to report integrity scope, not authenticity. Raw input binds approved
calculation chemistry; historical Primer3 output measurements retain their
existing typed diagnostic contract, not a newly invented raw-output capture.
Production needs independent frozen-source/wheel/reference/run-ledger review.
Verification uses run-local captures rather than mutable current user registries
or live historical DBs, so relocating evidence does not migrate originals.

## Linux process ownership

Actual worker search/version calls and recorded Primer3/RNAfold calls use an
owned execution wrapper with the same tool argv, stdin, I/O and scientific
parameters. Each tool supervisor starts in a private session and uses Linux
parent-death notification; the worker also observes loss of its owning GUI or
controller. The private supervisor is a child subreaper, adopting/reaping nested
children, including detached-session descendants on wrapper exit.

Cancellation freezes the owned tree, pins PID identities using pidfd, requests
TERM/CONT, then escalates within finite operational grace periods. Start-time
checks and pidfds avoid signalling recycled PIDs; no process-name matching or
unrelated process-group signalling is used. Native Python pidfd APIs or libc
pidfd functions are supported because the qualified Python build lacks the
Python-level APIs. Failure to clean up returns a Stop failure, not successful
cancellation. Failed/STARTED evidence stays incomplete and cannot become a zero
or a completed selection. The production RNAfold deadline remains 60 seconds. Native signal masks are
restored in the single-thread supervisor child before exec; a dedicated private
status channel preserves negative signal return codes without an artificial
supervisor core dump. A parent that disappears can leave a broken status pipe;
this is failed/incomplete supervision, never successful output.

Pre-database aborted, failed, running or finalization-pending R5 attempts also
require a NEW run ID and preserve their files. Pristine pending input remains
startable, and a verified completed run is a byte-preserving no-op replay.

This protects cooperative production trees, cancellation, tool deadlines,
normal wrapper exits, and abrupt owning-parent exit. Kernel failure, a deliberate
kill of every supervisor, malicious escape from the ownership contract, and
host reboot cannot be certified as successful cleanup. Such attempts remain
missing/incomplete; no successful output follows from their termination.

## Deferred findings

Exact historical wide-arm retries and representative 1,434-job capacity are
still unqualified. Copied-query indexing is diagnostic evidence, not proof of
whole-job recovery and not a reason to alter the scientific manifest.
Same-version installation must be qualified by wheel/module/source identity
before workers, using a private installation; version alone is insufficient.
Native uppercase adaptor presentation remains unchanged. Real desktop GUI,
Mac/RC3, optional unavailable original user-DB fixture, independent re-audit
and explicit M3 authorization are separate gates. No publication readiness
or manuscript production authorization is granted by this local repair.
