# Split Probe Designer 2.1.0 User Manual

This manual is the operational guide for the current source release. Split
Probe Designer is research software. Its computational filters support probe
selection, but they do not replace experimental validation.

## Contents

1. [Purpose and terminology](#1-purpose-and-terminology)
2. [Before installation](#2-before-installation)
3. [Installation and first launch](#3-installation-and-first-launch)
4. [Initial setup](#4-initial-setup)
5. [First design walkthrough](#5-first-design-walkthrough)
6. [Design parameter reference](#6-design-parameter-reference)
7. [Results and output](#7-results-and-output)
8. [Saved runs and compatibility](#8-saved-runs-and-compatibility)
9. [Reproducibility and records](#9-reproducibility-and-records)
10. [Troubleshooting](#10-troubleshooting)
11. [Limitations, citation, and support](#11-limitations-citation-and-support)

## 1. Purpose and Terminology

Split Probe Designer produces pairs of oligonucleotides for split-probe
workflows. It generates candidates, removes candidates that fail configured
filters, scores the remaining candidates, and chooses a non-overlapping set.

- **Target sequence:** the sequence in which probes are designed.
- **Genome reference:** the genomic nucleotide FASTA used to build Bowtie2 and
  BLAST resources for genomic similarity screening.
- **Candidate:** one possible split-probe pair before or after filtering.
- **P1 / P2:** the two exported oligonucleotides belonging to one candidate.
- **Probe arm:** the target-complementary part of P1 or P2.
- **Gap:** the unprobed bases between the two target-complementary arms.
- **Adaptor pair:** reusable 5' and 3' adaptor sequences joined to the arms.
- **Selected set:** the score-ranked, mutually non-overlapping candidates
  chosen for a target.
- **Run:** one target processed with a frozen copy of the selected assets and
  design settings. A multi-target batch creates one run per target.

The GUI displays results and exports probe sequences as FASTA or SVG. A bundled
command-line converter turns exported FASTA into IDT 96-well ordering files.

## 2. Before Installation

### Platform qualification

The repository includes thin installer scripts for macOS Apple Silicon and
Ubuntu x86_64. The macOS application and launcher were natively qualified.
The Ubuntu dependency definition was solver-checked, but the environment and
GUI were not executed on an Ubuntu host for this release. Windows is not
supported.

### Requirements

Prepare:

1. A conda installation that provides the `conda` command.
2. Git for source acquisition.
3. Network access while creating the environment.
4. Local storage for genome FASTA files and generated Bowtie2/BLAST indexes.
   Required capacity depends on the chosen genome; no universal storage or
   memory minimum has been qualified.
5. Write permission for the checkout, export destinations, and the default
   application data directory `~/.split-probe-designer`.

The macOS definition provides Python 3.11, PyQt 6.11, SQLite, Bowtie2 2.5.5,
BLAST+ 2.16.0, Primer3 2.6.1, primer3-py 2.3.0, ViennaRNA 2.7.2, and openpyxl.
The Ubuntu x86_64 definition uses BLAST+ 2.17.0 and primer3-py 2.2.0 while
retaining the other listed scientific versions. RNAstructure is optional and
must be supplied separately when that structure engine is selected. Follow the
external installation and `DATAPATH` procedure in
[Environment Setup](environment_setup.md#install-rnastructure-for-structure-qc).

### Tool purposes

| Tool | Purpose |
| --- | --- |
| Bowtie2 | Fast combined-tile genomic screening |
| BLAST+ | Per-arm returned-HSP genomic locus screening |
| Primer3 / primer3-py | Thermodynamic and oligonucleotide constraints |
| ViennaRNA | Optional post-selection structure QC |
| RNAstructure | Alternative optional post-selection structure QC |
| openpyxl | XLSX ordering-file generation and verification |

## 3. Installation and First Launch

### 3.1 Acquire the source

The verified acquisition route is the Git repository:

```bash
git clone https://github.com/cricket-neuroethology-lab/split-probe-designer.git
cd split-probe-designer
```

Use the immutable v2.1.0 source archive and checksum published by the project,
or verify the exact Git commit when installing from a checkout.

### 3.2 Create the environment

For macOS, from the repository root:

```bash
conda env create -f environment.yml
conda activate split-probe-designer-v2.1.0
```

The environment name in `environment.yml` is `split-probe-designer-v2.1.0`. To check
an existing environment before launching, run:

```bash
bash scripts/ensure_runtime_environment.sh
```

The helper does not install conda, delete environments, or run a blanket
environment update. If creation or a known narrow repair is required, it asks
for confirmation. Review the proposed conda command before accepting it.

For Ubuntu x86_64, use the thin installer. It creates a separate environment
named `split-probe-designer-v2.1.0` from
`environment-ubuntu-x86_64.yml` when missing and refuses to modify a
non-ready existing environment:

```bash
bash scripts/install_ubuntu_launcher.sh --yes --non-interactive
```

### 3.3 Launch from source

```bash
conda activate split-probe-designer-v2.1.0
python3 scripts/launch_app.py
```

Expected confirmation: a window opens with the workflow tabs `1 Inputs &
References`, `2 Design & Run`, and `3 Results, Export & History`.

On first start, the application creates its local settings and history stores
under `~/.split-probe-designer` unless you choose other locations in the
`Storage` section. No separate database server is required.

### 3.4 Interface theme and workspace layout

Use the capsule switch at the right side of the main tab row at any time. The
white knob on the left indicates Light mode; the black knob on the right
indicates Dark mode. **View > Theme > Light** and **Dark** provide the same
commands. The change is applied immediately and is remembered for the next
launch. It changes application and on-screen scientific-display colours only;
it does not rerun a design or alter FASTA, CSV, SQLite, provenance, or
publication SVG output.

The Design & Run workspace groups configuration and validation into
independently collapsible cards. A collapsed card keeps a compact summary of
its current state. Expanding or collapsing a card does not reset its controls.
The run and results workspaces adapt to narrower window sizes while retaining
the current selection and workspace contents.

### 3.5 Register an existing environment in the GUI

Environment creation and environment selection are separate operations. The
GUI does not create a conda environment.

1. Open `Assets / Settings`.
2. In `External Tools / Environment + Tool Paths / Status`, set
   `Resolution Mode` to `Conda Environment`.
3. Confirm or browse to `Conda Executable`.
4. Enter the `Conda Environment Name`.
5. Optionally provide `Env Python Path (optional)`.
6. Use `Auto Detect` if appropriate, then `Test All`.
7. Review each visible tool status and click `Save`.

Expected confirmation: the configured tools report a usable status. If they do
not, correct the executable, environment name, or tool paths; do not proceed to
a scientific run with missing required tools.

### 3.6 Optional launchers

These commands first check the environment and may ask before creating it:

```bash
bash scripts/install_macos_launcher.sh
bash scripts/install_ubuntu_launcher.sh
```

The macOS script supports Apple Silicon only and defaults to
`~/Applications/Split Probe Designer.app`. The Ubuntu script installs the
desktop entry in the current user's XDG data directories. Neither script uses
`sudo`. Ubuntu native execution was not performed for this release; source
launch is the fallback if an installed launcher does not start.

## 4. Initial Setup

### 4.1 Choose storage locations

1. Open `Assets / Settings` and find `Storage`.
2. Review the asset-store and run-history locations.
3. Keep the defaults or select writable local directories.
4. Avoid removable or network-mounted locations unless they will remain
   available for every run and later result review.

Changing a storage location does not move an existing store. Keep a backup of
the previous location before switching.

### 4.2 Register a genome FASTA

Registration records the FASTA identity; it does not build indexes
automatically.

1. In `Assets / Settings`, open `Genome Assets`.
2. Enter a stable `Genome ID` and a useful `Display Name`.
3. Choose a local genomic nucleotide FASTA in `Genome FASTA`.
4. Click `Register / Update Genome`.
5. Wait for the `Genome Registered` confirmation.

The application records the FASTA path, SHA256 checksum, sequence count, and
base count. It does not infer whether a FASTA is genomic or transcriptomic from
its letters. Use the intended genomic reference and keep the file at the same
path.

### 4.3 Build both genome resources

1. Select the registered genome row.
2. Click `Build Bowtie2 Index` and wait for a successful ready status.
3. Click `Build BLAST DB` and wait for a successful ready status.
4. Click `Refresh` and confirm that the genome is enabled and both resources
   are ready.

Only enabled genomes with ready Bowtie2 and BLAST assets appear as a
`Genome Resource` in `Run Setup`. If the original FASTA changes, its checksum
no longer represents the registered bytes. Register the intended file again
and rebuild both resources instead of mixing an old index with a new FASTA.

The current GUI builds resources from a registered FASTA. It does not provide
a user workflow for linking arbitrary prebuilt Bowtie2 and BLAST resources.

### 4.4 Register sequence assets

1. In `Assets / Settings`, open `Sequence Assets / Adaptor Pairs`.
2. Under the sequence-asset section, choose `Sequence FASTA`.
3. Optionally add `Import Notes`, then click `Import FASTA`.
4. Select an imported item, choose its kind, and click `Apply Kind`.
5. Edit supported details and click `Save Selected`; enable the assets to make
   them available for pairing.

Supported kinds include `5' adaptor`, `3' adaptor`, `Initiator`, `Other`, and
`Unknown`. Adaptor sequences contain A, C, G, and T plus exactly one contiguous
lowercase spacer block of exactly two nucleotides. The lowercase block marks
the spacer and is preserved in the assembled output.

To replace an asset, import or edit the intended record, save it, and update
the adaptor pair that references it. Existing completed runs keep their saved
asset identity and results.

### 4.5 Create an adaptor pair

1. In the adaptor-pair section, click `New Pair`.
2. Give the pair a distinct name.
3. Select one enabled `5' adaptor` and one enabled `3' adaptor`.
4. Save with `Save / Update Pair`.
5. Confirm the pair is enabled and complete.

The selected pair contributes adaptor and spacer sequence to exported P1/P2
oligonucleotides. An incomplete or disabled pair cannot satisfy run preflight.

## 5. First Design Walkthrough

### 5.1 Prepare targets

Prepare a nucleotide FASTA with a unique header for each target. Then:

1. Open `Run Setup`.
2. Click `Load FASTA...`, or use `Paste Sequence...` for a single sequence.
3. Review the target rows and use their checkboxes to choose targets.
4. Use `Check all`, `Clear all`, `Invert checks`, or `Delete checked` when
   needed.

Invalid or empty FASTA input is rejected. Correct malformed headers,
unsupported sequence content, or duplicate/empty records and load the file
again.

### 5.2 Select assets and settings

1. Select an `Adaptor Pair`.
2. Select a ready `Genome Resource`.
3. Open `Design Parameters...`.
4. Choose a preset and inspect the values.
5. Make any intended changes and click `Apply`.

`Apply` validates and saves the settings that `Run Design` will use. Closing or
cancelling the dialog does not apply the edits. If a validation message
appears, correct the displayed values and click `Apply` again.

### 5.3 Run and monitor

1. Confirm at least one target is checked.
2. Click `Run Design`.
3. Review the preflight messages. Fix any missing tool, asset, target, or
   invalid setting and retry.
4. Monitor the progress and status text.

One checked target creates one run. Multiple checked targets are executed
sequentially as separate runs. `Stop Run` stops the current run;
`Stop Batch` also cancels remaining queued targets. Interrupted runs can retain
partial diagnostic records and must not be treated as finalized probe sets.

### 5.4 Open results

Open `Results / Viewer`. A newly completed run is loaded automatically when
available. To open another run:

1. Click `Saved Results...`.
2. Select the desired run.
3. Click `Set Run ID` and use `Refresh` if needed.

A completed run with zero selected probes is a valid outcome and is labeled
`Completed run: no suitable probes met all configured selection requirements.`
A failed run is labeled `FAILED / incomplete`; any retained rows are diagnostic
evidence, not a finalized successful set.

### 5.5 Export

1. Check result rows, or leave them unchecked to export all displayed rows.
2. Click `Export...`.
3. Choose `All displayed` or `Checked only`.
4. Choose `FASTA` or `SVG`, review the preview, and click `Export`.
5. Choose a writable destination.

FASTA export writes both the FASTA and a `.provenance.json` sidecar. Keep them
together. SVG export produces a stacked SVG for the selected scope.

## 6. Design Parameter Reference

Defaults below apply to a new current preset. A legacy preset may show its
stored historical values until you apply current settings for a new run.

| Area | Current default or rule | Meaning |
| --- | --- | --- |
| Arm length | 23 to 27 nt per side | Every integer length in the range is considered. |
| Gap | 2 nt | Unprobed target bases between arms. |
| Scan step | 1 | Distance between adjacent candidate positions. |
| GC | 40% to 65% | Hard candidate filter. |
| Maximum homopolymer | 4 nt | Rejects longer homopolymer runs. |
| Minimum entropy | 1.50 | Low-complexity filter. |
| Repeat thresholds | 2-mer: 4; 3-mer: 3; 4-mer: 3 | Repeat-complexity filters. |
| Tm | min 58, preferred 60, max 64 C | Primer3/Tm constraints and quality. |
| BLAST identity | 85% minimum | Returned HSPs below this value do not qualify. |
| BLAST query coverage | 100% minimum | Coverage is measured against arm query length. |
| Maximum qualifying loci | 1 or greater | More qualifying returned loci reject the arm. |

### Fixed Primer3 chemistry

New runs use fixed chemistry values: 50 mM monovalent salt, 1.5 mM divalent
salt, 0.6 mM dNTP, 50 nM DNA concentration, Tm formula 1, and salt corrections
1. These values are recorded but are not editable run parameters. Unsupported
overrides are rejected rather than silently changing the calculation.

### Genomic screening

Bowtie2 first screens a representative combined tile at each anchor using the
selected alignment mode and sensitivity controls. BLAST then evaluates each
distinct arm sequence and counts distinct qualifying loci among the HSPs it
actually returns.

Lowering the identity or query-coverage minimum generally lets more returned
HSPs qualify and may reject more candidates. Increasing either minimum
generally lets fewer returned HSPs qualify. The maximum-loci value must be an
integer of at least 1. No presumed self hit is subtracted, and a passing single
locus is not proof that the locus is the intended target.

BLAST is heuristic. Its returned HSPs are not guaranteed to enumerate every
genomic match satisfying the displayed percentages. The result is therefore a
screening decision conditional on returned evidence, not an exhaustive
off-target guarantee.

### Scoring and selection

Tm quality, Primer3 structure quality, and repeat/complexity quality are
normalized and combined as a weighted average. Each weight accepts 0 through
100; weights do not need to total 1 or 100. At least one of these three weights
must be greater than zero. A structure-only configuration is rejected for a
new run.

Candidates are selected by score while enforcing non-overlap between their
1-based inclusive target intervals. With ViennaRNA or RNAstructure enabled,
R5 evaluates the currently scheduled candidates, rejects a pair when either
arm reaches the inclusive structure reference boundary, and reruns the same
non-overlap scheduler until all final pairs pass. The original non-structure
selection score is unchanged. `none` skips structure measurement and this
structure-aware reselection.

## 7. Results and Output

### Reading results

`Rank` applies to the selected, overlap-free set for each target. A higher
selection score reflects the configured balance of Tm, Primer3, and
repeat/complexity quality. It is not an experimental success probability.

P1 and P2 are the two oligonucleotides for one ranked candidate. Use the
graphical viewer and row details to inspect placement and sequence before
ordering.

### FASTA and SVG

The export dialog can use all displayed rows or checked rows. FASTA headers can
include rank, candidate, target, tile, penalty, and adaptor information. Arm
suffixes `P1` and `P2` are always appended. Re-exporting a saved run uses its
stored rows; it does not recalculate rank or sequence.

### IDT ordering files

Convert one or more exported FASTA files from the repository root:

```bash
python3 scripts/split_probe_fasta_to_idt_plate.py \
  target_a.fasta target_b.fasta \
  --format xlsx --output HCR_IDT
```

Use `--format csv` or `--format tsv` for one delimited file per plate. Every
format also writes `<output>_manifest.csv`. Use `--dry-run` to preview the
mapping without writing files.

A full 96-well plate contains 48 P1/P2 pairs. Pair members remain adjacent in
the deterministic well assignment. For identical ordered input and settings,
the XLSX export is byte-identical as well as scientifically identical.

Keep an exported FASTA with its `.provenance.json` file. When that record is
present, the converter checks the FASTA checksum and stops if the sequence file
has changed. Older FASTA exports without this record remain usable, but do not
carry the same recorded source traceability.

## 8. Saved Runs and Compatibility

`Saved Results...` browses the run-history store. Opening a historical run
loads its saved candidate IDs, sequences, rank, score, and status. It does not
rescore the run using current defaults.

Historical runs created before current scoring may display `Legacy` and use
their stored historical order. This is expected. Execute a new run only when
you intentionally want current settings and current design rules.

Legacy presets remain loadable, while current required values are validated
before a new run starts. In particular, the current arm default is 23-27 nt
and maximum qualifying genomic loci must be at least 1. Applying current
settings does not rewrite an old completed run.

Before moving or replacing the local application-data directory, close the
application and copy the whole directory as a backup. Do not edit SQLite files
manually. If a migration warning appears, retain the backup and stop using the
affected store until the warning is resolved.

## 9. Reproducibility and Records

New runs record the applied parameters, selected assets, software and external
tools, reference identities and checksums, candidate decisions, and source-run
information for exports. Successful current runs retain deterministic
gzip-compressed Bowtie2 SAM and BLAST TSV evidence together with the decisions
derived from it. A reviewer can use that saved evidence to recalculate the
screening decisions from the HSPs and alignments that were returned.

The retained evidence cannot prove that a heuristic search found every
possible genomic match. Failed or interrupted runs may contain partial
evidence or may not have reached a given stage; their visible status must be
preserved when interpreting the record.

Final run records and exports use SHA256 checksums to detect changed or missing
files. A successful integrity check means that the saved files still match the
recorded checksums and source relationships. It does not authenticate who
created the files, prove scientific correctness, or turn a failed run into a
successful one.

The GUI creates the `.provenance.json` record automatically when it exports
FASTA. The IDT converter checks that record when available and records
checksums for its own outputs. Keep each run directory intact so that its saved
evidence and checksums remain available for review.

## 10. Troubleshooting

### Conda or tools are missing

Run `bash scripts/ensure_runtime_environment.sh` from the repository root and
review the reported status. In `Assets / Settings`, verify `Conda Executable`,
`Conda Environment Name`, and optional Python path, then click `Test All` and
`Save`. The helper does not install conda itself.

### A genome cannot be selected

Open `Genome Assets`, select the genome, and confirm it is enabled with both a
ready Bowtie2 index and ready BLAST database. If the FASTA was moved,
unmounted, or changed, restore the registered file or register the intended
file and rebuild both resources.

### FASTA registration or target import fails

Use a readable nucleotide FASTA with non-empty, distinct headers. Confirm the
path exists and the file is not on an unavailable mount. For adaptor assets,
use only A/C/G/T and exactly one two-nucleotide lowercase spacer block.

### Design settings will not apply

Read the validation message. Ensure minimum values do not exceed maximum
values, maximum qualifying loci is at least 1, all weights are finite and in
0-100, and at least one Tm, Primer3, or Repeat weight is positive. Click
`Apply` after correcting the values.

### No candidates are selected

First distinguish a completed zero-result run from a failed run. For a
completed run, inspect target length and sequence quality, then review arm,
GC, complexity, Tm, and genomic-screening settings. Relax settings only when
scientifically justified; do not assume zero results indicate a software
failure.

### A run is failed or incomplete

Treat retained rows as diagnostics only. Review the visible status and tool
messages, correct missing tools, unavailable references, invalid settings, or
write-permission problems, and start a new run. Do not present partial rows as
a finalized selected set.

### Export or provenance verification fails

Choose a writable destination and keep the source FASTA beside its provenance
sidecar. A checksum mismatch means recorded bytes changed; return to the saved
run and export again rather than editing the sidecar. Do not bypass the error
for ordering-file generation.

### Output or history cannot be found

Check `Storage` in `Assets / Settings` and the read-only `History DB` path in
`Results / Viewer`. Ensure the configured directory is mounted and writable.
Changing storage settings does not move old data automatically.

### A native launcher fails

Activate the conda environment and run `python3 scripts/launch_app.py` from the
repository root. On macOS, the installer supports only `arm64`. On Ubuntu,
verify the current user's XDG data directory and environment registration.
Consult the release notes for native qualification of the exact asset used.

## 11. Limitations, Citation, and Support

- Genomic screening is heuristic and conditional on returned alignments/HSPs.
- There is no exact on-target attribution or self-hit subtraction.
- Computational rank is not an experimental performance guarantee.
- Native qualification is specific to the published OS asset. Ubuntu native
  execution was not performed for this release.
- Windows is unsupported.
- RNAstructure is optional and not supplied by `environment.yml`.
- Checksums detect byte changes but do not provide authorship authentication.

No formal citation record is supplied yet. Cite Split Probe Designer, version
2.1.0, the authorship supplied with the distribution, and the exact Git commit
used.

The SPD v2.1.0 application distribution is licensed under
[GPL-3.0-only](../LICENSE). Existing MIT permission is retained in
[`LICENSES/MIT.txt`](../LICENSES/MIT.txt), and third-party components keep
their own licenses. Report issues through the repository's GitHub issue
tracker.
