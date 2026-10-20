# Changelog

## 2.1.0 — 2026-10-20 (stable)

- Bundle Split Probe Designer 2.1.0 and Probe Plate Layout Designer 0.4.0 in one Apple Silicon macOS installer while preserving separate applications, environments, and data stores.
- Add the installer-managed `split-probe-designer` and `split-probe-headless` commands; Plate CSV remains integrated into headless design and the standalone public plate-export command is retired.
- Add GUI export of `spd_config.json` and sequential headless batch design for one or more FASTA files.
- Preserve approved SPD scientific behavior and PPLD record-order placement, Save Layout, history, storage management, and Plate CSV/TSV/XLSX export.
- Align README, installation, integrated manual, PPLD manual, troubleshooting, headless instructions, and release notes with the shipped unified installer.


## 2.0.0-rc3 — 2026-10-19 prerelease

This prerelease integrates the qualified 90-file scientific package digest `ab1f1242794ea3d6fb3c27630b6a9acf9364e9aa50bc126e1cb02df71936c929` and the owner-approved macOS GUI refinements.

- Preserve the GEN29 exceptional-finalization SQLite close correction and existing Strict RN02/public receipt contracts.
- Replace new-capture A161-only identity binding with a registered DNA terminal-spacer contract. Bind selected pair, distinct oriented assets, sequences, metadata and live records; preserve exact legacy V1/V2 A161 semantics. Full-oligonucleotide QC and reselection remain unchanged.
- Add focused registry compatibility tests. Owner-provided S23/S45/S41/S73/S72 plus A161 are covered by registration/propagation unit fixtures; actual native structural qualification remains pending. Synthetic fixtures are separately labelled and are not biological qualification.
- Correct scientific documentation: current Tm61.5/64.0/66.5 defaults, Bowtie2 -k2 and tile gate, exact eight-term Primer3 TH aggregation and150 scaling reference, FASTA penalty versus rank, genomic junction caveat and boundary precision limits.
- Keep existing fixed-length capability; owner manuscript full-set evaluation uses variable length only, with no new symmetric-only UI.
- Add a relocatable `--bundle-source` mode to the existing macOS installer while preserving the thin developer-launcher mode and default Conda environment.
- Keep Portable Snapshot Tier B/C outside supported2.0.0 scope; Ubuntu manuscript production is deferred. Preserve historical evidence and strict comparison failures.

Earlier historical records remain in their original evidence roots and are not rewritten by this changelog.

## Fixed-contract chemistry GUI correction (included in rc3)

- Show the six unchanged chemistry settings read-only with units and origin.
- Supply only missing legacy standard fields in GUI memory; capture insertion metadata in the existing effective snapshot.
- Preserve and visibly refuse unsupported saved custom/malformed chemistry rather than silently overwriting it.
- Keep Tm edits, CLI semantics, scientific rules and old identities unchanged. No advanced/custom parameter domain added.
