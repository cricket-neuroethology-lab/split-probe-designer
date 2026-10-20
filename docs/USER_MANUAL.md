# Split Probe Designer 2.1.0 — Integrated User Manual

## Chapter 1. Introduction

Split Probe Designer (SPD) designs paired target-binding DNA arms for split-initiator HCR probes. Probe Plate Layout Designer (PPLD) 0.4.0 is a separate companion application for arranging exported P1/P2 pairs on 96-well plates. The normal workflow is target FASTA → SPD design → review → FASTA export → PPLD import → layout → Plate CSV/TSV/XLSX export.

## Chapter 2. Installation and first launch

On an Apple Silicon Mac running macOS 14 or newer, install Anaconda or Miniconda and Xcode Command Line Tools first. Download and verify `Split_Probe_Designer_v2.1.0_unified_installer_macOS_arm64.zip`, extract it, and double-click **Install Split Probe Designer.command**. Wait for `READY`, then open both applications from `~/Applications/Split Probe Designer 2.1.0/Applications`.

The installer creates separate SPD and PPLD environments. It does not change existing environments and needs no administrator rights. The applications are ad-hoc signed, not Developer ID signed, and not notarized. See [INSTALLATION.md](INSTALLATION.md) for requirements, Conda discovery, recovery, and advanced wheel installation.

## Chapter 3. Initial setup

### 3.1 External tools

Open **Assets / Settings → External Tools / Environment**. The installer-managed profile pre-fills bundled tools on a new profile. Click **Test All**, review Tool, Version, Status, and Executable Path, then click **Save**. All four table columns can be resized by dragging their header boundaries.

RNAstructure is optional and is not bundled. SPD accepts RNAstructure 6.6 only. It needs `Fold`, `efn2`, and `bifold` where pairwise evaluation is used, plus the DNA parameter tables. RNAstructure **Test All** checks path existence only; it does not confirm version, executable permission, or `DATAPATH`. Follow [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md) before selecting RNAstructure as the Structure QC engine.

### 3.2 Genome resources

In **Assets / Settings → 2. Genome Assets**, enter a **Genome ID** and **Display Name**, choose the intended **Genome FASTA**, and click **Register / Update Genome**. Build both required indexes with **Build Bowtie2 Index** and **Build BLAST DB**. Confirm that the resource is enabled with **Toggle Enable**, then choose it as **Genome Resource** on Run Setup. Use **Delete Selected** only when you intend to remove a registration.

### 3.3 Adaptor pairs

In **3. Sequence Assets / Adaptor Pairs**, import sequence FASTA. Imported records start as Kind **Other**. Select each record, set Kind / Role to **5' adaptor** or **3' adaptor**, and click **Apply Kind** or **Save Selected**. Do not rely on Auto Guess.

Each adaptor has exactly one two-base lowercase spacer. The 5′ adaptor ends with the lowercase spacer; the 3′ adaptor starts with it. Only A/C/G/T bases are accepted. Registration can retain an invalid spacer or accept a lowercase block at the wrong position, but run start enforces the terminal position and refuses incompatible pairs. Native exported FASTA retains the spacer nucleotides but writes sequence lines in uppercase.

Create or select a pair, assign distinct 5′ and 3′ assets, save it, and enable it. Registration validates format and identity but does not establish biological suitability. See [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md) for a synthetic format example and validation details.

### 3.4 Setup checklist

- Required external tools report usable statuses.
- Genome FASTA, Bowtie2 index, and BLAST database belong to the same intended reference.
- The enabled adaptor pair has the intended orientation and sequences.
- The target FASTA is valid and non-sensitive.
- Design parameters and structure mode have been reviewed.

## Chapter 4. Designing probes

On **Run Setup**, choose **Load FASTA...** or **Paste Sequence...**. Select the Genome Resource and Adaptor Pair. Open **Design Parameters...** and review arm lengths, gap, step, Tm, GC, specificity, and structure settings. The supplied defaults use 23–27 nt arms, a 2-nt gap, and a 1-nt step. Chemistry values are fixed and displayed read-only.

Click **Run Design**. Use **Stop Run** or **Stop Batch** if needed. A stopped or partial run is not a completed design. A zero-result run means that no probe pair survived all active constraints; check inputs, references, tools, logs, and parameter bounds before changing scientific settings.

## Chapter 5. Reviewing results

Open **Results / Viewer** after completion. Review target positions, arm sequences, Tm, scores, and the final selected set. Preliminary candidates are not equivalent to the final non-overlapping pairs. Record the software version, resource identities, and effective settings with any experimental use.

## Chapter 6. Exporting probe sequences

Use **Export** from the results workflow, select the displayed or checked scope, choose FASTA or SVG where offered, and choose a new destination. Existing-output collisions are refused. Keep generated provenance sidecars with the export.

