# Split Probe Designer

Split Probe Designer is a PyQt5 desktop application for designing, reviewing,
and exporting split-probe sets. It manages target sequences, reference-genome
assets, reusable adaptor pairs, design settings, run history, and reproducible
research records in one local workflow.

The current source version is **2.0.0**. It is pre-release research software,
not a clinically validated assay-design system.

## Capabilities

- Import target sequences from FASTA or paste a sequence.
- Register a genomic FASTA, then build its Bowtie2 index and nucleotide BLAST
  database from the GUI.
- Register reusable sequence assets and pair 5' and 3' adaptors.
- Generate split-probe candidates with configurable arm length, sequence
  filters, Primer3 constraints, and genomic similarity screening.
- Rank an overlap-free candidate set and preserve saved historical results.
- Export selected or displayed probes as FASTA or SVG.
- Convert exported FASTA to IDT 96-well ordering files in XLSX, CSV, or TSV
  format, with 48 probe pairs per full plate.
- Retain checksummed run records and compressed search evidence for new runs.

## Scientific Caveat

Genomic screening is a two-stage heuristic process. Bowtie2 screens combined
tiles, then BLAST evaluates individual arms. BLAST counts qualifying loci only
among the HSPs it returns; this is not proof of exhaustive genomic matching and
does not identify or subtract a presumed on-target hit. Designs require
experimental validation.

See [Genomic Reference Screening](docs/f5_returned_hsp_screening.md) for the
current screening rules.

## Platform Status

The repository contains launch and installer tooling for:

- macOS on Apple Silicon (`arm64`)
- Ubuntu desktop

Automated source, offscreen GUI, and launcher checks have passed for the
current release candidate. Real native-desktop acceptance on macOS and Ubuntu,
and verification of installed 2.0.0 package metadata, remain deferred until a
post-prerelease acceptance phase. Windows is not supported.

## Prerequisites

- Conda or a compatible conda implementation
- Git, when acquiring the source repository
- Network access for the initial environment creation
- Write access to the repository checkout and to `~/.split-probe-designer`

The supplied environment uses Python 3.11, PyQt 5.15, Bowtie2 2.5.5, BLAST+,
Primer3 2.6.1, primer3-py 2.3.0, ViennaRNA, and openpyxl. RNAstructure is
optional and is not installed by `environment.yml`.
See [Environment Setup](docs/environment_setup.md#install-rnastructure-for-structure-qc)
for the supported external `Fold`, `efn2`, and `DATAPATH` configuration.

## Quick Start

```bash
git clone https://github.com/cricket-neuroethology-lab/split-probe-designer.git
cd split-probe-designer
conda env create -f environment.yml
conda activate split-probe-designer
python3 scripts/launch_app.py
```

The environment helper can check an existing environment and, after explicit
confirmation, create or narrowly repair it:

```bash
bash scripts/ensure_runtime_environment.sh
```

On first launch, use `Assets / Settings` to verify storage and tools, register
a genome, build both reference indexes, import adaptor assets, and save an
adaptor pair. The complete procedure is in the
[User Manual](docs/user_manual.md).

## Outputs

The GUI exports FASTA and SVG. FASTA exports include a provenance sidecar.
Convert one or more exported FASTA files to ordering files with:

```bash
python3 scripts/split_probe_fasta_to_idt_plate.py \
  target_a.fasta target_b.fasta \
  --format xlsx --output HCR_IDT
```

The converter also supports `csv` and `tsv`, always writes a manifest CSV, and
offers `--dry-run` to preview plate allocation without writing output.

## Documentation

- [User Manual](docs/user_manual.md)
- [Environment Setup](docs/environment_setup.md)
- [Genomic Reference Screening](docs/f5_returned_hsp_screening.md)
- [Changelog](CHANGELOG.md)

## Status, Citation, and License

Version 2.0.0 is under prerelease qualification. No v2.0.0-rc1 artifact, tag,
download URL, or checksum is asserted by this repository documentation.

No formal citation record is supplied yet. Until one is published, cite the
repository name, version, authorship from `pyproject.toml`, and the exact commit
used. Report issues through the repository's GitHub issue tracker.

This project is licensed under the [MIT License](LICENSE).
