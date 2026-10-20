# Probe Plate Layout Designer v0.4

Independent macOS PyQt6 application for automatic paired-probe 96-well layouts.
No scientific design runtime, SPD database, vendor ordering service or manual
well editor is required. Qualification status is in the external closeout bundle;
this is not a release acceptance claim.

## Install and launch

Python 3.11 or newer is required. In a new environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install /absolute/path/probe_plate_layout_designer-0.4.0-py3-none-any.whl
.venv/bin/probe-plate-layout-designer
```

This installs PyQt6 and openpyxl as normal declared dependencies. A source
installation also works with `.venv/bin/python -m pip install .`.
A macOS launcher can be created without altering existing applications:

```sh
.venv/bin/python scripts/create_macos_app.py --python /absolute/path/.venv/bin/python --destination '/absolute/path/Probe Plate Layout Designer.app'
```

The launcher references that interpreter: keep its environment installed at the
same path. It is not a signed/notarized standalone binary. Do not copy a launcher
alone to a machine without its installed environment. The export-history database
is stored at `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`
unless `PPLD_HISTORY_DB` explicitly selects another path.

## Input

Import one or more UTF-8 FASTAs via the native multiselect picker or file URL
drop. Headers must have an explicit target label, a unique candidate= identity
within each file and final P1/P2. Each candidate must have exactly one of each
arm, with consistent metadata. Complete P2-first pairs and interleaved arms within a gene are supported.
New placement assignments and export rows preserve exact FASTA record order.
Pair identities validate completeness and reserve the existing role-specific
paired coordinates; they do not normalize record emission to P1 then P2.
Cross-gene interleaved arms are explicitly rejected for new layouts.
Same-gene interleave and complete P2-first pairs remain valid. Target labels are not inferred
species or genes. Only nonempty A/C/G/T sequences are accepted; case and complete
original headers are preserved. Multiline sequence bodies concatenate without
case conversion. Whitespace/ambiguity/modification syntax is rejected explicitly.

The same physical file (including aliases/hard links) cannot be imported twice.
Equal contents at a different path produce a warning; any resulting output-name
collision blocks export until explicitly resolved in per-FASTA naming. Inputs
are immutable snapshots. Changed, replaced or unavailable files require Remove
and explicit re-import. Modification metadata changes are conservatively stale,
even when the bytes are restored to their previous value.

Legacy literal percent tokens are preserved. R5 percent decoding is selected
only by an adjacent `.fa.provenance.json` (or matching extension) with the exact
export_sha256 and R5_FIX2_PERCENT_HEADER_V1. This provides evidence binding,
not scientific authenticity. Missing/ambiguous identity fields are rejected.

## Layout and naming

Horizontal: P1/P2 in paired rows AB/CD/EF/GH, 12 pairs per block. Vertical:
P1/P2 in paired columns 1/2 through 11/12, eight pairs per block. Both allow 48
pairs per plate. Target-separated starts fresh blocks at each ordered target
run and source boundary, preserving A,B,A as three runs. Continuous shares partial
blocks. Disallow preflights the entire FASTA including padding; oversize files
are rejected. Per-FASTA spanning can override the global setting. No backfill.

Drag a file row to reorder and recompute immediately. The responsive viewer draws
all 96 wells as circles, marks occupied wells as P1/P2 with 1/2, assigns stable
source-scoped target colors and outlines each actual contiguous target portion.
Select a file to highlight only that SourceInstance across plates. Hover an
occupied well to emphasize its pair and show the complete synthesized sequence;
click to pin the same summary. Empty-well hover reports Empty. The viewer and
sequence detail are read-only. No manual well movement exists.

Original Name mode is the default. Global and per-FASTA naming dialogs also
support the six audited SPD metadata toggles, normalized target name and prefix;
P1/P2 is always mandatory. Regeneration omits unavailable fields. Output names
are separate from original names, support Unicode and have no silent sanitizer
or truncation. Empty/control-containing/colliding final names block export.
Naming changes do not move wells. Legacy prefixes containing | are rejected;
the source's explicit R5 profile supports escaped reserved characters.

## Export and verification

Choose CSV, TSV, XLSX or all three, then a parent and NEW export directory.
Existing outputs are never overwritten. CSV/TSV produce one file per plate;
XLSX contains plate-specific data sheets, 8x12 layout sheets, Name Mapping and
Metadata. Standard columns are exactly Plate, Well, Name, Sequence. XLSX's
32767-character cell limit is enforced by rejection; CSV/TSV preserve longer
names. XLSX free-text names are stored as strings, never formulas. CSV/TSV
contain raw text: use the application's XLSX export when opening in a spreadsheet
program to retain explicit string typing.

Each export includes manifest.json with source hashes/identities, effective
settings, ordered record mapping and output hashes. Semantic readback validates
all data rows, plate views and mappings against the current trusted plan, not
only hashes. Resealing a corrupted manifest is insufficient. These are integrity
checks, not digital signatures or third-party authenticity guarantees.

## Saved layouts and export history

Save Layout records a complete immutable snapshot without writing CSV, TSV, or
XLSX and without creating an Export Event. Repeated identical saves reuse the
active snapshot. The History tab separates saved Layouts from verified Exports.
A saved layout opens read-only from stored assignments, can be exported again
without placement recomputation, or copied to an unsaved working layout with
Edit as New. Saving a changed copy creates a self-contained child snapshot and
retains the parent byte-for-byte.

Normal History Delete is reversible soft deletion. Storage Management lists
deleted items, restores them, reports active/deleted counts and SQLite page
metrics, and provides restricted permanent deletion. Permanent deletion accepts
only already soft-deleted isolated records and rejects layouts with child or
export dependencies. It never deletes export directories or backup files.
Compact Database requires and retains a verified backup before VACUUM.

## Immutable export events

A history entry becomes visible only after its export files pass semantic
readback and the SQLite completion transaction commits. The database stores the
complete source bytes, headers, case-preserved sequences, pair identities,
naming and placement settings, and ordered well assignments. History viewing
and re-export do not read the original FASTA paths and never rerun placement. A
re-export is a new export event linked to the same immutable layout snapshot.

Each history-managed publication also contains a private event-ownership marker.
SQLite records the expected marker and artifact inventory before the staging
directory is published. Startup recovery completes an interrupted event only
when the event ID, immutable layout hash, canonical destination, filesystem
identity, reservation nonce, manifest, artifact hashes, and semantic readback
all agree. An occupied or reserved destination is rejected before a recoverable
event is created.

The History tab searches completed entries by UTC date/time, target label, and
FASTA filename. It opens the saved circular plate read-only with source
highlighting and hover details. Backup uses SQLite's online Backup API and
validates `integrity_check` and schema version before publishing a new file.

At startup, an existing history database is admitted read-only from a disposable
copy before recovery runs. Admission verifies schema version 2, integrity,
foreign-key relationships, mandatory tables and columns, constraints, indexes,
and immutability triggers. An existing empty, partial, corrupt, unsupported, or
unreadable database is never initialized or repaired. The GUI keeps history and
history-backed export disabled and displays the database path and rejection
reason; the original database and its WAL/SHM files are left unchanged.

Valid schema-v1 databases migrate transactionally to schema v2 only after
admission, scientific snapshot validation, and creation of a verified retained
backup. Malformed, corrupt, unsupported, ambiguous, or read-only migration
targets fail closed without silent repair.

Manual database-file restore remains an operator action. Quit all application instances, retain a verified
safety backup from the History tab, validate the candidate in a copy selected by
`PPLD_HISTORY_DB` (complete admitted schema version 2), and only
then replace the closed active database under operator control. Never raw-copy
an open WAL database or activate a candidate without the safety backup.

Snapshot and artifact hashes detect accidental or partial changes. They are not
signatures: an attacker able to rewrite the database, normalized index rows,
exports, manifests, and all hashes can create self-consistent forged evidence.
Keep a verified backup or manifest hash outside that trust boundary.

## Development

`PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m unittest discover -v`

Tests use temporary directories. Architecture, adaptation provenance and exact
contract interpretation are in docs/. No SPD source was modified.

## Current specification and history contracts

The owner-approved specification is docs/FUNCTIONAL_SPECIFICATION.md; the
manual is docs/user_manual.md. Manual Save Layout is supported. It records an
EXPLICIT immutable layout without a successful export. EXPORT_SUCCESS_HISTORY
means a distinct COMPLETED / VERIFIED export event, never just a saved layout.
The existing database schema remains v2. New snapshots bind the input-order
algorithm using the existing algorithm_version field; legacy V1 snapshots keep
their original assignments, export row order and receipts without recomputation.
Use Edit as New for a fresh current-order layout. See
docs/HISTORY_AND_ORDER_COMPATIBILITY.md for the compatibility boundary.

Continuous traverses complete gene blocks in input order and starts the next
block at the next unused pair slot. It never interleaves blocks or searches
earlier plates for free slots. Different blocks can share a plate. Existing
Target-separated padding and Spanning rules are retained. Well coordinates
still retain the original P1/P2 paired-row/column geometry; export rows are not
sorted by those coordinates. Global and per-FASTA naming remain independent
from placement. No sequence, adaptor or initiator transformation is performed.
