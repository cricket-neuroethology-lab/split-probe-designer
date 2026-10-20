# Split Probe Designer 2.1.0 — Integrated User Manual

## Chapter 1. Introduction

Split Probe Designer (SPD) designs pairs of target-binding DNA arms for split-initiator HCR probes. It imports target FASTA, generates candidates, applies Tm, GC, specificity, and structure checks, then selects non-overlapping final pairs. Probe Plate Layout Designer (PPLD) is a separate companion application: it imports exported probe FASTA, validates complete P1/P2 pairs, preserves input record order, and assigns the sequences automatically to 96-well plates.

A typical workflow is target FASTA → SPD design → review selected pairs → SPD FASTA export → PPLD import → automatic layout → Plate CSV/TSV/XLSX export. SPD also has a command-line Plate Export workflow. Typical outputs are probe FASTA, export provenance, plate files, an Export Manifest, saved design results, and saved PPLD layout snapshots.

## Chapter 2. Installation and First Launch

The tested native target is Apple Silicon macOS with Python 3.11. Python 3.10 and 3.11 are accepted by package metadata. Ubuntu uses the Python/Conda installation described in [INSTALLATION.md](INSTALLATION.md); it is supported as a package workflow but has not received the same native-GUI qualification as macOS.

On macOS, open **Split Probe Designer.app** or **Probe Plate Layout Designer.app** from the supplied application ZIP. The applications are ad-hoc signed for bundle integrity, but not Developer ID signed or notarized, so macOS may require the normal user confirmation for software from an unidentified developer. Do not disable macOS security controls. Python installations use the separately supplied SPD and PPLD wheels and expose `split-probe-designer` and `probe-plate-layout-designer`.

## Chapter 3. Initial Setup

### 3.1 External Tools

Open **Assets / Settings** and find **External Tools / Environment**. SPD needs the configured tools for specificity and structure checks. Select **Conda Environment** to resolve tools from a named environment, or **External Tool Paths** to provide individual executables. For Conda mode, review **Conda Executable**, **Conda Environment Name**, and optional **Env Python Path (optional)**. Click **Auto Detect** where appropriate, then **Test All**. The **Conda Environment Tool Resolution** table shows Tool, Version, Status, and Executable Path. Drag header boundaries to resize all columns. Click **Save** only after the required tools show a usable status.

External-tool profiles and user-adjusted table widths persist across restarts. The active profile is an application setting. Tool availability still needs re-testing after changing an environment or executable.

### 3.2 Adapter Sequences

In **Assets / Settings**, open **3. Sequence Assets / Adaptor Pairs**. On **Sequence Assets**, use **Import FASTA** to register sequence assets and **Refresh** to reload the list. Review the asset kind (5' adaptor, 3' adaptor, Initiator, Other, or Unknown). On **Adaptor Pairs**, click **New Pair**, enter the pair name, choose distinct **5' adaptor** and **3' adaptor** assets, then click **Save / Update Pair**. To edit an existing pair, select its row, review the populated fields, change only the intended values, and click **Save / Update Pair**. Confirm that the intended pair is enabled and selected before a new design.

SPD validates canonical DNA, correct sides, and the required terminal lowercase two-nucleotide spacer for new adaptor captures. Registration checks format and identity, not experimental suitability. Registered assets and adaptor pairs persist. The adaptor pair captured for a run is part of that design; changing the current selection does not rewrite an old result.

### 3.3 Setup Verification

Before designing, confirm:

- the correct external-tool profile is selected, **Test All** has completed, and required statuses are ready;
- target reference FASTA and Bowtie2/BLASTN indexes refer to the intended reference;
- an enabled, correctly oriented adaptor pair is selected;
- the target FASTA is valid and non-sensitive;
- per-design lengths, Tm, GC, specificity, and structure settings are reviewed.

Tool profiles, registered assets, adaptor pairs, table widths, and history persist as application data. Loaded target sequences and design parameters are per-design settings captured when a run starts.

## Chapter 4. Designing HCR Probes

On **Run Setup**, choose **Load FASTA...** or **Paste Sequence...**. Use **Design Parameters...** to review the implemented settings. Fixed-length design uses equal minimum and maximum arm lengths. Variable-length design uses distinct minimum and maximum values; left and right arm lengths are enumerated independently. The RC4 defaults are 23–27 nt per arm, 2-nt gap, and 1-nt step.

