# Split Probe Designer 2.1.0 Release Notes

Release date: 2026-10-20.

This preparation promotes the scientific implementation qualified in v2.0.0-rc4 without changing probe generation, thermodynamics, specificity screening, structure screening, selection, scientific defaults, or exported sequences.

## User-facing changes

- Rewritten README, integrated SPD/PPLD user manual, installation guide, and troubleshooting guide.
- Consistent 2.1.0 package and macOS bundle metadata.
- Added the `split-probe-designer` GUI console entry point so a wheel installation can start the existing GUI directly. This is a packaging exposure change; the GUI implementation and scientific calculations are unchanged.
- Preserved the `split-probe-headless` and `split-probe-plate-export` commands.
- Added **CLI Batch Design → Export Settings...** and the shared `SPD_USER_CONFIG_V1` format.
- Added `split-probe-headless init --output spd_config.json`.
- Added sequential `split-probe-headless design --config ... --fasta ... --output ...` operation for one or more FASTA files and multiple records, with collision-safe record outputs and `batch_summary.json`.
- Preserved the legacy identity-bound headless request interface.

## Bundled companion application

Probe Plate Layout Designer 0.4.0 is bundled in the v2.1.0 GitHub release as an independent Python package and separate macOS application. Its approved record-order-preserving 96-well placement, multi-plate layouts, multi-FASTA input, manual layout saves, layout/export history, soft deletion/storage management, and Plate CSV export are preserved. SPD and PPLD retain independent GUIs and data stores.

## Platform and scientific limitations

Apple Silicon macOS with Python 3.11 remains the strongest validated platform. The macOS app is ad-hoc signed for bundle integrity, but not Developer ID signed or notarized. Ubuntu uses the package/Conda workflow and has less native GUI coverage. Search and structure results depend on references, indexes, tool versions, and parameters and are computational predictions rather than experimental validation.

