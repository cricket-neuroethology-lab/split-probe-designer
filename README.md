# split-probe-designer
<<<<<<< HEAD
=======
<<<<<<< HEAD
HCR ver3 probe designer
=======
>>>>>>> 911bb93 (Update public release to v1.1 with adapter provenance visibility improvements)

split-probe-designer is a PyQt-based desktop application for split-probe design workflows.  
It is intended to support target sequence management, asset configuration, design execution, result history browsing, reloading of previous runs, and FASTA / SVG export within a GUI environment.

This tool is primarily intended for researchers in related fields. Rather than optimizing for general consumer usability, it prioritizes reproducibility, result inspection, history tracking, and sequential batch execution in research workflows.

## Main features

- Loading and managing target sequences
- Managing design-related assets, including genome and adapter resources
- Checkbox-based target selection
- `Run Design` execution
- **Sequential separate-run** execution for multiple checked targets
  - If one target is checked, it behaves as an effective single run
  - If multiple targets are checked, they are executed sequentially as separate runs (`1 target = 1 run`)
- `Stop Run` / `Stop Batch`
- `Saved Results...` for browsing run history
- Batch-aware history visualization
- `Set Run ID` for reopening an existing run in the results view
- `Append Targets` for re-importing targets from a previous run
- FASTA export
- SVG export
- stacked SVG export

## Inputs

This application mainly works with the following inputs:

- **Target sequences**
- **Genome sequence of the target species**
- **Adapter + Spacer sequences**
  - Spacer regions are expected to be represented in **lowercase**

As part of design and QC workflows, the application is also intended to support off-target searches for the following sequence elements:

- **Hairpins**
- **Adapters**
- **Initiators**

This allows off-target assessment not only for the main target sequence itself, but also for auxiliary sequence elements used in probe design.

## Intended users

- Researchers working on molecular detection or probe design workflows
- Users comfortable with Python / conda environments and external bioinformatics tools
- Users who want GUI-based design assistance while still being able to inspect outputs and reuse saved runs in research workflows

This release is **not** intended as a general consumer application.  
Users are expected to be able to set up dependencies and external tools on their own.

## Supported platforms

- macOS
- Linux

Windows is not supported in this release.

## Current public scope

The following are considered part of the supported public workflow in this release:

- Loading target sequences
- Registering genome and adapter assets
- Checkbox-based target selection
- `Run Design`
- Sequential separate-run execution for multiple checked targets
- Browsing history via `Saved Results...`
- `Set Run ID`
- `Append Targets`
- FASTA / SVG / stacked SVG export

The following are **not** part of the supported public scope of this release:

- Future planned features
- Experimental UI elements
- Legacy internal-only paths that are not exposed through the GUI
- Auxiliary implementations whose behavior is not yet considered stable public API

Even if older code paths or future-facing implementations remain in the codebase, they should not be considered part of the supported GUI workflow.

## Requirements

### Python / conda

- Python 3
- A conda-based environment is assumed
- Environment setup should be performed using `environment.yml`

In practice, the recommended Python version should match the dependency set and external tools used in the workflow.

### Python packages

At minimum, PyQt5 is required for the GUI.  
Additional Python packages are needed for internal processing, export, and run-history management.

Install the Python dependencies through the conda environment defined in `environment.yml`.

### External tools

The standard conda environment for this project is expected to include:

- Bowtie2
- BLAST+
- Primer3
- primer3-py
- ViennaRNA

In this context, ViennaRNA includes tools such as:

- `RNAfold`
- `RNAduplex`

`RNAstructure` is **not** installed through `environment.yml` and must be installed separately when required by the workflow.

