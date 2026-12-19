# Split Probe Designer

Split Probe Designer (SPD) is a desktop application for designing paired DNA probes for
split-initiator hybridization chain reaction (HCR) experiments. It combines candidate generation,
thermodynamic evaluation, reference-genome screening, result review, and research-oriented export
in a local workflow.

The recommended version for research use is **SPD v2.0.0**, the manuscript-associated stable
release. Probe Plate Layout Designer (PPLD) 0.4.0 is included in this repository as a companion
application for arranging exported probe pairs on 96-well plates.

SPD is research software. Computational predictions must be reviewed and experimentally
validated before probes are ordered or used.

## Scientific purpose

SPD helps researchers design adjacent target-binding arms that form a split HCR initiator only
when both probes hybridize to the intended target. Designs can be screened against a registered
reference genome and evaluated with configurable sequence, thermodynamic, specificity, and
structure criteria.

## Key features

- Import one or more target sequences in FASTA format.
- Configure target-binding arm length, gap, GC, Tm, specificity, and structure settings.
- Evaluate thermodynamics with Primer3.
- Screen candidates with Bowtie2 and nucleotide BLAST databases built from a selected reference.
- Use ViennaRNA or optional RNAstructure for structure-related evaluation.
- Review the final non-overlapping probe set and preserve run information.
- Export probe sequences in FASTA format with provenance records.
- Run repeated designs through the `split-probe-headless` command.
- Arrange complete P1/P2 pairs in PPLD and export Plate CSV, TSV, or XLSX files.

## Probe design workflow

1. Register a reference-genome FASTA and build its Bowtie2 index and BLAST database.
2. Register the 5′ and 3′ adaptor sequences and save an enabled adaptor pair.
3. Load target FASTA records in **Run Setup**.
4. Review the design parameters and structure-evaluation mode.
5. Run the design and inspect the selected probe pairs.
6. Export FASTA and retain its provenance files with the experimental record.
7. If plate files are required, import the FASTA into PPLD, validate the layout, save it, and
   export the desired plate format.

## Supported platforms

| Platform | Status for SPD v2.0.0 |
|---|---|
| Apple Silicon macOS 14 or newer | Qualified with Python 3.11 and the documented Conda environment |
| Ubuntu x86_64 | Dependency resolution is available, but native qualification is pending; not listed as a validated platform |
| Intel macOS | Not qualified |
| Windows | Not supported |

## Installation

The supported public distribution is a source-based, thin Conda installation. Python, Qt,
scientific tools, and other third-party dependencies are downloaded from their normal package
channels; they are not embedded in the SPD release archive. Initial installation therefore
requires network access and an existing Anaconda, Miniconda, or compatible Conda installation.

Download the SPD v2.0.0 source archive and `SHA256SUMS.txt` from the v2.0.0 public Release. Verify
the archive against the matching line in the manifest, then run:

```bash
tar -xzf split-probe-designer-2.0.0-source-63863c3.tar.gz
cd split-probe-designer-2.0.0
bash scripts/install_macos_launcher.sh
```

The installer checks or creates the `split-probe-designer` Conda environment and then creates
`~/Applications/Split Probe Designer.app`. It downloads required external tools from the
configured Conda channels and keeps them outside the release archive. A manual source launch is
also documented. RNAstructure is optional and must be installed separately if that evaluation
mode is selected. See [Installation](docs/INSTALLATION.md) and
[Environment setup](docs/environment_setup.md).

## Quick start

On first launch:

1. Open **Assets / Settings** and verify the external tools.
2. Register the intended genome FASTA and build both reference indexes.
3. Import adaptor FASTA records, assign their 5′ or 3′ roles, and enable the adaptor pair.
4. Load a target FASTA, review **Design Parameters**, and start the design.
5. Inspect the final selected pairs before exporting FASTA.

For batch use, export a configuration from the GUI and run:

```bash
split-probe-headless design \
  --config spd_config.json \
  --fasta target_a.fa target_b.fa \
  --output results
```

Use a single `--fasta` option followed by all input files. Headless results are not automatically
added to the GUI history database.

## Input and output formats

Inputs include target FASTA, reference-genome FASTA, adaptor FASTA, Bowtie2 indexes, BLAST
databases, and an optional exported JSON configuration for headless runs.

SPD exports probe FASTA, run/provenance records, and plate CSV/manifest files from supported
workflows. PPLD imports compatible probe FASTA and exports Plate CSV, TSV, or XLSX files while
preserving complete P1/P2 pairs and input-record order.

## Documentation

- [Installation](docs/INSTALLATION.md)
- [Environment setup](docs/environment_setup.md)
- [Scientific workflow and algorithm overview](docs/algorithm_description_for_experimental_researchers.md)
- [Genomic reference screening](docs/f5_returned_hsp_screening.md)
- [Headless quick start](docs/HEADLESS_QUICK_START.md)
- [Adaptor and RNAstructure setup](docs/ADAPTOR_AND_RNASTRUCTURE_SETUP.md)
- [PPLD user manual](components/ppld/docs/USER_MANUAL.md)

## Available versions

- **SPD v2.0.0** — recommended stable, manuscript-associated release for research use.
- **SPD v1.4.0** — historical experimental source release for reproducing the earlier design
  workflow. Its source retains the historical internal package version `0.1.0`; see the release
  provenance notes.
- **SPD v2.1.0** — reserved for future development. It is not currently published or available as
  a stable release.
- **PPLD v0.4.0** — companion application source included under `components/ppld/`.

## License

Current SPD and PPLD application source is licensed under
[GNU GPL-3.0-only](LICENSE). Historical releases retain the licenses and permissions that applied
to those versions. Third-party software keeps its original license; see
[Third-Party Notices](THIRD_PARTY_NOTICES.md) and
[Corresponding Source](CORRESPONDING_SOURCE.md).

Copyright © Takayuki Watanabe.

## Citation

The formal citation and article DOI will be added when available. Until then, cite the software
name, exact version, repository URL, and release identifier used in the analysis. Do not cite an
unissued DOI.

## Contact

Report reproducible software problems through the GitHub issue tracker. Include the SPD version,
operating system, external-tool versions, and a minimal non-sensitive example. Do not upload
private genomes, unpublished probe sequences, or confidential experimental data.
