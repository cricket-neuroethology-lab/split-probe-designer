# Environment setup

This document describes the recommended runtime environment for `split-probe-designer`.

## Supported platforms

- macOS
- Linux

Windows is not supported in this release.

## Recommended environment model

The standard deployment model for this project is:

1. Clone the repository
2. Create a dedicated conda environment from `environment.yml`
3. Activate that environment
4. Install `RNAstructure` separately if required by your workflow
5. Launch the application from the conda environment

## Repository

GitHub organization:

- `https://github.com/cricket-neuroethology-lab`

Repository URL should be inserted here once the repository is created.

## Conda environment

Create the environment from `environment.yml`:

```bash
conda env create -f environment.yml
conda activate split-probe-designer
```

If you prefer to specify the environment name explicitly:

```bash
conda env create -n split-probe-designer -f environment.yml
conda activate split-probe-designer
```

## What is installed through environment.yml

The conda environment is expected to provide the main runtime dependencies for the public workflow, including:

- Python 3.11
- PyQt5
- PyYAML
- SQLite
- Bowtie2
- BLAST+
- Primer3
- primer3-py
- ViennaRNA

In this context, ViennaRNA includes tools such as:

- `RNAfold`
- `RNAduplex`

## What is not installed through environment.yml

`RNAstructure` is not currently installed through `environment.yml`.

If your workflow requires RNAstructure-based evaluation, install it separately and configure its executable directory in the application.

## External tools

The public workflow may rely on the following tools, depending on which design and QC steps are used:

- Bowtie2
- BLAST+
- Primer3 / `primer3_core`
- primer3-py
- ViennaRNA (`RNAfold`, `RNAduplex`)
- RNAstructure (separate installation)

Not all tools are required for every operation, but they may be needed for off-target search or structure-related QC.

## Local application data

This application stores local state in the user data directory.

Examples include:

- local SQLite databases
- run history
- asset registry / asset store
- per-run output directories

These are created under the user environment at runtime. They are **not** intended to be tracked in Git or bundled as repository contents.

No separate database server is required.

## Public release policy

For GitHub release / repository distribution:

- Do not include user-specific run history
- Do not include local asset databases
- Do not include generated SQLite files
- Do not include large genome FASTA files, indices, or other large runtime artifacts unless they are intentional examples

Only source code, documentation, environment definitions, and intentionally provided example files should be included in the public repository.

## Launch

Run the GUI from the activated conda environment:

```bash
python3 scripts/launch_app.py
```

## Notes

- The application is intended for researchers in related fields, not as a general consumer application.
- Some legacy internal-only code paths may remain in the codebase, but they are not part of the supported public GUI workflow.
- If a required external tool is not detected, configure it through the application’s assets / external tools settings.