Not all external tools are required for every operation, but they may be needed depending on the design, QC, and off-target checks being performed.  
In particular, workflows involving off-target checks or structural evaluation of hairpins, adapters, and initiators may require the corresponding tools to be installed and properly configured.

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/cricket-neuroethology-lab/split-probe-designer
cd split-probe-designer
```

### 2. Create the conda environment

Create the environment from `environment.yml`:

```bash
conda env create -f environment.yml
conda activate split-probe-designer
```

If you prefer to specify the environment name explicitly, you may also use:

```bash
conda env create -n split-probe-designer -f environment.yml
conda activate split-probe-designer
```

### 3. Install RNAstructure separately if needed

`RNAstructure` is not currently installed via `environment.yml`.  
If your workflow requires RNAstructure-based evaluation, install it separately and configure its executable directory in the application.

## Launch

```bash
python3 scripts/launch_app.py
```

On first launch, local application data directories and the run-history database may be created automatically.

## About Assets

Before running a design workflow, the necessary resources must be registered and managed as **Assets**.  
At minimum, users are expected to configure resources such as:

- Genome sequence of the target species
- Adapter + Spacer sequences
- Additional sequence resources or external tool settings as needed

Spacer regions are expected to be represented in **lowercase**.  
Depending on the off-target search configuration, the workflow may also involve checks against hairpins, adapters, and initiators.

## Basic workflow

1. Register the required Assets
   - Register the genome sequence of the target species
   - Register the adapter + spacer sequences
   - Verify any related sequence assets or external tool settings as needed

2. Load target sequences

3. Review the target table

4. Select the targets to be processed using the checkboxes

5. Select the **target-species genome** to be used for the run

6. Select the **adapter + spacer sequence set** to be used

7. Click `Run Design`
   - If only one target is checked, the behavior is effectively a single run
   - If multiple targets are checked, they are executed sequentially as separate runs (`1 target = 1 run`)

8. Use `Stop Run` or `Stop Batch` if needed

9. Open `Saved Results...` to browse completed runs

10. Use `Set Run ID` to reopen a run in the results view

11. Use `Append Targets` to re-import target sets from a previous run

12. Export FASTA / SVG / stacked SVG as needed

## Saved Results and batch behavior

If multiple targets are checked when `Run Design` is executed, each target is processed as a **separate run**, executed sequentially.

This means completed runs can be inspected before the entire batch has finished.  
`Saved Results...` displays batch-associated runs as grouped history entries, and each run can be reopened independently because the workflow stores them as separate runs (`1 target = 1 run`).

## Outputs

The application handles at least the following kinds of outputs:

- Per-run input files
  - for example, target metadata and run context files
- Result tables
- FASTA export
- SVG export
- stacked SVG export

For batch execution, each run has its own output directory.

## Data locations

Run history and local application data are stored in user-level application data directories.  
Local application state is managed through SQLite databases created under the user data directory. No separate database server is required.

Run history, saved results, and output directories should remain accessible across sessions.

## Known limitations

- Windows is not supported
- External tools must be installed separately or resolved through the conda environment
- `RNAstructure` must currently be installed separately
- Some internal-only legacy implementations may still remain in the codebase
- UI details and output formats may still evolve as the application is further cleaned up
- This is not intended as a fully supported consumer-grade application

## Troubleshooting

### The application launches but runs do not start
Check:

- external tool path resolution
- the conda environment
- permissions for history DB creation and output directory creation

### Saved Results appears empty
Check:

- whether runs actually completed successfully
- whether the history DB was updated
- whether the wrong `Run ID` is being referenced

### I want to stop a batch run before it finishes
Use `Stop Batch` while the batch is running.  
This stops the currently active run and cancels the remaining queued runs.

### Off-target searches or structural evaluation are not behaving as expected
Check the installation and path settings for the relevant tools, such as:

- Bowtie2
- BLAST+
- Primer3 / `primer3_core`
- primer3-py
- ViennaRNA (`RNAfold`, `RNAduplex`)
- RNAstructure

## Release status

This is a public release intended for researchers in related fields.  
It is suitable for research-oriented use, but should not be interpreted as a fully frozen or broadly supported end-user application release.

## License

This project is released under the MIT License. See `LICENSE` for details.

## Citation / Acknowledgment

If you use this repository in research workflows, please acknowledge or cite the repository appropriately.

If a related methods paper, application note, or project-specific publication is available, please cite that publication in addition to the repository when appropriate.

At minimum, users are encouraged to include:

- the repository name: `split-probe-designer`
- the GitHub organization: `cricket-neuroethology-lab`
- the repository URL:
  `https://github.com/cricket-neuroethology-lab/split-probe-designer`

If you adapt this code for derived tools or internal pipelines, please retain clear attribution to the original repository.
<<<<<<< HEAD
=======
>>>>>>> 1418841 (Initial public release v1)
>>>>>>> 911bb93 (Update public release to v1.1 with adapter provenance visibility improvements)
