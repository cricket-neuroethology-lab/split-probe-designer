# Environment Setup

This page is the concise environment reference for Split Probe Designer 2.0.0.
For first-run asset registration and operation, use the
[User Manual](user_manual.md).

## Qualification Status

The repository provides tooling for macOS Apple Silicon and Ubuntu desktop.
Automated source, offscreen GUI, and launcher checks have passed. Real native
desktop acceptance and installed 2.0.0 metadata checks remain pending until a
post-prerelease phase. Windows is not supported.

## Create the Conda Environment

From the repository root:

```bash
conda env create -f environment.yml
conda activate split-probe-designer
```

The environment definition supplies:

- Python 3.11
- PyQt 5.15 and SQLite
- Bowtie2 2.5.5
- BLAST+
- Primer3 2.6.1 and primer3-py 2.3.0
- ViennaRNA
- openpyxl 3.1 or later through `requirements.txt`

RNAstructure is optional and is not installed by `environment.yml`.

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
conda activate split-probe-designer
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

For a relocatable macOS bundle that carries the runtime Python source, use:

```bash
bash scripts/install_macos_launcher.sh --bundle-wheel /absolute/path/to/split_probe_designer-2.0.0-py3-none-any.whl
```

The relocatable bundle still requires the documented Conda environment and
external scientific tools. The rc3 application is unsigned and not notarized.

If a launcher fails, review `~/Library/Logs/SplitProbeDesigner/launcher.log`,
then activate the environment and use the source launch command above.

## Public Distribution Safety

Do not include user history, asset databases, genome FASTA files, generated
indexes, or run outputs in a public source archive. These are runtime data, not
repository content.
