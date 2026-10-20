# Split Probe Designer 2.1.0

Split Probe Designer (SPD) designs paired target-binding arms for split-initiator HCR probes. Probe Plate Layout Designer (PPLD) 0.4.0 is bundled in the v2.1.0 release as a separate companion application that preserves validated FASTA record order while arranging complete P1/P2 pairs on 96-well plates and producing vendor-neutral plate files.

## Features

**SPD** imports target FASTA, applies fixed- or variable-length arm constraints, screens specificity with Bowtie2 and BLASTN, evaluates secondary structure with RNAfold or RNAstructure, selects non-overlapping probe pairs, saves results, and exports FASTA plus provenance. Its Plate Export command produces Plate CSV/TSV/XLSX files, an Export Manifest, and Export Provenance.

**PPLD** imports one or more compatible probe FASTA files, validates complete P1/P2 pairs, preserves record order, allocates pairs automatically across one or more 96-well plates, previews layouts, saves layout snapshots, and maintains layout and export history with soft deletion and storage management. The GitHub release contains independent SPD and PPLD Python packages and separate macOS applications; each keeps its existing GUI and data workflow.

## Typical workflow

1. Install SPD and its Conda environment, then configure external scientific tools.
2. Register and select an adaptor pair in **Assets / Settings**.
3. Load target FASTA on **Run Setup**, review **Design Parameters...**, and run the design.
4. Review final selected pairs on **Results / Viewer** and export FASTA.
5. Import the FASTA into PPLD, validate the automatic layout, then save and export plate files.

## Platforms and installation

The RC4 baseline was qualified on Apple Silicon macOS with Python 3.11. The Python package supports Python 3.10 and 3.11; Ubuntu installation is source/package based and has not received the same native-GUI qualification as macOS. The macOS applications are ad-hoc signed for bundle integrity, but not Developer ID signed or notarized. See [Installation](docs/INSTALLATION.md) before first launch.

## Quick start

After installing the package in the prepared Conda environment:

```sh
split-probe-designer
split-probe-headless --identity
split-probe-plate-export --help
```

The bundled PPLD Python package starts with:

```sh
probe-plate-layout-designer
```

The GUI entry point in 2.1.0 is a packaging correction and does not change the design algorithms.

## Headless Operation

Wheel installations expose `split-probe-headless` for sequential automated design and `split-probe-plate-export` for vendor-neutral plate files. In Run Configuration, choose **CLI Batch Design → Export Settings...** to save the current effective scientific settings as `spd_config.json`, then run `split-probe-headless design --config spd_config.json --fasta targets.fa --output results/`. Multiple FASTA files and multiple records are supported. Batch results are written to per-record files and `batch_summary.json`; they are not automatically added to the SQLite GUI history. The macOS `.app` does not install shell commands, and no stable Python API is advertised. See the [Headless Quick Start](docs/HEADLESS_QUICK_START.md) and [manual Chapter 8](docs/USER_MANUAL.md#chapter-8-headless-operation-and-automation).

## Bundled applications

The v2.1.0 release provides **Split Probe Designer.app** and **Probe Plate Layout Designer.app** as separate launchable applications in one macOS archive. Python users install both supplied wheels to obtain the `split-probe-designer`, `split-probe-headless`, and `probe-plate-layout-designer` commands. Export probe FASTA from SPD, then import it into PPLD to create and save one or more 96-well layouts and export Plate CSV files.

The PPLD macOS launcher uses a `probe-plate-layout-designer` or `ppld` Conda environment from a common Anaconda/Miniconda location. A custom interpreter can be selected with the documented `python_path.txt` file; see [Installation](docs/INSTALLATION.md).

## Documentation

- [Integrated user manual](docs/USER_MANUAL.md)
- [Installation guide](docs/INSTALLATION.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Release notes](docs/RELEASE_NOTES_v2.1.0.md)
- [Changelog](CHANGELOG.md)

## Scientific limitations

Specificity screens depend on the selected references, indexes, tools, versions, and search parameters. Returned Bowtie2 and BLASTN evidence is heuristic and does not prove exhaustive absence of off-target binding. Thermodynamic and secondary-structure calculations are computational predictions, not experimental validation. Adaptor registration validates data shape and identity; it does not establish biological suitability. Review sequences and controls before ordering or experimentation.

## Citation, license, and support

When reporting work, cite *Split Probe Designer*, the exact software version, and the repository URL. Use a project citation or DOI only if the project later publishes one; none is claimed here. The software is distributed under the [MIT License](LICENSE). Report reproducible problems through the repository issue tracker, including application version, operating system, relevant tool versions, and a minimal non-sensitive example.
