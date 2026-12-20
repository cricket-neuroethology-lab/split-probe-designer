# Probe Plate Layout Designer 0.4.0 — User Manual

## Installation

PPLD v0.4.0 is included with the Split Probe Designer v2.1.0 source distribution as a separate companion application. Follow the top-level `docs/INSTALLATION.md`, then open **Probe Plate Layout Designer.app**. PPLD and SPD both use PyQt6 but retain separate environments and release lifecycles.

For advanced manual package installation, PPLD requires Python 3.11 or newer, PyQt6 6.6 or newer and below 7, and openpyxl 3.1 or newer. Install `probe_plate_layout_designer-0.4.0-py3-none-any.whl` in its own environment and run `probe-plate-layout-designer`.

Use the capsule switch at the right side of the main tab row to change the
interface. The white knob on the left indicates Light mode and the black knob
on the right indicates Dark mode. **View > Theme > Light** and **Dark** provide
the same commands. Theme changes do not change plate assignments or export
colours. The Working Layout tab uses
collapsible **Input and layout settings** and **Plate preview** cards. Their
expanded state and the selected theme persist; collapsing a card does not
modify imported FASTA order, naming, spanning, or placement settings.

## Import and automatic placement

Choose **Import FASTA...** and select one or more UTF-8 FASTA files. Each probe pair must contain exactly one P1 and one P2 record with consistent identity fields. Sequences must be nonempty A/C/G/T text. Case and complete original headers are preserved.

P2-first pairs and arm interleave within one gene are accepted. Arm interleave across different genes is refused. A complete later block for a gene that appeared earlier is accepted. New placements and export rows preserve FASTA record order; they are not sorted by the P1/P2 suffix.

Choose Horizontal or Vertical orientation, Target-separated or Continuous allocation, and the spanning rule. Horizontal and Vertical layouts each hold up to 48 pairs on a 96-well plate. Additional plates are created when needed. PPLD does not backfill earlier blocks and does not support manual well movement.

Choose **Validate** and inspect every plate. Hover or select occupied wells to review the paired records and complete sequence.

## Naming

Original Name is the default. **Global naming...** and **Selected FASTA naming...** apply explicit naming changes without moving wells. P1/P2 remains mandatory. Empty names, control characters, and collisions are refused. Unicode is preserved.

## Save Layout and export

Choose **Save Layout** to record the current layout as an immutable snapshot. Saving does not write plate files and does not create a completed export event.

Choose **Export...** and select CSV, TSV, XLSX, or all three. Select a new output directory. Existing outputs are never overwritten. CSV and TSV create one file per plate. XLSX contains plate data, layout sheets, Name Mapping, and Metadata. Standard data columns are Plate, Well, Name, and Sequence. Every export includes a manifest with source identities, settings, record mapping, and output hashes.

## History

The **History** tab separates saved Layouts from verified Exports. **Open read-only** displays stored assignments without running placement again. **Edit as New** creates an unsaved working copy. Exporting from history creates a new export event and preserves the earlier receipt.

**Delete...** is reversible soft deletion. Use **Storage Management...** to restore entries or permanently delete eligible items. Permanent deletion is limited to already-deleted records without dependent layouts or exports. It never deletes external export directories or backup files. **Compact Database...** retains a verified backup before compacting.

The default database is `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`. Advanced isolated runs may set `PPLD_HISTORY_DB` to another absolute path. Quit all PPLD instances before manual database handling. Do not raw-copy an open SQLite database without its WAL/SHM state.

## Older history

Older saved layouts retain their original well assignments and export order. Opening or exporting them does not apply the current placement rules. Use **Edit as New** when a fresh placement is required; the original snapshot remains unchanged.

## Integrity and limitations

Output and history hashes detect accidental or partial changes; they are not digital signatures. Keep a verified backup or manifest hash outside the active database. PPLD changes layout and naming only. It does not modify probe sequences, adaptors, initiators, or SPD scientific design settings.
