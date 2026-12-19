# Installing Split Probe Designer v2.0.0

## Supported configuration

The qualified configuration is Apple Silicon macOS 14 or newer with Python 3.11 and the supplied
Conda environment definition. Ubuntu x86_64 native qualification is pending. Intel macOS and
Windows are not supported for this release.

Installation requires network access and an existing Anaconda, Miniconda, or compatible Conda
installation. Xcode Command Line Tools are required on macOS. No administrator access is needed
when the environment and source are stored in user-owned locations.

## Download and verify

From the SPD v2.0.0 GitHub Release, download:

- `split-probe-designer-2.0.0-source-63863c3.tar.gz`
- `SHA256SUMS.txt`

Calculate the archive hash and compare it with the matching manifest entry:

```bash
shasum -a 256 split-probe-designer-2.0.0-source-63863c3.tar.gz
```

The release archive contains SPD source, environment definitions, application resources, and
installation/launcher scripts. It does not contain Python, Conda package archives, Qt/PyQt
runtimes, primer3-py, or scientific executables.

## Install the macOS launcher

```bash
tar -xzf split-probe-designer-2.0.0-source-63863c3.tar.gz
cd split-probe-designer-2.0.0
bash scripts/install_macos_launcher.sh
```

The installer audits the `split-probe-designer` environment, asks before creating it when it is
missing, and creates `~/Applications/Split Probe Designer.app` only after the environment reports
ready. The first environment creation downloads dependencies from the configured channels. The
installer does not download Conda itself and does not require administrator access.

Do not use `--no-deps`, substitute unreviewed versions, or continue after a dependency-resolution
error. For a manual source launch instead of the macOS application launcher:

```bash
conda env create -f environment.yml
conda activate split-probe-designer
python3 scripts/launch_app.py
```

## First launch

Open **Assets / Settings → External Tools / Environment**, choose the externally installed tools,
click **Test All**, review the reported versions and paths, and save the settings. Register a
reference-genome FASTA, build its Bowtie2 and BLAST databases, and configure an adaptor pair before
starting a design.

RNAstructure is optional and is not installed by the SPD environment. If used, install the
official RNAstructure 6.6 distribution separately and configure `Fold`, `efn2`, `bifold`, and the
DNA parameter tables as described in
[Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md).

## Command-line use

With the environment active:

```bash
split-probe-headless --help
split-probe-headless design --help
```

If the command is unavailable in a source-only environment, install the supplied v2.0.0 wheel in
that environment or follow the launcher instructions included with the Release. See
[Headless Quick Start](HEADLESS_QUICK_START.md).

## PPLD companion application

PPLD 0.4.0 source is included in `components/ppld/`. It uses a separate PyQt6 environment and is
not installed automatically by the SPD environment. Advanced users can install its qualified
wheel in a separate Python 3.11 environment:

```bash
python -m pip install /path/to/probe_plate_layout_designer-0.4.0-py3-none-any.whl
probe-plate-layout-designer
```

No new standalone PPLD native installer is part of this release.

## Updating and removal

Keep release environments separate. To update, create a new environment from the new release
rather than changing the validated environment in place. To remove this installation, deactivate
the environment, remove it with Conda, and remove the extracted source directory only after
preserving any research records and exported files stored there.
