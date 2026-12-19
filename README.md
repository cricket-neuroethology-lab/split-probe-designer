# Split Probe Designer

Split Probe Designer is a PyQt5 desktop application for designing, reviewing,
and exporting split-probe sets. It manages target sequences, reference-genome
assets, reusable adaptor pairs, design settings, run history, and reproducible
research records in one local workflow.

The public release version is **2.0.0**. It is research software, not a
clinically validated assay-design system.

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
current release candidate. Native qualification status for each published
asset is stated in its release notes; an unqualified OS or installer must not
be represented as validated. Windows is not supported.

## Prerequisites

- Conda or a compatible conda implementation
- Git, when acquiring the source repository
- Network access for the initial environment creation
- Write access to the repository checkout and to `~/.split-probe-designer`

The supplied environment definition installs external dependencies into the
user's Conda environment. It does not bundle them in the SPD source archive or
wheel. The validated environment uses Python 3.11, PyQt5 5.15, Bowtie2 2.5.5,
BLAST+ 2.16.0, Primer3 2.6.1, primer3-py 2.3.0, ViennaRNA 2.7.2, and openpyxl
3.1.5. RNAstructure 6.6 is optional and is not installed by `environment.yml`.
See [Environment Setup](docs/environment_setup.md#install-rnastructure-for-structure-qc)
for the supported external `Fold`, `efn2`, and `DATAPATH` configuration.

The versions above describe the validated macOS environment. See
[`DEPENDENCY_BUILD_MANIFEST.tsv`](DEPENDENCY_BUILD_MANIFEST.tsv) for build,
channel, acquisition, redistribution, and platform status.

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

## Version and Manuscript Relationship

Version 2.0.0 is the manuscript-reference application version for the
comparative computational analyses. Public release assets must identify the
exact release commit and checksums; this source document does not invent an
unissued DOI.

SPD v1.4.0 is a separate historical source release used for the experimental
HCR probe design. Its authentic historical tree retains internal package
version `0.1.0`; that inconsistency is preserved and documented rather than
rewritten. It is not the current application version.

SPD v2.1.0 is not part of this release history. PyQt6 and later interface work
are deferred to v2.0.1.

## License

The SPD v2.0.0 application distribution is licensed under
**GNU GPL-3.0-only**; see [`LICENSE`](LICENSE).

Source previously made available under the MIT License keeps that permission,
copyright notice, and disclaimer in [`LICENSES/MIT.txt`](LICENSES/MIT.txt).
The GPL distribution policy does not erase or overwrite an existing MIT grant.
The precise relationship is documented in
[`LICENSE_SCOPE.md`](LICENSE_SCOPE.md).

Third-party software retains its own license. PyQt5, primer3-py, Primer3,
Bowtie2, BLAST+, ViennaRNA, RNAstructure, openpyxl, Qt, and Python are external
dependencies and are not relicensed by SPD. The public source archive and
wheel do not contain primer3-py, ViennaRNA/RNAfold, or RNAstructure. See
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and
[`CORRESPONDING_SOURCE.md`](CORRESPONDING_SOURCE.md).

Copyright in the original SPD code is held by Takayuki Watanabe. Historical
notices are retained as described in `LICENSE_SCOPE.md`.

## Citation Status

No formal citation record is supplied yet. Until one is published, cite the
repository name, version, authorship from `pyproject.toml`, and the exact commit
used. Report issues through the repository's GitHub issue tracker.
