# R3-FIX3 score persistence boundary

New worker writes validate candidate identity, eligibility and score domains
before inserting any row in a batch. Eligible selection scores are genuine
finite numbers in [0, 100]; their Tm, Primer3 and repeat components are required
in [0, 1]. Ineligible selection scores may remain NULL, and missing components
on genuinely ineligible rows remain supported. Zero is a valid score.

Raw Primer3 penalties are not percentage scores. Their existing finite-value
validation is retained without imposing a 100 ceiling. Structure-adjusted
scores are supplementary, not selection scores or ranks. Structure updates
require complete bounded scores on success and NULL scores on engine failure.

Both insertion writers reject duplicate candidate identities. Display ranks
must also be unique positive integers. Duplicate scheduler output is rejected
before sorting or truncation. SQL INSERT no longer silently replaces a previous
candidate. Batch savepoints roll back SQL failures without committing or rolling
back unrelated caller work. The worker still owns the larger transaction.

Primer3 evidence committed before selection remains available after failure.
Uncommitted display, score and trace writes are rolled back by the worker. A
later failure cannot undo an earlier legitimate commit; its retained rows are
failure evidence, not a completed scientific result. A VERIFIED failure manifest
confirms integrity and does not change the run status to completed.

No schema migration, historical reader, scoring formula, interval selection or
tie-breaking policy is changed. In particular, the existing interval scheduler
uses `end <= start` for compatibility. This patch preserves that convention.
The compatibility-only missing-penalty fallback remains unchanged.

Regression coverage: `test_r3_fix3_score_boundary.py`, existing selected-row and
numeric-contract tests, and isolated real-tool lifecycle fault canaries recorded
in the external R3-FIX3/V3 evidence packet. The older structure-failure test
fixture now supplies the mandatory components of its eligible base score row;
its failure-status and unchanged-selection assertions are preserved.
