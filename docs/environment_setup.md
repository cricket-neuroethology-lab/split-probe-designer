# Environment Setup

This page is the concise environment reference for Split Probe Designer 2.1.0.
For first-run asset registration and operation, use the
[User Manual](user_manual.md).

## Qualification Status

The v2.1.0 source, installed package metadata, scientific workflows, and native
desktop launcher are qualified on Apple Silicon macOS 14 or newer. The Ubuntu
x86_64 dependency set is pinned and solver-checked, but was not executed on an
Ubuntu host for this release. Windows is not supported.

## Create the Conda Environment

From the repository root:

```bash
conda env create -f environment.yml
conda activate split-probe-designer-v2.1.0
```

The environment definition supplies:

- Python 3.11
- PyQt 6.11 and SQLite
- Bowtie2 2.5.5
- BLAST+ 2.16.0
- Primer3 2.6.1 and primer3-py 2.3.0
- ViennaRNA 2.7.2
- openpyxl 3.1 or later through `requirements.txt`

RNAstructure is optional and is not installed by `environment.yml`.

For Ubuntu x86_64, use `environment-ubuntu-x86_64.yml`. It pins primer3-py
2.2.0, Primer3 2.6.1, Bowtie2 2.5.5, BLAST+ 2.17.0, ViennaRNA 2.7.2, and
openpyxl 3.1.5. The Ubuntu installer creates an isolated
`split-probe-designer-v2.1.0` environment and does not modify an existing
environment.

## Install RNAstructure for Structure QC

RNAstructure is an external runtime dependency when `rnastructure` is selected
as the Structure QC engine. It is not bundled in the wheel, sdist, or conda
environment. Obtain a supported Text Interfaces distribution or source archive
from the [RNAstructure download page](https://rna.urmc.rochester.edu/RNAstructureDownload.html).
The installation must provide:

- the `Fold` executable;
- the `efn2` executable; and
- the RNAstructure `data_tables` directory.

Use binaries built for the host architecture. In particular, an Intel-only
macOS distribution does not run natively on Apple Silicon. When compatible
binaries are unavailable, build the Text Interfaces from the official source
using RNAstructure's supplied build instructions. No system-wide installation
is required; a user-owned directory is supported.

Check the installation before registering it:

```bash
/absolute/path/to/RNAstructure/exe/Fold --version
/absolute/path/to/RNAstructure/exe/efn2 --version
export DATAPATH=/absolute/path/to/RNAstructure/data_tables
test -d "$DATAPATH"
```

For the GUI, choose `External Path` in `Assets / Settings`, then register the
absolute `Fold` and `efn2` paths and test both tools. For Headless CLI use,
provide those absolute paths in the frozen request's RNAstructure tool
identities. Set `DATAPATH` in the launching environment unless `data_tables`
is in RNAstructure's standard location relative to the executables. The
application validates the executables, their hashes, and the thermodynamic
table inventory and fails closed if they do not match the frozen request.

## Audit, Create, or Narrowly Repair

```bash
bash scripts/ensure_runtime_environment.sh
```

The helper audits the named environment. A ready environment is left
unchanged. Creation or a known narrow repair requires confirmation unless the
user explicitly supplies the non-interactive approval options. The helper
never installs conda, deletes an environment, or runs a blanket
`conda env update`.

Run `bash scripts/ensure_runtime_environment.sh --help` for the supported
options.

## Launch from Source

```bash
conda activate split-probe-designer-v2.1.0
python3 scripts/launch_app.py
```

The default local data root is `~/.split-probe-designer`. It contains the
asset store and run-history store unless the user chooses other paths under
`Assets / Settings` > `Storage`. No database server is required.

## Select the Environment in the Application

Environment creation and GUI selection are different operations.

1. Open `Assets / Settings`.
2. In `External Tools / Environment + Tool Paths / Status`, set
   `Resolution Mode` to `Conda Environment`.
3. Confirm `Conda Executable` and enter `Conda Environment Name`.
4. Optionally supply `Env Python Path (optional)`.
5. Click `Auto Detect` when appropriate, then `Test All`.
6. Review the tool statuses and click `Save`.

The GUI selects an existing environment; it does not create one.

## Optional User-Level Launchers

```bash
bash scripts/install_macos_launcher.sh
bash scripts/install_ubuntu_launcher.sh
```

The macOS installer supports `arm64` only and defaults to
`~/Applications/Split Probe Designer.app`. The Ubuntu installer writes only
under the current user's XDG data directories. Both call the environment audit
first and neither requires `sudo`.

If a launcher fails, activate the environment and use the source launch
command above. The Ubuntu environment and GUI were not natively executed for
this release.

## Public Distribution Safety

Do not include user history, asset databases, genome FASTA files, generated
indexes, or run outputs in a public source archive. These are runtime data, not
repository content.
