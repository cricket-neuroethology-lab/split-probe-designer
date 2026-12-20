# Split Probe Designer

Split Probe Designer (SPD) v2.1.0 is a PyQt6 desktop application for designing,
reviewing, and exporting paired DNA probes for split-initiator HCR experiments.
It combines configurable candidate generation, sequence-quality filtering,
thermodynamic evaluation, reference-genome screening, secondary-structure
evaluation, non-overlapping probe-pair selection, and reproducible export.

SPD is research software. Computational designs require researcher review and
experimental validation. It designs probes; it does not automate an HCR
experiment or establish experimental sensitivity or specificity.

![SPD Run Setup](docs/screenshots/spd_run_setup.png)

## Key features

- Import one or more target sequences in FASTA format or paste a sequence.
- Search fixed or independently variable left/right target-binding arm lengths.
- Configure gap, GC, Tm, sequence-complexity, and specificity criteria.
- Evaluate target-binding arms with Primer3.
- Screen candidates with Bowtie2 and nucleotide BLAST against a
  researcher-supplied reference.
- Register reusable 5′/3′ adaptor pairs with terminal spacer sequences.
- Build P1 as 5′ adaptor/spacer + left binding arm and P2 as right binding arm
  + 3′ spacer/adaptor.
- Evaluate the actual selected full-oligonucleotide sequences with ViennaRNA or
  optional RNAstructure.
- Reject structure-incompatible pairs and reselect a weighted, overlap-free set
  from the remaining candidates.
- Use the GUI or the supported JSON-request headless CLI.
- Export full-oligonucleotide FASTA, provenance sidecars, SVG views, and IDT
  96-well ordering files in XLSX, CSV, or TSV format.
- Preserve checksummed run records and compressed search evidence.

The included Probe Plate Layout Designer (PPLD) v0.4.0 is a companion
application for automatic 96-well plate layout. It does not change SPD
candidate generation, scientific screening, or selection.

SPD and PPLD provide persistent Light and Dark interface themes. Use the
capsule switch at the right side of the main tab row, or choose the equivalent
command under **View > Theme**. Changing the theme does not rerun a design or
change scientific results or exports.

![PPLD Working Layout](docs/screenshots/ppld_main.png)

## Supported platforms

- Apple Silicon macOS 14 or newer: qualified with Python 3.11 and the
  documented Conda environment.
- Ubuntu x86_64: a thin installer and research-aligned dependency definition
  are provided. Native Ubuntu execution was not performed for this release.
- Intel macOS and Windows: not supported.

## Requirements

- Conda or a compatible Conda implementation
- Network access for initial dependency acquisition
- Xcode Command Line Tools for the native macOS launcher
- A researcher-supplied reference genome for specificity screening

The environment installs dependencies from their normal package channels. SPD
does not bundle Python, Conda packages, Qt/PyQt, primer3-py, ViennaRNA,
RNAstructure, Bowtie2, BLAST+, or their executable environments.

The qualified macOS environment uses Python 3.11, PyQt6 6.11, Bowtie2 2.5.5,
BLAST+ 2.16.0, Primer3 2.6.1, primer3-py 2.3.0, ViennaRNA 2.7.2, and openpyxl
3.1.5. RNAstructure 6.6 is optional and must be installed separately.

The Ubuntu x86_64 definition pins Python 3.11, PyQt6 6.11, Bowtie2 2.5.5,
BLAST+ 2.17.0, Primer3 2.6.1, primer3-py 2.2.0, ViennaRNA 2.7.2, and openpyxl
3.1.5. Package availability and solver compatibility were checked, but the
environment was not executed on an Ubuntu host for this release.

## Installation

For the release source archive on Apple Silicon macOS:

```bash
tar -xzf split-probe-designer-2.1.0-source-<commit>.tar.gz
cd split-probe-designer-2.1.0
bash scripts/install_macos_launcher.sh
```

The thin installer verifies or creates the `split-probe-designer-v2.1.0` Conda
environment and then creates `~/Applications/Split Probe Designer.app`. It does
not install Conda and does not require administrator privileges.

For a manual source installation:

```bash
conda env create -f environment.yml
conda activate split-probe-designer-v2.1.0
python3 scripts/launch_app.py
```

PPLD remains in a separate Python environment so that its independent history,
package lifecycle, and operational qualification stay isolated from SPD. Both
applications use PyQt6. See the
[Installation Guide](docs/INSTALLATION.md) for macOS, Ubuntu,
updating, uninstalling, and user-data preservation.

## Quick start

1. Open **1 Inputs & References** and verify the external tools.
2. Register a genomic FASTA and build its Bowtie2 and BLAST indexes.
3. Register 5′ and 3′ adaptor assets and save an enabled adaptor pair.
4. Import target FASTA records in **2 Design & Run**.
5. Review the collapsible design and validation cards, then start the run.
6. Inspect selected pairs in **3 Results, Export & History**.
7. Export full-oligonucleotide FASTA and, when needed, Plate CSV/XLSX/TSV.

Invalid or unresolved adaptor definitions are rejected. SPD does not silently
substitute one registered pair for another selected pair. A run freezes its
adaptor definitions and scientific settings so later registry edits cannot
change the in-progress or saved result.

## Headless workflow

The supported CLI accepts a qualified JSON request and explicit execution
paths:

```bash
split-probe-headless --request request.json \
  --workspace /absolute/new/attempt-workspace \
  --attempt-id example-001
```

GUI and headless preparation use the same adaptor-resolution, scientific
settings, sequence-construction, provenance, and export contracts. See the
[User Manual](docs/user_manual.md) for request preparation and examples.

## Inputs and outputs

Inputs include target FASTA records, an optional annotation CSV, registered
reference assets, registered adaptor pairs, and design settings. Primary
outputs include saved run databases, full-oligonucleotide FASTA, provenance
sidecars, SVG views, Plate CSV/XLSX/TSV files, and export manifests.

## Documentation

- [Installation Guide](docs/INSTALLATION.md)
- [SPD User Manual](docs/user_manual.md)
- [PPLD User Manual](components/ppld/docs/USER_MANUAL.md)
- [CLI Reference](docs/CLI_REFERENCE.md)
- [Scientific Design Guide](docs/SCIENTIFIC_DESIGN_GUIDE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Examples](examples/README.md)
- [Changelog](CHANGELOG.md)

## Known limitations

Specificity screening is a staged computational process and is not proof of
exhaustive off-target exclusion. Results depend on the selected reference,
indexes, external-tool versions, settings, and input sequences. RNAstructure
is optional and must be configured separately. The Ubuntu dependency set was
not natively executed for this release. SPD does not predict experimental
assay success.

## License

SPD v2.1.0 is licensed under **GNU GPL-3.0-only**. Third-party software retains
its original license and is not relicensed by SPD. See [LICENSE](LICENSE),
[License Scope](LICENSE_SCOPE.md), [Third-Party Notices](THIRD_PARTY_NOTICES.md),
and [Corresponding Source](CORRESPONDING_SOURCE.md).

Copyright in the original SPD code is held by Takayuki Watanabe. Historical
MIT permissions remain valid as described in `LICENSE_SCOPE.md`.

## Citation

No article DOI is currently supplied. Use [CITATION.cff](CITATION.cff), include
the exact release tag or commit used, and do not cite an unissued DOI.

## Contact

Report software issues through the repository’s GitHub issue tracker.
