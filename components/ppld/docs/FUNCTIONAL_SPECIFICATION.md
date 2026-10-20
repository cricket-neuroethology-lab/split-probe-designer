# PPLD v0.4.0 — owner-approved specification, 2026-10-18

This revision supersedes the prior prohibition of manual Save Layout and the
prior role-normalized record-order description. Historical reports stay sealed.

## Layout and sequence identity

Automatic placement only; no manual well editing. Preserve FASTA input order,
source order and immutable record ordinals. Do not sort by role, identifier,
gene/species, sequence, filename or rank. A complete P2-first pair remains valid
and its assignment and export rows remain P2-first. Pair recognition validates
exactly one P1/P2 identity and consistent target/metadata; duplicate, incomplete,
malformed, non-ACGT or naming-invalid inputs remain refused. Sequences and names
are preserved exactly unless the user explicitly selects a naming override.
No reverse complement, adaptor substitution or initiator modification occurs.

Existing orientation rules are retained: Horizontal uses P1/P2 paired rows
AB/CD/EF/GH; Vertical uses paired columns1/2…11/12. A P2-first record therefore
appears first in the assignment/export sequence while keeping its P2 well.
The existing ordinal is reused; no second record ordinal is added.

## Gene blocks and Continuous

A gene is the explicit target label, not a biological inference. Contiguous gene
runs and separate FASTA source instances remain distinct. Same labels in two
FASTAs are never merged. Continuous finishes a gene block before the next and
uses the next unused pair slot; blocks may share one plate. No global gene
sorting, round-robin mixing, return to an earlier block or free-slot backfill.
Target-separated retains its row/column block padding. Spanning Allow/Disallow
and whole-source capacity checks remain unchanged, including48pair slots per
96-well plate. No384-well support is introduced.

Within-gene interleaved arms use pair identity only to reserve their existing
coordinates; assignment and per-plate export sequences follow record ordinals.
Later arms of the same already-reserved pair do not allocate a new earlier slot.
Input-order mapping is authoritative in the manifest; each plate file contains
that plate's filtered subsequence. Cross-gene arm interleave (A_P1,B_P1,A_P2,B_P2) is explicitly rejected
for new layouts, as approved by the owner. Complete repeated A,B,A gene blocks
remain valid; same-gene interleaved pairs remain valid. Legacy V1 history keeps
its old interpretation and is not retroactively invalidated.

## Manual and export histories

MANUAL_LAYOUT_SAVE is supported through Save Layout. It stores an immutable
layout with existing origin=EXPLICIT, visible/saved timestamp and SAVE audit;
it creates no successful export event. EXPORT_SUCCESS_HISTORY is a distinct
export event in COMPLETED state with VERIFIED status, actual assignments,
input/naming/settings provenance, manifest and artifact hashes. Filesystem
publication plus semantic readback plus DB completion are required for success.
A failed or interrupted export must never be shown as successfully completed.
Hidden EXPORT layouts/PREPARING recovery records are not manual saved layouts.
No new DB fields or schema migration are introduced.

History read-only reopen preserves stored assignments. Re-export creates a new
owned event without altering earlier receipts. Edit as New computes a new
current-order working layout; it never edits the old snapshot. Normal Delete is
soft delete; permanent deletion is available in History Storage Management only,
after soft deletion, confirmation and dependency checks. External exports and
backups are never automatically deleted.

## Export, naming and support scope

Plate CSV/TSV/XLSX data fields are Plate,Well,Name,Sequence. Current data rows
follow assignment order per plate; Name Mapping and JSON mapping keep the full
input-order identity. Unicode names, global/per-FASTA naming, multi-source input
and multiple plates remain supported with existing collision/control checks.
Legacy history uses its original algorithm/export semantics to verify old
receipts. Unknown algorithms and corrupt mappings are refused.

SPD QA32 source, conventions and scientific Methods are unchanged. PPLD is an
independent app in the proposed unified product; no unified installer, release
promotion or expanded platform qualification is granted by this specification.
