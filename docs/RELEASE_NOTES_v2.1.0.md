# Split Probe Designer 2.1.0 Release Notes

Release date: 2026-10-20.

Split Probe Designer 2.1.0 is distributed with Probe Plate Layout Designer 0.4.0. The Apple Silicon macOS installer creates two separate applications, two isolated Conda environments, and independent data stores.

## Highlights

- Unified macOS installer ZIP for SPD and PPLD.
- SPD GUI entry point and headless batch design with integrated vendor-neutral Plate CSV output.
- GUI export of the current effective design settings to `spd_config.json`.
- Sequential headless processing of one or more FASTA files with per-record outputs and `batch_summary.json`.
- PPLD record-order-preserving 96-well placement, multiple plates, multiple FASTA files, Save Layout, layout and export history, soft deletion, storage management, and Plate CSV/TSV/XLSX export.
- Resizable Conda tool-resolution table columns and persisted display widths.
- Updated installation, integrated user, PPLD, headless, and troubleshooting documentation.
- Documented terminal lowercase adaptor spacers, manual Kind assignment after FASTA import, RNAstructure 6.6 external setup, and complete macOS/Ubuntu headless workflows.

## Installation

On an Apple Silicon Mac running macOS 14 or newer, install Anaconda or Miniconda and Xcode Command Line Tools, then download and verify `Split_Probe_Designer_v2.1.0_unified_installer_macOS_arm64.zip`. Extract it, double-click **Install Split Probe Designer.command**, wait for `READY`, and open both applications from `~/Applications/Split Probe Designer 2.1.0/Applications`.

The applications are ad-hoc signed, not Developer ID signed, and not notarized. The installer does not support Intel Macs. No unified Ubuntu, Windows, or other Linux installer is supplied. Python 3.10 is declared by SPD package metadata but was not tested for this release.

## Scientific scope

This release does not change probe generation, thermodynamics, specificity screening, structure screening, selection, scientific defaults, or exported probe sequences. Results remain dependent on the selected references, indexes, tool versions, parameters, and experimental validation.
