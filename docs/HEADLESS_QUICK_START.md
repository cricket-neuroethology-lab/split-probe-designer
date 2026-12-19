# Headless Quick Start

`split-probe-headless` runs one or more target FASTA files without opening the SPD GUI. Configure and validate tools, a genome resource, an adaptor pair, and design parameters first. Successful records with selected pairs automatically include vendor-neutral Plate CSV, Export Manifest, and Export Provenance files.

The public headless interface is this single console command. The Python modules behind it are implementation details and are not a stable public API.

## Before using either platform

A design configuration refers to files by absolute path. It must point to:

- an existing SPD asset database;
- the reference FASTA and matching Bowtie2 index and BLAST database files;
- an enabled adaptor pair with its 5′ and 3′ sequence assets;
- executable Bowtie2, BLASTN, and `primer3_core` files;
- `RNAfold` for ViennaRNA mode, or RNAstructure 6.6 `Fold` and `efn2` plus the DNA parameter tables for RNAstructure mode.

In the GUI, select the intended **Genome Resource** and **Adaptor Pair**, review **Design Parameters...**, then choose **CLI Batch Design → Export Settings...** to save `spd_config.json`. This is the preferred way to capture a working configuration. The file does not embed tools, indexes, references, or the asset database.

You can instead create a template with `split-probe-headless init --output spd_config.json`, but you must fill every required resource and absolute path yourself. The CLI cannot create a new asset database or build genome indexes.

When a configuration moves to another computer or operating system, replace every machine-specific absolute path. Confirm the asset database and all reference/index files exist on that computer. Do not reuse `/Users/...` paths on Ubuntu or Linux paths on macOS.

## Apple Silicon macOS 14 or newer

### Install and locate the commands

Use the SPD v2.0.0 source archive and its Conda environment. After verifying and extracting the
archive, create the environment as described in [Installation](INSTALLATION.md), activate it, and
install the supplied v2.0.0 wheel if the console entry point is not already available:

```sh
conda activate split-probe-designer
python -m pip install /path/to/split_probe_designer-2.0.0-py3-none-any.whl
command -v split-probe-headless
python -c 'import sysconfig; print(sysconfig.get_path("scripts"))'
```

Confirm that the command comes from the intended environment:

```sh
split-probe-headless --identity
split-probe-headless --help
split-probe-headless init --help
split-probe-headless design --help
```

Top-level `--help` covers the legacy verification interface and does not list all `init` and `design` options; use the subcommand help commands shown above.

### Complete macOS example

Create a working directory and two small, non-sensitive FASTA files. The first file contains two records, demonstrating that records within a file are processed separately.

```sh
mkdir -p "$HOME/spd-headless-example"
cd "$HOME/spd-headless-example"

cat > target_a.fa <<'FASTA'
>example_a1
ATGAGTTTTCCAGACAAGGCGGAGCGCAAAAAGTGCTGGAACAACCGGGACGAGTATTGGAAATGTCTCGAGGAGCACGCCCCAAAGCACAGTTCTACCAGTGGGGAAAAGGTACCAACCCCCTGCCAGAGTCTTCGCAAATCATTTGAGCAATCCTGCCCTGGTCAATGGGTAAAGCACTTCGACCGCAAGCGTACTTATGACCAGTTTAAGGAAAAAATGGCCCAGGGTTATGATCCCTTGGAGGACCGTACGAAGGCCGAGAAGCAAGCCAATTAA
>example_a2
ATGAGTTTTCCAGACAAGGCGGAGCGCAAAAAGTGCTGGAACAACCGGGACGAGTATTGGAAATGTCTCGAGGAGCACGCCCCAAAGCACAGTTCTACCAGTGGGGAAAAGGTACCAACCCCCTGCCAGAGTCTTCGCAAATCATTTGAGCAATCCTGCCCTGGTCAATGGGTAAAGCACTTCGACCGCAAGCGTACTTATGACCAGTTTAAGGAAAAAATGGCCCAGGGTTATGATCCCTTGGAGGACCGTACGAAGGCCGAGAAGCAAGCCAATTAA
FASTA

cat > target_b.fa <<'FASTA'
>example_b1
ATGAGTTTTCCAGACAAGGCGGAGCGCAAAAAGTGCTGGAACAACCGGGACGAGTATTGGAAATGTCTCGAGGAGCACGCCCCAAAGCACAGTTCTACCAGTGGGGAAAAGGTACCAACCCCCTGCCAGAGTCTTCGCAAATCATTTGAGCAATCCTGCCCTGGTCAATGGGTAAAGCACTTCGACCGCAAGCGTACTTATGACCAGTTTAAGGAAAAAATGGCCCAGGGTTATGATCCCTTGGAGGACCGTACGAAGGCCGAGAAGCAAGCCAATTAA
FASTA

split-probe-headless design \
  --config "$HOME/spd-headless-example/spd_config.json" \
  --fasta "$HOME/spd-headless-example/target_a.fa" "$HOME/spd-headless-example/target_b.fa" \
  --output "$HOME/spd-headless-example/results-001" \
  --timeout 600 2>&1 | tee "$HOME/spd-headless-example/results-001.log"
```

