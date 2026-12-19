# SPD + PPLD integration requirements — current owner decisions

Product: Split Probe Designer v2.0.0 with independent SPD and PPLD apps.
Both must eventually be installed/distributed together. Separate environments
and separate GUIs are allowed; no unified installer is implemented here.
Scientific manuscript and Supplementary Methods remain SPD-only.

PPLD manual Save Layout is supported; the prior export-only-history prohibition
is obsolete. Keep MANUAL_LAYOUT_SAVE separate from EXPORT_SUCCESS_HISTORY using
the existing schema. Current placement/export rows preserve immutable FASTA
record order, including P2-first. Pair validation remains strict. Continuous is
sequential within gene blocks, not global interleaving/backfill. Source order,
Unicode naming, global/per-FASTA overrides, multi-plate support and automatic
placement remain. Cross-gene arm interleave is explicitly refused for new layouts, per the owner decision.

QA32 native FASTA with explicit target/candidate/P1-P2 and matching sidecar is
the interchange contract. PPLD preserves sequence case and full oligos; it adds
no initiators/adaptors and performs no scientific design or biological pairing
validation. Optional SPD exports lacking required identity fields are refused,
not repaired. Retain the percent-header profile and original receipts.

SPD QA32 digest f1db9bcdb88f7b4870e93e29f8dccc58ad4a5772d4a6005216577526712830b8
is unchanged. Tier B/C exclusion, deferred Ubuntu manuscript analyses, fixed
chemistry and historical preservation disclosures remain. This candidate must
pass actual independent review before unified-release use. No publication,
commit/tag/push, real-history migration or release promotion is authorized.
