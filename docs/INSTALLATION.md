# Split Probe Designer 2.1.0 Installation

## Requirements

| Requirement | Supplied installer |
|---|---|
| Computer | Apple Silicon Mac |
| Operating system | macOS 14 or newer |
| Conda | Existing Anaconda or Miniconda installation |
| Build tools | Xcode Command Line Tools |
| Free disk space | At least 8 GiB |
| Administrator rights | Not required |

The installer does not install Conda and does not require internet access. It creates two private environments, one for SPD and one for PPLD, and leaves existing Conda environments unchanged.

## Install from Finder

1. Download `Split_Probe_Designer_v2.1.0_unified_installer_macOS_arm64.zip` and `SHA256SUMS.txt` from the v2.1.0 release.
2. In Terminal, from the download directory, verify the ZIP:

   ```sh
   shasum -a 256 -c SHA256SUMS.txt
   ```

3. Extract the ZIP and double-click **Install Split Probe Designer.command**.
4. Wait until the installer prints `READY` and Finder opens the installed Applications folder.
5. Open both applications from `~/Applications/Split Probe Designer 2.1.0/Applications`.

Do not move files out of the installed directory. The applications use launch metadata and private environments stored beside them.

## Conda discovery

The installer searches for `conda` on `PATH`, then checks `/opt/anaconda3`, `/opt/miniconda3`, `~/anaconda3`, and `~/miniconda3`. Other locations, including Miniforge, Mambaforge, and Homebrew paths, are not searched automatically.

For an installation from Terminal with Conda elsewhere, run the extracted Python installer and provide the exact executable:

```sh
python3 installer/install.py install \
  --conda /absolute/path/to/conda \
  --prefix "$HOME/Applications/Split Probe Designer 2.1.0"
```

## Security prompts

macOS may ask you to confirm that you want to open the downloaded installer. Approve only the downloaded file after verifying its checksum. Do not disable Gatekeeper. The installed applications are ad-hoc signed for bundle-integrity checks; they are not Developer ID signed and are not notarized. Exact first-open prompts can vary with macOS and download method.

## Verify the installation

Open each application, quit normally, and reopen it. For the command-line interface, run:

```sh
"$HOME/Applications/Split Probe Designer 2.1.0/bin/split-probe-headless" --identity
"$HOME/Applications/Split Probe Designer 2.1.0/bin/split-probe-headless" --help
```

The identity command must report a verified installed build. On first SPD launch, open **Assets / Settings → External Tools / Environment**, click **Test All**, review the statuses, and click **Save**. RNAstructure is optional and is not included. If selected, install official RNAstructure 6.6 separately and verify `Fold`, `efn2`, `bifold`, and the DNA parameter tables as described in [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md). RNAstructure **Test All** checks path existence only.

## PPLD installation and data

The same installer creates **Probe Plate Layout Designer.app** in its own environment. No manual interpreter selection is needed after a successful install. PPLD retains an independent GUI and stores history by default at `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`.

Use **Save Layout** to record an immutable layout snapshot. Use **Export...** separately to create Plate CSV, TSV, or XLSX files. History can reopen saved layouts read-only, create an editable copy, verify export events, restore soft-deleted records, and manage storage.

## Recovery and uninstall

The installer never overwrites an existing destination. If installation stops, retain the failed directory and log. Choose a new empty prefix in Terminal:

```sh
SPD_INSTALL_PREFIX="$HOME/Applications/Split Probe Designer 2.1.0 retry 2" \
  "/path/to/Install Split Probe Designer.command"
```

The Finder launcher always uses the default prefix; Terminal is required to select another prefix. If the install directory contains `PARTIAL_FAILED`, do not treat it as ready.

To remove an installation, use the installer’s quarantine uninstall command and the installation ID recorded in its receipt. This moves the installation to quarantine instead of deleting it directly:

```sh
python3 installer/install.py uninstall \
  --prefix "/absolute/path/to/installation" \
  --installation-id "ID-FROM-INSTALLATION-RECEIPT"
```

## Command-line tools

The installed public command is `<prefix>/bin/split-probe-headless`. The application bundle does not add it to your shell. Add `<prefix>/bin` to `PATH` or call the command by its full path. Verify `--identity`, top-level `--help`, `init --help`, and `design --help`. Successful design records with selected pairs automatically include Plate CSV, Export Manifest, and Export Provenance files. See [Headless Quick Start](HEADLESS_QUICK_START.md).

## Advanced: manual Python installation

Manual package installation does not create the macOS applications or the installer-managed environments. Install each supplied wheel into a separate user-owned Conda environment. SPD declares Python 3.10 or newer; the release was tested with Python 3.11. PPLD requires Python 3.11 or newer, PyQt6 6.6 or newer and below 7, and openpyxl 3.1 or newer.

```sh
python -m pip install /path/to/split_probe_designer-2.1.0-py3-none-any.whl
split-probe-headless --identity
split-probe-designer
```

In a separate environment:

```sh
python -m pip install /path/to/probe_plate_layout_designer-0.4.0-py3-none-any.whl
probe-plate-layout-designer
```

No unified installer is supplied for Intel Macs, Ubuntu, Windows, or other Linux systems. On Ubuntu, install the supplied SPD wheel only into an existing user-owned environment whose required dependencies and external tools are already available. The wheel exposes `split-probe-headless` under that environment's scripts directory, normally `<environment>/bin`. The entry point and parser were verified on macOS; native Ubuntu execution remains untested for this release. See the Ubuntu section of [Headless Quick Start](HEADLESS_QUICK_START.md).
