# R5 structure-aware uncapped scientific contract

Mode is explicit `scientific_selection_mode=structure_aware_uncapped_v1` in every effective snapshot. Absent mode stays legacy_rc2. All four legacy cap keys are rejected, even zero. Candidate generation, cheap scores, per-target production interval scheduler and deterministic score-descending/CID-ascending output order are unchanged.

Each arm independently satisfies 61.5 ≤ Tm ≤ 66.5 °C with preference 64.0 °C. Primer3 chemistry: monovalent 50 mM, divalent 1.5 mM, dNTP 0.6 mM, DNA 50 nM, tm_formula=1, salt_corrections=1. Initiator/spacer sequences are excluded from arm Tm. Gap=2 nt; only independent left/right permitted arm ranges differ between rules.

Verified A161 pair identity and asset IDs are in each run's isolated asset/context evidence. P1 prefix is GGTACGCGAaa and P2 suffix aaAGGTAGGTGTAA in author orientation. Native export uppercases the full sequence; lowercase presentation is a separate formatter contract, not a native case-parity PASS claim. Golden source SHA256 is 40af8d9ff21ed96c433e7b69024e08150825e124347c8b9f0da0b83b79108040.

Actual ViennaRNA RNAfold 2.7.2 evaluates complete P1/P2, `--noPS -P DNA -T 37.00`, documented tool defaults salt=1.021 M/dangles=2. Warning=3, reject=8. Both scores must be finite and <8 to PASS; either ≥8 permanently REJECTS the pair. Missing, malformed, partial, unknown or failed execution is indeterminate and prevents completed final selection. 60-second per-invocation timeout is an operational failure, never a silent scientific truncation. Binary/version/command/raw RNAfold input/output/metrics are independently verified.

Lazy algorithm: schedule all non-rejected candidates; evaluate every newly selected pair; remove rejected pairs and reschedule. Converge only when all scheduled pairs are known PASS. Every non-final round removes at least one distinct candidate, giving at most N+1 rounds. Empty and all-rejected populations converge to legitimate completed zero. No unevaluated candidate is called PASS.

QC is deterministic and candidate-local. At convergence the existing scheduler's optimum over the larger non-rejected population is QC-feasible. Any better QC-feasible set would have been available to that scheduler, a contradiction. This proves the existing weighted objective, not maximum cardinality. Fifteen focused test methods include 100 fixed-seed eager-QC-all and independent brute-force comparisons, ties/permutations and sequential replacement.

Cache key contains full P1/P2 sequence pair and full tool/chemistry/parameter identity including binary SHA/version/DNA/temperature/defaults/thresholds; genomic coordinates/reference IDs are excluded. Evidence-backed candidate pairs and actual unique calculations/calls are separately counted. Identical sequences across different targets legitimately share deterministic evidence.

Diagnostic QC/iteration batches use savepoints with atomic validation and idempotent replay. Final display selection and completed state commit together only at convergence. Tool failures preserve honest incomplete diagnostics with no final export. Helper replay resumes committed deterministic rounds; CLI completed replay verifies/no-ops, while incomplete CLI output requires a NEW run identity and preserves its persistent bytes.

Native export verifies selected IDs, full sequences, uniqueness and explicit scope before producing bytes. Scope=all must contain every final qualified pair. Exact bytes and order are archived in the run and checked by F6, even if a malicious manifest is rebuilt. Historical formatting remains unchanged.