The GUI results workflow exports probe FASTA. Headless `split-probe-headless design` also creates vendor-neutral Plate CSV automatically for each successfully completed record that has selected probe pairs. The per-record output directory contains `plate_export_Plate_NN.csv`, `plate_export_manifest.csv`, and `plate_export.provenance.json`. A zero-pair result creates no FASTA or plate files. For interactive CSV, TSV, or XLSX plate layouts, import exported FASTA into PPLD as described in Chapter 7.

## Chapter 7. Probe Plate Layout Designer

Open **Probe Plate Layout Designer.app**. Choose **Import FASTA...** and select one or more UTF-8 FASTA files. Every pair must contain exactly one P1 and one P2. P2-first records and same-gene arm interleave are accepted; arm interleave across different genes is rejected. Record order is preserved.

Choose Horizontal or Vertical orientation, Target-separated or Continuous allocation, and the desired spanning rule. Choose **Validate** and inspect the preview. PPLD places up to 48 pairs per 96-well plate and creates more plates as needed. Manual well movement is not supported.

Choose **Save Layout** to store an immutable snapshot. Choose **Export...** separately for CSV, TSV, XLSX, or all three. Existing output destinations are not overwritten. On **History**, open saved layouts read-only, choose **Edit as New**, verify or repeat exports, soft-delete entries, and use **Storage Management...** to restore or permanently remove eligible deleted records. History is stored independently from SPD.

## Chapter 8. Headless operation and automation

Use headless mode for repeated designs after tools, genome resources, adaptors, and scientific settings have been configured and checked in the GUI. The supported public command is `split-probe-headless`; no stable Python API is supported.

In **Run Setup**, choose the intended Genome Resource and Adaptor Pair. Under **CLI Batch Design**, choose **Export Settings...** and save `spd_config.json`. Then run:

```sh
"$HOME/Applications/Split Probe Designer 2.1.0/bin/split-probe-headless" design \
  --config spd_config.json \
  --fasta target_a.fa target_b.fa \
  --output results \
  --timeout 600
```

To create a configuration template instead:

```sh
"$HOME/Applications/Split Probe Designer 2.1.0/bin/split-probe-headless" init \
  --output spd_config.json
```

`--fasta` accepts one or more files and each may contain multiple records. Use one `--fasta` followed by every input file. Repeating `--fasta` keeps only its final group. Quote paths containing spaces. The command processes records sequentially. `--timeout` applies to each record and defaults to 600 seconds; `--debug` enables diagnostic output. The output root must be new. Results include per-record files and `batch_summary.json` using schema `SPD_BATCH_SUMMARY_V1`. Each completed record with selected pairs includes `native.fa`, numbered Plate CSV files, an Export Manifest, and Export Provenance. These files are generated as part of `design`; there is no separate public plate-export command.

Each summary record includes `input_fasta`, `record_identifier`, `execution_identity`, `status`, `final_selected_probe_pairs`, `output_location`, and `error_message`. Exit 0 means the batch completed without record failures, exit 13 means configuration or batch setup was refused, and exit 15 means at least one record failed. Other nonzero exits report command or verification failure. Read stderr and the summary together.

Headless mode uses the same design implementation and captured settings as the GUI. It does not register results in GUI SQLite history and does not provide GUI dialogs for resource setup.

The macOS installer puts `split-probe-headless` in `<installation prefix>/bin`; the `.app` bundle itself does not add shell commands. Ubuntu has no unified installer. A supplied wheel exposes the same command in an existing environment's `bin` directory, but Ubuntu native execution was not tested for v2.1.0. Configuration files moved between systems require new absolute paths for tools, the asset database, reference FASTA, Bowtie2 indexes, and BLAST databases. See [Headless Quick Start](HEADLESS_QUICK_START.md) for complete macOS and Ubuntu examples, command discovery, logs, partial failures, safe reruns, and integrated Plate CSV output.

## Chapter 9. Saved results and history

SPD saved results retain the captured design and support later review and export. Export to a new destination; existing files are protected from overwrite. PPLD layout history is separate and preserves saved layouts and completed export events. Keep original FASTA, settings, exported files, manifests, and sidecars together for reproducibility.

## Chapter 10. Troubleshooting

See [TROUBLESHOOTING.md](TROUBLESHOOTING.md). Record the exact application version, operating system, input identity, selected resources, tool versions, command, exit code, stderr, and a minimal non-sensitive example when reporting a problem.

## Limitations

The supplied installer supports Apple Silicon macOS 14 or newer. Intel Macs are unsupported by the installer. No Ubuntu, Windows, or other Linux unified installer is supplied. Python 3.10 is declared by SPD package metadata but was not tested for this release. First-open security prompts vary with macOS and download method.
