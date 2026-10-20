# Split Probe Designer 2.1.0 Installation

## Platform status

| Platform | Status | Method |
|---|---|---|
| Apple Silicon macOS, Python 3.11 | Tested RC4 baseline | ad-hoc signed, non-notarized `.app` candidate or wheel in the prepared Conda environment |
| Ubuntu Linux, Python 3.11 | Supported package workflow; native GUI qualification pending | wheel/sdist in a user-owned Conda environment |
| Python 3.10 | Package metadata supported; less native coverage | wheel/sdist |
| Intel macOS, Windows, other Linux | Not verified for this release preparation | no claim |

## macOS Apple Silicon

The staged release includes an ad-hoc signed, non-notarized `.app` candidate. It uses an existing Conda environment and external scientific tools; it is not a fully self-contained scientific runtime. Verify the artifact SHA256 before copying it. Open it from Finder. macOS may report an unidentified developer. Use the normal Finder/System Settings approval for that specific app if you trust its source; do not disable Gatekeeper or other security controls.

For package installation, create or select a user-owned Conda environment that satisfies `environment.yml`, then install the verified wheel:

```sh
python -m pip install /path/to/split_probe_designer-2.1.0-py3-none-any.whl
split-probe-designer
```

Configure **Assets / Settings → External Tools / Environment**, click **Auto Detect**, then **Test All** and **Save**.

## Ubuntu Linux

No universal Ubuntu installer is supplied. Install Miniconda/Anaconda through your organization’s approved method, create a user-owned environment from `environment.yml`, and install the verified wheel or sdist. A typical package step is:

```sh
python -m pip install /path/to/split_probe_designer-2.1.0-py3-none-any.whl
split-probe-designer
```

A graphical desktop, Qt-compatible display, and the external executables required by the selected workflow are necessary. Desktop menu integration is not installed by the Python package; create a local desktop entry only according to your desktop administrator’s policy. Ubuntu GUI and scientific native execution remain less verified than the Apple Silicon macOS baseline.

## Headless installation requirements

Headless commands are available from wheel/sdist installations, not from the Finder `.app` alone. After package installation, verify `split-probe-headless --help`, `split-probe-headless --identity`, and `split-probe-plate-export --help`. The same Conda environment must contain the required Python dependencies and scientific executables. A design needs Bowtie2, BLASTN, `primer3_core`, and—according to the captured structure mode—`RNAfold` or RNAstructure `Fold` plus `efn2`. All executable and reference/index bytes must match the request snapshot.

The release contains separate SPD 2.1.0 and PPLD 0.4.0 Python wheels. Install both wheels into their documented environments; their GUI entry points are `split-probe-designer` and `probe-plate-layout-designer`. The macOS application ZIP provides **Split Probe Designer.app** and **Probe Plate Layout Designer.app** as two clear Finder launch paths with their approved icons.

The SPD package includes the shared `SPD_USER_CONFIG_V1` template. Generate it with `split-probe-headless init --output spd_config.json`, or choose **CLI Batch Design → Export Settings...** in the GUI. Run `split-probe-headless design --config spd_config.json --fasta targets.fa --output results/`. The user configuration does not bundle reference files or tools, so update absolute paths when moving between macOS and Ubuntu. Headless results are files and are not automatically registered in SQLite history. No public Python API is installed. See [Headless Quick Start](HEADLESS_QUICK_START.md).

## PPLD

PPLD 0.4.0 is bundled in the SPD 2.1.0 GitHub release as an independent Python package and a separate macOS application. Install the supplied `probe-plate-layout-designer` wheel in its own environment, then run:

```sh
probe-plate-layout-designer
```

The two wheels remain independent so their PyQt runtimes and application data stay isolated. Installing the SPD wheel alone does not install PPLD; obtain both artifacts from the same v2.1.0 release or use the two Finder launch paths in the macOS archive.

The published **Probe Plate Layout Designer.app** resolves a Python environment named `probe-plate-layout-designer` or `ppld` under common Anaconda/Miniconda locations. For a differently named or located environment, create this UTF-8 text file containing the absolute path to that environment's Python executable:

```text
~/Library/Application Support/Probe Plate Layout Designer/python_path.txt
```

The selected interpreter must already contain the supplied PPLD 0.4.0 wheel and its declared dependencies. This configuration changes only the launch path; PPLD continues to use its own GUI, history database, and layout workflow.
