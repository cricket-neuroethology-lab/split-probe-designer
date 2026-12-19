# Changelog

This file records user-visible changes. Historical entries describe the
behavior of their release period and are not instructions for new runs.

## 2.1.0

- Migrated the SPD desktop interface from PyQt5/Qt5 to PyQt6/Qt6.
- Added persistent Light and Dark D1 interface themes for SPD and PPLD.
- Added theme-aware on-screen sequence, result, and plate visualizations while
  keeping publication export palettes stable.
- Reorganized SPD into Inputs & References, Design & Run, and Results, Export &
  History workflow stages with responsive splitters and collapsible cards.
- Reorganized the PPLD working layout without changing deterministic plate
  placement, FASTA ordering, history, or export contracts.
- Added asynchronous external-tool validation and explicit owned-process
  cancellation and shutdown handling.

Scientific algorithms, scientific defaults, candidate selection, provenance,
and output contracts remain based on the qualified 2.0.0 scientific baseline.

## 2.0.0

### User workflow

- Consolidated the GUI into `Run Setup`, `Results / Viewer`, and
  `Assets / Settings` workflows.
- Added explicit conda-environment selection and external-tool status checks.
- Added GUI registration of genome FASTA files, separate Bowtie2/BLAST index
  building, reusable sequence assets, and adaptor pairs.
- Added frozen selected-adaptor identity so structure evaluation, saved
  results, FASTA, and Plate export use the same P1/P2 oligonucleotides.
- Added sequential one-target-per-run batch execution and clearer completed,
  zero-result, failed, and incomplete result states.
- Added FASTA/SVG export plus a FASTA-to-IDT converter for deterministic XLSX,
  CSV, and TSV plate-ordering outputs.

### Scientific selection corrections

- Set the new-run target-complementary arm default to 23-27 nt per side.
- Defined BLAST screening by minimum returned-HSP identity, minimum query
  coverage, and maximum qualifying genomic loci of at least 1.
- Removed the inactive legacy HSP-limit control from new settings.
- Reject new structure-only scoring configurations: at least one Tm, Primer3,
  or repeat/complexity weight must be positive.
- Fixed Primer3 chemistry for new runs at 50 mM monovalent salt, 1.5 mM
  divalent salt, 0.6 mM dNTP, 50 nM DNA, Tm formula 1, and salt corrections 1.
- Added full-probe structure QC of the selected adaptor/spacer and binding-arm
  sequences, with rejection and weighted non-overlapping reselection until the
  selected set is stable.
- Enforced overlap-free selection on 1-based inclusive candidate intervals.

### Integrity and provenance

- Added tool, reference, parameter, candidate-decision, and export linkage for
  current runs.
- Added deterministic compressed retention of returned Bowtie2 SAM and BLAST
  TSV evidence for completed current runs.
- Added integrity verification for final run bytes and export sidecars.
- Made IDT XLSX output byte-deterministic for identical ordered inputs.

### Historical compatibility

- Preserved saved historical candidate sequence, rank, score, and export
  behavior without recalculation under current defaults.
- Preserved legacy preset loading and migration behavior while validating
  current required fields before a new run.
- Kept failed-run rows available as diagnostic evidence while labeling them
  as incomplete rather than finalized probe sets.

### Documentation

- Replaced the provisional README with a concise public-release entry point.
- Added a complete operational user manual and corrected environment and
  genomic-screening guidance.

## 1.x - Historical

Earlier source history established the initial desktop workflow and legacy
run/preset formats. Values or fields stored in those records remain historical
data and must not be read as current 2.0.0 defaults.
