# Split Probe Designer 2.1.0

Split Probe Designer (SPD) designs paired target-binding arms for split-initiator HCR probes. Probe Plate Layout Designer (PPLD) 0.4.0 is bundled as a separate companion application. SPD exports probe FASTA; PPLD preserves FASTA record order while placing complete P1/P2 pairs on one or more 96-well plates and exporting plate files.

## Install on macOS

The formal public distribution uses a thin Conda-based installation model. It requires network access, an existing Anaconda or Miniconda installation, Xcode Command Line Tools on macOS, and sufficient disk space for environments obtained from the configured upstream channels. Public installer archives must not contain Conda package archives, dependency wheel caches, or prebuilt third-party runtime environments.

1. Download an explicitly qualified source package or thin installer and its SHA-256 manifest from the applicable release. The legacy bundled v2.1.0 unified installer is preserved for private audit history but is not a qualified public distribution asset.
2. Verify the archive against its published SHA-256 value, then extract it.
3. Follow the instructions supplied with that specific qualified artifact. Do not substitute the excluded legacy bundled installer.

The current public-release candidate includes source artifacts and dependency locks. A formal thin installer must be published only after its own artifact and platform qualification is complete; this README does not represent the excluded legacy bundled installer as qualified.

See the [installation guide](docs/INSTALLATION.md) for Conda discovery, verification, recovery, and advanced package installation.

## First run

In SPD, open **Assets / Settings**. Configure the externally installed tool paths, click **Test All**, then **Save**. Register the intended genome FASTA, build its Bowtie2 index and BLAST database, register an adaptor pair, and confirm that both resources are enabled before designing. Imported adaptor FASTA records start as Kind **Other**; assign **5' adaptor** and **3' adaptor** manually with **Apply Kind** or **Save Selected**. The terminal spacer is exactly two lowercase bases: at the end of a 5′ adaptor and the start of a 3′ adaptor.

Load target FASTA on **Run Setup**, review **Design Parameters...**, run the design, inspect the final selected pairs, and export FASTA. Open PPLD, choose **Import FASTA...**, validate the layout, choose **Save Layout**, and use **Export...** to create Plate CSV, TSV, or XLSX files. Saving a layout and exporting plate files are separate operations.

## Headless operation

After installing the SPD package in a qualified environment, use its `split-probe-headless` entry point. In SPD, choose **CLI Batch Design → Export Settings...** to save `spd_config.json`, then run:

```sh
split-probe-headless design \
  --config spd_config.json \
  --fasta target_a.fa target_b.fa \
  --output results
```

The command accepts one or more FASTA files, processes records sequentially, and writes per-record results plus `batch_summary.json`. A successful record with selected pairs also receives `native.fa`, Plate CSV, Export Manifest, and Export Provenance files. Put all input files after one `--fasta`; repeating the option keeps only the final group. Headless results are not automatically registered in the GUI SQLite history. No stable public Python API is advertised. See the [Headless Quick Start](docs/HEADLESS_QUICK_START.md) for equally detailed macOS and Ubuntu workflows and [manual Chapter 8](docs/USER_MANUAL.md#chapter-8-headless-operation-and-automation).

## Platform status

| Platform | Distribution status |
|---|---|
| Apple Silicon macOS 14+ | Source/PPLD dependency-lock qualification completed; no bundled unified installer is qualified for public distribution |
| Intel macOS | Installer does not support this architecture |
| Ubuntu and other Linux | Solver/download lock qualification completed for Ubuntu x86_64; native Ubuntu execution was not tested for this release |
| Python 3.11 | Used by the supplied environments |
| Python 3.10 | Declared by SPD package metadata, but not tested for this release |

## Documentation

- [Installation](docs/INSTALLATION.md)
- [Integrated user manual](docs/USER_MANUAL.md)
- [Headless Quick Start](docs/HEADLESS_QUICK_START.md)
- [Adaptor and RNAstructure setup](docs/ADAPTOR_AND_RNASTRUCTURE_SETUP.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Release notes](docs/RELEASE_NOTES_v2.1.0.md)
- [PPLD user manual](components/ppld/docs/USER_MANUAL.md)
- [Changelog](CHANGELOG.md)

## Scientific limitations

Specificity and structure results depend on the selected references, indexes, tools, versions, and parameters. They are computational predictions rather than experimental validation. Adaptor registration checks format and identity; it does not establish biological suitability. Review sequences and controls before ordering or experimentation.

## License and support

The current SPD and PPLD application source is distributed under [GPL-3.0-only](LICENSE), as authorized by the copyright owner Takayuki Watanabe. This change does not revoke historical MIT grants or alter old commits, tags, or source archives. Third-party code and dependencies retain their original licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Report reproducible problems through the repository issue tracker with the application version, operating system, tool versions, and a minimal non-sensitive example.