Review minimum, preferred, and maximum Tm; GC limits; specificity options; references; and secondary-structure mode. Standard chemistry values are displayed read-only. They are fixed in this release. Bowtie2 and BLASTN perform reference-dependent specificity screening. Choose ViennaRNA, RNAstructure, or explicit none only according to your validated workflow.

Click **Run Design**. Progress and messages appear in the window. During an active job the stop control appears as **Stop Run** or **Stop Batch**. Stopping preserves the distinction between completed, failed, and cancelled work; do not treat partial output as a completed design.

## Chapter 5. Reviewing Design Results

Open **Results / Viewer** after completion. The results table and viewer show candidate identity, target position, arm sequences, Tm and scoring information. Final selected probe pairs are the non-overlapping set chosen after all enabled gates; preliminary candidates are not equivalent to final pairs. Check the design summary and exported scope before ordering.

A zero-result design means no pair survived the active constraints and available evidence. Confirm input validity, reference/tool readiness, logs, Tm and GC bounds, specificity results, structure mode, and target length. Do not loosen constraints without understanding their scientific effect.

## Chapter 6. Exporting Probe Sequences

Use **Export** from the results workflow. Choose **All displayed** or **Checked only**, then select **FASTA** or **SVG** as offered. Review header options and destination, then click **Export**. The exporter refuses unsafe output collisions and writes provenance sidecars where required. Recalculate file hashes or use the supplied verification command before transferring sequences.

For vendor-neutral plate files, use `split-probe-plate-export`. CSV/TSV create numbered plate files, XLSX creates a workbook, and all modes create an **Export Manifest** plus **Export Provenance**. A dry run previews the plan without writing outputs. Keep sidecars with the exported files.

## Chapter 7. Probe Plate Layout Designer

PPLD 0.4.0 is bundled with the v2.1.0 release while remaining a separate application. Open **Probe Plate Layout Designer.app** on macOS or run `probe-plate-layout-designer` after installing the supplied PPLD wheel. The main window is **Probe Plate Layout Designer**, with **Working Layout** and **History** tabs.

On **Working Layout**, click **Import FASTA…**. Files must be UTF-8 FASTA whose headers identify a target/candidate and P1 or P2 arm. Each pair must contain exactly one P1 and one P2; incomplete pairs are rejected. Multiple FASTA files and multiple genes are supported. Same-gene arm interleave and P2-first records are accepted. Interleaving arms across different genes is rejected because it would break gene-block placement. Record order is preserved; PPLD does not sort records by the P1/P2 suffix.

Use **Global naming…** or **Selected FASTA naming…** for species/gene naming where needed. Choose **Horizontal** or **Vertical** orientation, **Target-separated** or **Continuous** allocation, and **Allow** or **Disallow** spanning. Click **Validate** and inspect the automatic preview. PPLD assigns up to 48 complete pairs per 96-well plate and creates additional plates as needed. It does not support manual well placement or drag-and-drop editing.

Click **Save Layout** to create a saved snapshot. Use **Export…** for `CSV + TSV + XLSX`, `CSV`, `TSV`, or `XLSX`. Saving and exporting are separate operations.

On **History**, **Layouts (saved snapshots)** can be opened with **Open read-only** or copied with **Edit as New**. **Exports (verified events)** supports **Re-export…** and **Verify export**. **Delete…** is a soft deletion; use **Storage Management…** to **Restore**, **Permanently Delete…**, or **Compact Database…**. **Backup history…** creates a history backup.

## Chapter 8. Headless Operation and Automation

Use headless operation for repeated designs after configuring and checking the same resources in the GUI.

### Export the current configuration

In **Run Setup**, choose the Adaptor Pair and Genome Resource, review **Design Parameters...**, and ensure the external tools are configured. In **Run Configuration**, select **CLI Batch Design → Export Settings...**. The action is available before the first run and does not start a run or change profiles, adaptors, history, or defaults. If required information is missing, SPD names the field that must be completed.