Use exactly one `--fasta` followed by all files. Repeating `--fasta` keeps only the final group and silently omits earlier groups. Quote paths containing spaces. The output directory must be new; use a new name such as `results-002` for a safe rerun.

Finder-launched SPD does not necessarily inherit `PATH` or `DATAPATH` from Terminal. This matters when RNAstructure is selected; see [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md). A Terminal headless run inherits the activated shell environment.

## Ubuntu headless operation

Ubuntu native execution is not qualified for SPD v2.0.0 and Ubuntu is not listed as a validated
platform. The following source/wheel workflow is provided for advanced evaluation only; do not
interpret it as a supported native-release claim.

### Install and locate the commands

Activate a separate environment with the documented dependencies, then install the v2.0.0 wheel:

```sh
conda activate YOUR_SPD_ENV
python -m pip install /path/to/split_probe_designer-2.0.0-py3-none-any.whl
command -v split-probe-headless
python -c 'import sysconfig; print(sysconfig.get_path("scripts"))'
```

In a Conda environment, console scripts normally reside in `<environment>/bin`. Compare `command -v` with the scripts directory printed by Python. If they differ, activate the intended environment again and use the explicit `<environment>/bin/...` path.

```sh
split-probe-headless --identity
split-probe-headless --help
split-probe-headless init --help
split-probe-headless design --help
```

The package metadata permits Python 3.10 or newer, but the qualified environment uses Python
3.11. Ubuntu runtime behavior remains unqualified. Install Bowtie2, BLAST+, Primer3, and the
selected structure engine separately, then put their actual absolute executable paths into
`spd_config.json`. RNAstructure must be installed separately using the official 6.6 distribution
or official source.

For noninteractive jobs, do not rely on shell startup files being read. Activate the environment inside the job script or invoke `<environment>/bin/split-probe-headless` explicitly. Export `DATAPATH` in that same job script when RNAstructure requires it.

### Complete Ubuntu example

Create `target_a.fa` and `target_b.fa` with the same contents shown in the macOS example, copy an exported `spd_config.json`, and replace its macOS paths with existing Ubuntu paths. Then run:

```sh
conda activate YOUR_SPD_ENV
SPD_HEADLESS="$(command -v split-probe-headless)"
test -x "$SPD_HEADLESS"

"$SPD_HEADLESS" design \
  --config "$HOME/spd-headless-example/spd_config.json" \
  --fasta "$HOME/spd-headless-example/target_a.fa" "$HOME/spd-headless-example/target_b.fa" \
  --output "$HOME/spd-headless-example/results-001" \
  --timeout 600 2>&1 | tee "$HOME/spd-headless-example/results-001.log"
```

This command form and parser behavior were verified on macOS for SPD v2.0.0; execution on an
Ubuntu host remains unqualified. A configuration copied from macOS will be refused until its
executable, asset database, FASTA, Bowtie2-index, and BLAST-database paths are replaced with valid
Ubuntu paths.

## Output, partial failures, and reruns

Records run sequentially. Each record gets a result directory under `<output>/<execution_identity>/`. The output root also contains `batch_summary.json` using schema `SPD_BATCH_SUMMARY_V1`. Each summary row contains `input_fasta`, `record_identifier`, `execution_identity`, `status`, `final_selected_probe_pairs`, `output_location`, and `error_message`. Per-record directories include the worker log and verified scientific outputs for that record.

- Exit 0: batch setup succeeded and no record failed. A record may still select zero probe pairs; inspect the summary.
- Exit 13: configuration, identity, resource validation, or batch setup was refused.
- Exit 15: at least one record failed. Later records are still attempted, so inspect every summary row before using partial output.

For long runs, preserve stdout/stderr with `tee` as shown above. Read the final JSON event, `batch_summary.json`, each failed row's `error_message`, and its worker log. Never write a rerun into an existing output root.

Headless runs do not register themselves in the GUI SQLite history. Keep the input FASTA files, `spd_config.json`, output tree, summary, logs, external-tool versions, reference identity, and adaptor identity together to reproduce a design.

## Plate CSV produced by headless design

Plate CSV is part of the supported `design` workflow. For each record that completes with one or more selected pairs, its per-record output directory contains:

```text
native.fa
plate_export_Plate_01.csv
plate_export_manifest.csv
plate_export.provenance.json
```

More numbered CSV files are created when the result spans multiple plates. A record with a qualified zero-pair result creates no FASTA or plate files. Failed or incomplete records must not be treated as exports; inspect `batch_summary.json` and the per-record completion receipt.

There is no standalone public Plate Export command. For interactive layout, CSV/TSV/XLSX selection, Save Layout, and History workflows, import SPD FASTA into the separately launched PPLD application described in the [integrated manual](USER_MANUAL.md#chapter-7-probe-plate-layout-designer).
