# Headless Quick Start

`split-probe-headless` runs one or more target FASTA files without opening the SPD GUI. Configure and validate tools, a genome resource, an adaptor pair, and design parameters first. `split-probe-plate-export` converts compatible probe FASTA exports to Plate CSV, TSV, or XLSX.

The public interfaces are the two console commands. The Python modules behind them are implementation details and are not a stable public API.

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

## macOS 14 or newer on Apple Silicon

### Install and locate the commands

The tested route is the v2.1.0 unified installer. It requires an existing Anaconda or Miniconda installation and creates an isolated SPD environment. After the installer reports `READY`, the console launchers are in the installation prefix, outside the `.app` bundle:

```sh
SPD_PREFIX="$HOME/Applications/Split Probe Designer 2.1.0"
SPD_BIN="$SPD_PREFIX/bin"
test -x "$SPD_BIN/split-probe-headless"
test -x "$SPD_BIN/split-probe-plate-export"
printf '%s\n' "$SPD_BIN/split-probe-headless"
```

The `.app` bundle launches the GUI and does not itself add commands to your shell. If you installed the wheel in a user-owned Conda environment, activate that environment and locate the scripts it owns:

```sh
conda activate YOUR_SPD_ENV
command -v split-probe-headless
command -v split-probe-plate-export
python -c 'import sysconfig; print(sysconfig.get_path("scripts"))'
```

Use the full installer path below to avoid accidentally invoking another SPD installation:

```sh
"$SPD_BIN/split-probe-headless" --identity
"$SPD_BIN/split-probe-headless" --help
"$SPD_BIN/split-probe-headless" init --help
"$SPD_BIN/split-probe-headless" design --help
"$SPD_BIN/split-probe-plate-export" --help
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

"$SPD_BIN/split-probe-headless" design \
  --config "$HOME/spd-headless-example/spd_config.json" \
  --fasta "$HOME/spd-headless-example/target_a.fa" "$HOME/spd-headless-example/target_b.fa" \
  --output "$HOME/spd-headless-example/results-001" \
  --timeout 600 2>&1 | tee "$HOME/spd-headless-example/results-001.log"
```

Use exactly one `--fasta` followed by all files. Repeating `--fasta` keeps only the final group and silently omits earlier groups. Quote paths containing spaces. The output directory must be new; use a new name such as `results-002` for a safe rerun.

Finder-launched SPD does not necessarily inherit `PATH` or `DATAPATH` from Terminal. This matters when RNAstructure is selected; see [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md). A Terminal headless run inherits the activated shell environment.

## Ubuntu headless operation

Ubuntu native execution was not run for this release, and no Ubuntu unified installer is supplied. The package exposes the same POSIX console scripts when the supplied SPD wheel is installed into an existing, user-owned Conda environment with the required runtime dependencies and external tools. This route does not create a macOS application bundle or a new asset database.

### Install and locate the commands

Activate the environment you intend to use, then install the supplied wheel from the v2.1.0 release:

```sh
conda activate YOUR_SPD_ENV
python -m pip install /path/to/split_probe_designer-2.1.0-py3-none-any.whl
command -v split-probe-headless
command -v split-probe-plate-export
python -c 'import sysconfig; print(sysconfig.get_path("scripts"))'
```

In a Conda environment, console scripts normally reside in `<environment>/bin`. Compare `command -v` with the scripts directory printed by Python. If they differ, activate the intended environment again and use the explicit `<environment>/bin/...` path.

```sh
split-probe-headless --identity
split-probe-headless --help
split-probe-headless init --help
split-probe-headless design --help
split-probe-plate-export --help
```

The package metadata permits Python 3.10 or newer, but this release was built and exercised with Python 3.11. Ubuntu runtime behavior remains untested for v2.1.0. Install Bowtie2, BLAST+, Primer3, and the selected structure engine separately, then put their actual absolute executable paths into `spd_config.json`. RNAstructure must be installed separately from the SPD Conda environment using the official 6.6 distribution or official source; the SPD project does not recommend a Conda/Bioconda RNAstructure package.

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

This command form and parser behavior were verified on macOS against v2.1.0; execution on an Ubuntu host was not tested. A configuration copied from macOS will be refused until its executable, asset database, FASTA, Bowtie2-index, and BLAST-database paths are replaced with valid Ubuntu paths.

## Output, partial failures, and reruns

Records run sequentially. Each record gets a result directory under `<output>/<execution_identity>/`. The output root also contains `batch_summary.json` using schema `SPD_BATCH_SUMMARY_V1`. Each summary row contains `input_fasta`, `record_identifier`, `execution_identity`, `status`, `final_selected_probe_pairs`, `output_location`, and `error_message`. Per-record directories include the worker log and verified scientific outputs for that record.

- Exit 0: batch setup succeeded and no record failed. A record may still select zero probe pairs; inspect the summary.
- Exit 13: configuration, identity, resource validation, or batch setup was refused.
- Exit 15: at least one record failed. Later records are still attempted, so inspect every summary row before using partial output.

For long runs, preserve stdout/stderr with `tee` as shown above. Read the final JSON event, `batch_summary.json`, each failed row's `error_message`, and its worker log. Never write a rerun into an existing output root.

Headless runs do not register themselves in the GUI SQLite history. Keep the input FASTA files, `spd_config.json`, output tree, summary, logs, external-tool versions, reference identity, and adaptor identity together to reproduce a design.

## Plate Export CLI

Run the verified help before first use:

```sh
split-probe-plate-export --help
```

For compatible SPD FASTA exports:

```sh
split-probe-plate-export probes_gene_a.fasta probes_gene_b.fasta \
  --format csv \
  --output plate_run_001
```

CSV and TSV write `plate_run_001_Plate_NN.csv` or `.tsv` plus `plate_run_001_manifest.csv` and `plate_run_001.provenance.json`. XLSX writes `plate_run_001.xlsx` plus the manifest and provenance. Use a new output stem to avoid collisions. Verify an existing export read-only with:

```sh
split-probe-plate-export --verify plate_run_001.provenance.json
```

For GUI plate layout, Save Layout, and History workflows, use the separately launched PPLD application described in the [integrated manual](USER_MANUAL.md#chapter-7-probe-plate-layout-designer).
