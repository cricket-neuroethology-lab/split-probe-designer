# Probe Plate Layout Designer 0.4.0

Probe Plate Layout Designer (PPLD) imports one or more compatible probe FASTA files, preserves record order, validates complete P1/P2 pairs, places pairs automatically on 96-well plates, and exports Plate CSV, TSV, or XLSX files. It is bundled with Split Probe Designer 2.1.0 as a separate application with its own environment and history database.

## Install on macOS

Use the SPD 2.1.0 unified installer. After it reports `READY`, open **Probe Plate Layout Designer.app** from `~/Applications/Split Probe Designer 2.1.0/Applications`. No manual Python path or environment configuration is needed for an installer-managed copy. RNAstructure configuration belongs to SPD and does not change the independent PPLD workflow.

For advanced manual installation, use Python 3.11 or newer and install the supplied wheel in a separate environment:

```sh
python -m pip install /path/to/probe_plate_layout_designer-0.4.0-py3-none-any.whl
probe-plate-layout-designer
```

PPLD requires PyQt6 6.6 or newer and below 7, and openpyxl 3.1 or newer.

## Workflow

1. Choose **Import FASTA...** and select one or more UTF-8 FASTA files.
2. Review orientation, allocation, spanning, and naming options.
3. Choose **Validate** and inspect the plate preview.
4. Choose **Save Layout** to store an immutable layout snapshot.
5. Choose **Export...** separately to write plate files.
6. Use **History** to reopen saved layouts, create editable copies, verify exports, and manage soft-deleted records.

PPLD supports multiple plates, multiple FASTA inputs, P2-first records, and same-gene arm interleave. Arm interleave across different genes is refused. It does not support manual well movement. Existing output directories are not overwritten.

History is stored at `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3` unless `PPLD_HISTORY_DB` selects another absolute path.

See the [PPLD User Manual](docs/USER_MANUAL.md) and the repository [MIT License](LICENSE).
