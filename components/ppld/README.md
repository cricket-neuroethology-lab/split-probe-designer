# Probe Plate Layout Designer 0.4.0

Probe Plate Layout Designer (PPLD) imports one or more compatible probe FASTA
files, preserves record order, validates complete P1/P2 pairs, places pairs
automatically on 96-well plates, and exports Plate CSV, TSV, or XLSX files. It
is a separate companion application with its own environment and history
database.

## Installation

The public source release does not bundle Python, Conda packages, Qt, PyQt, or another prebuilt runtime. Create a separate Conda environment with network access to the configured channels, install the declared dependencies from their normal distribution sources, and then install the PPLD wheel or source tree. RNAstructure configuration belongs to SPD and does not change the independent PPLD workflow.

For advanced manual installation, use Python 3.11 or newer and install the supplied wheel in a separate environment:

```sh
python -m pip install /path/to/probe_plate_layout_designer-0.4.0-py3-none-any.whl
probe-plate-layout-designer
```

PPLD requires PyQt6 6.6 or newer and below 7, and openpyxl 3.1 or newer.

## Known limitation

On some native macOS/Qt6 configurations, moving the pointer directly between
paired wells may leave the previous arm's hover details visible until the
pointer leaves and re-enters the plate. This presentation issue does not change
the saved layout, well assignments, validation, or exported files.

## Workflow

1. Choose **Import FASTA...** and select one or more UTF-8 FASTA files.
2. Review orientation, allocation, spanning, and naming options.
3. Choose **Validate** and inspect the plate preview.
4. Choose **Save Layout** to store an immutable layout snapshot.
5. Choose **Export...** separately to write plate files.
6. Use **History** to reopen saved layouts, create editable copies, verify exports, and manage soft-deleted records.

PPLD supports multiple plates, multiple FASTA inputs, P2-first records, and same-gene arm interleave. Arm interleave across different genes is refused. It does not support manual well movement. Existing output directories are not overwritten.

History is stored at `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3` unless `PPLD_HISTORY_DB` selects another absolute path.

See the [PPLD User Manual](docs/USER_MANUAL.md), [license scope](LICENSE_SCOPE.md), and [GPL-3.0-only license](LICENSE). Third-party dependencies retain their original licenses.