The saved `spd_config.json` contains the effective design parameters, adaptor sequences, reference/index locations, and external-tool locations. It does not contain target sequences, run identifiers, timestamps, result hashes, or qualification records.

You may create an editable starting file from the command line:

```sh
split-probe-headless init --output spd_config.json
```

The template contains approved portable defaults. Complete the blank resource, adaptor, and tool fields before running it.

### Run one or more FASTA files

```sh
split-probe-headless design   --config spd_config.json   --fasta targets.fa   --output results/
```

For several files:

```sh
split-probe-headless design   --config spd_config.json   --fasta gene1.fa gene2.fa gene3.fa   --output results/
```

All FASTA records are processed sequentially in file and record order. Every record receives a separate output directory, even when filenames or record identifiers repeat. Existing output directories are refused rather than overwritten.

Read `batch_summary.json` for each input file, original record identifier, execution identity, status, selected-pair count, output location, and error. Individual results are written below the output directory. They are not automatically registered in the GUI SQLite history. A record failure is retained while safe later records continue; the overall command returns nonzero. Configuration errors stop the batch before any scientific job begins.

The same JSON format is used on macOS and Ubuntu, but absolute reference, index, database, and executable paths may need editing after transfer. SPD hashes the resolved files when it creates its internal execution request. The user configuration is editable scientific setup; the internal request also contains generated run integrity and provenance data and should not be hand-authored.

The legacy `--request/--workspace/--attempt-id` interface remains available for compatibility. The GUI and `design` command both feed the same existing scientific request validator and engine. No stable Python API, scheduler, parallel execution, automatic reference download, or index builder is provided.

See [Headless Quick Start](HEADLESS_QUICK_START.md) and [Headless Interface Audit](HEADLESS_INTERFACE_AUDIT.md).

## Chapter 9. Saved Results and History

### SPD

Click **Saved Results...** to browse prior designs. Use **Target search:** to filter, select entries, and reopen results. **Check all** and **Clear checks** manage selection. **Set Run ID** and **Append Targets** support the implemented multi-target workflow. **Design Parameters...** shows captured settings. Re-exporting creates a new destination and new sidecars; it does not repair an old missing export. **Delete checked** removes the selected saved results. SPD deletion is not documented as PPLD-style soft deletion.

### PPLD

**Save Layout** stores a snapshot independently from export. The **History** tab distinguishes saved layouts from verified export events. Open snapshots read-only or use **Edit as New**. Delete moves supported items into managed deleted storage; permanent deletion is available only through **Storage Management…**.

## Chapter 10. Troubleshooting

For detailed remedies, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md). Common checks are: verify the selected Conda executable and environment; correct stale manual paths; rerun **Test All** after a profile change; confirm that application data is writable if settings do not return; validate UTF-8 FASTA and headers; inspect active constraints when no pair survives; allow long external searches to finish or stop them through the GUI; choose a fresh export destination; and correct incomplete or cross-gene-interleaved PPLD pairs before import.

## Appendix A. Scientific Design Parameters

Arm length, gap, step, Tm bounds, GC bounds, specificity thresholds, reference/index identity, structure mode, and selected adaptor sequences affect results. The standard Primer3 chemistry display is fixed at 50 mM monovalent salt, 1.5 mM divalent salt, 0.6 mM dNTP, 50 nM DNA, with method enums 1/1. Structure calculations and specificity searches are predictive. Record tool versions and effective settings with each experiment.

## Appendix B. Input and Output File Formats

SPD accepts target FASTA and registered sequence-asset FASTA. It outputs selected-probe FASTA, optional SVG, saved-result records, and provenance. Plate Export produces Plate CSV/TSV/XLSX, an Export Manifest, and Export Provenance. PPLD accepts UTF-8 probe FASTA with complete P1/P2 identity in headers and exports CSV/TSV/XLSX plus history records. Nucleotide case is preserved where the format permits it.

## Appendix C. External Tool Requirements

The prepared environment uses Bowtie2, BLASTN, Primer3/primer3-py, and a supported structure tool. ViennaRNA provides `RNAfold`; RNAstructure uses `Fold` and `efn2` with compatible data tables. The package does not install all external scientific executables. Configure them in **External Tools / Environment**, verify versions with **Test All**, and retain the versions and reference identities used for each run.
