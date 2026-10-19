# Plate Export

Canonical command: `split-probe-plate-export input.fasta --format csv --output HCR_Plate`.
For a checkout: `python scripts/split_probe_fasta_to_plate.py ...`.
Plate CSV uses unchanged Well Position, Sequence Name, Sequence columns, row order,
encoding, sequences and well assignments. Export Manifest: `<stem>_manifest.csv`.
Export Provenance: `<stem>.provenance.json`. Headless workflows now use stem
`plate_export`; native FASTA bytes/header contracts are unchanged.

Export Integrity Verification: `split-probe-plate-export --verify HCR_Plate.provenance.json`.
Run verification and `split-probe-headless --verify-status complete_status.json`
also require registered plate artifacts and reject corruption/missing/incomplete state.
Verification reads existing files and never renames or repairs them.

## Historical compatibility identifiers

The old `scripts/split_probe_fasta_to_idt_plate.py` and module
`split_probe_designer.export.idt_plate.cli` remain aliases to the same implementation
and accept the same flags, including verification. Old public functions/classes and
`idt_plate` module paths are retained; neutral aliases live in `export.plate_export`.
F6_IDT_EXPORT_V1 and existing_idt_plate_assignment_unchanged remain wire identifiers
so existing sidecars/revisions and RN02 registration need no migration. They are not
preferred UI terms. Completion verification reads both `idt.provenance.json` and
`plate_export.provenance.json`, and admits an older receipt package digest only
when full run verification independently qualifies and identifies that executed source.
All prior registry entries remain. Unknown digests and cross-run receipts are refused.
User-supplied output stems are preserved verbatim, including historical names.

No scientific algorithm, candidate, Tm, engine, structure, native FASTA, database
schema or publication transaction changes are part of this naming revision.
Implementation QA does not constitute independent acceptance or RC4 release.
