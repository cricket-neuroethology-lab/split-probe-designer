# Installation Guide

## Supported platforms

The qualified desktop target for SPD v2.1.0 is Apple Silicon macOS 14 or
newer. An Ubuntu x86_64 thin installer is included with a solver-checked,
research-aligned environment definition; native Ubuntu execution was not
performed for this release.

SPD and PPLD both use PyQt6, but retain separate environments and package
lifecycles. Do not merge the environments without separate qualification.

## Verify the release

Download the source archive and `SHA256SUMS.txt` from the same GitHub Release.
From the download directory, run:

```bash
shasum -a 256 -c SHA256SUMS.txt       # macOS
sha256sum -c SHA256SUMS.txt           # Ubuntu
```

Do not install an archive that fails verification.

## macOS — SPD

Requirements: Apple Silicon, Conda or a compatible implementation, network
access for the first environment solve, and Xcode Command Line Tools.

```bash
tar -xzf split-probe-designer-2.1.0-source.tar.gz
cd split-probe-designer-2.1.0
bash scripts/install_macos_launcher.sh
```

The installer prepares or checks the `split-probe-designer-v2.1.0` environment and
creates `~/Applications/Split Probe Designer.app`. It does not use `sudo`.

## macOS — PPLD

Create a separate environment, install the included component, and create the
launcher:

```bash
conda create -n probe-plate-layout-designer python=3.11 'pyqt>=6.6,<7' 'openpyxl>=3.1,<4' pip
conda run -n probe-plate-layout-designer python -m pip install ./components/ppld
conda run -n probe-plate-layout-designer python components/ppld/scripts/create_macos_app.py \
  --python "$CONDA_PREFIX/envs/probe-plate-layout-designer/bin/python" \
  --destination "$HOME/Applications/Probe Plate Layout Designer.app"
```

If the Conda installation is not under the active environment's parent,
replace the `--python` value with the absolute interpreter reported by
`conda run -n probe-plate-layout-designer python -c 'import sys; print(sys.executable)'`.

## Ubuntu x86_64 — SPD

Requirements: Conda or a compatible implementation, network access for the
first environment solve, and a graphical desktop.

```bash
bash scripts/install_ubuntu_launcher.sh --yes --non-interactive
```

The installer creates the isolated `split-probe-designer-v2.1.0` environment
from `environment-ubuntu-x86_64.yml` when it is missing. It never repairs or
updates an existing environment. The pinned versions are primer3-py 2.2.0,
Primer3 2.6.1, Bowtie2 2.5.5, BLAST+ 2.17.0, and ViennaRNA 2.7.2.

These packages were confirmed available and jointly solvable for Linux x86_64.
The resulting environment and GUI were not executed on an Ubuntu host for this
release.

For PPLD, create its separate environment as above and run
`conda run -n probe-plate-layout-designer probe-plate-layout-designer`.
PPLD desktop integration was not natively executed on Ubuntu for this release.

## Updating and reinstalling

Keep the existing research stores in place. Re-run the appropriate installer
from the new verified source directory. The installers own launchers, desktop
entries, icons, and environment configuration; they do not own research
history, registered genomes, reference indexes, results, exports, or unrelated
files.

Changing the source directory can invalidate a thin launcher's recorded source
path. Reinstall the launcher after moving the source tree.

## Uninstalling

```bash
bash scripts/uninstall_macos_launcher.sh
bash scripts/uninstall_ubuntu_launcher.sh
```

Run only the command for the current operating system. Normal uninstall removes
launcher-owned files only. It intentionally retains Conda environments, SPD
research data, PPLD history, logs, registered genomes, indexes, results, and
exports. Back up these stores before manual deletion. No user-data deletion
command is supplied by this release.

Default data locations include `~/.split-probe-designer` for SPD and
`~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`
for PPLD on macOS. User-selected SPD storage paths remain authoritative.
