#!/usr/bin/env python3
"""Convert split-probe-designer HCR probe FASTA export(s) into an IDT
96-well plate ordering output (XLSX workbook, or one CSV/TSV file per
plate) plus a manifest CSV.

Thin CLI wrapper: all logic lives in
src/split_probe_designer/export/idt_plate/.

--output is a filename STEM -- do not include a file extension. The
actual filename(s) depend on --format (default: xlsx):

  --format xlsx (needs openpyxl):
    <output>.xlsx

  --format csv / --format tsv (stdlib csv only, no extra dependency):
    <output>_Plate_01.csv, <output>_Plate_02.csv, ...

Every format also writes <output>_manifest.csv (identical regardless of
format).

Examples
--------
python scripts/split_probe_fasta_to_idt_plate.py \\
    geneA.fasta geneB.fasta geneC.fasta \\
    --format xlsx --output HCR_IDT

python scripts/split_probe_fasta_to_idt_plate.py \\
    geneA.fasta geneB.fasta \\
    --format csv --output HCR_IDT

python scripts/split_probe_fasta_to_idt_plate.py \\
    --input-dir ./probe_fastas \\
    --glob "*.fasta" \\
    --format tsv --output HCR_IDT

python scripts/split_probe_fasta_to_idt_plate.py \\
    geneA.fasta geneB.fasta \\
    --output HCR_IDT \\
    --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import traceback
from pathlib import Path

# [P0003] begin
REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from split_probe_designer.provenance import ProvenanceError, file_identity, record_export, export_source_identity

# [P326D] This top-level import must stay openpyxl-free: `--format csv`/
# `tsv` runs (and this module's own import) must succeed without
# openpyxl installed. write_idt_workbook (XLSX-only, needs openpyxl) is
# imported lazily below, only inside the `--format xlsx` branch.
from split_probe_designer.export.idt_plate import (  # noqa: E402
    DELIMITED_FORMATS,
    IdtPlateContractError,
    TargetGroup,
    WellAssignment,
    assign_unique_sequence_names,
    assign_wells,
    group_by_target,
    manifest_output_path,
    pair_oligos,
    parse_split_probe_fasta,
    write_idt_delimited,
    write_manifest_csv,
)
# [P0003] end

OUTPUT_FORMATS = ("xlsx", *DELIMITED_FORMATS)

_PLATE_NUMBER_PATTERN = re.compile(r"(\d+)$")


def _natural_sort_key(path: Path) -> list[object]:
    chunks = re.split(r"(\d+)", path.name)
    return [int(chunk) if chunk.isdigit() else chunk.lower() for chunk in chunks]


def _resolve_input_files(args: argparse.Namespace) -> list[Path]:
    if args.input_dir:
        directory = Path(args.input_dir)
        if not directory.is_dir():
            raise SystemExit(f"--input-dir is not a directory: {directory}")
        matches = sorted(directory.glob(args.glob), key=_natural_sort_key)
        if not matches:
            raise SystemExit(f"No files matched --glob {args.glob!r} under {directory}")
        return matches
    if not args.fasta_files:
        raise SystemExit("Provide FASTA files positionally, or use --input-dir/--glob.")
    return [Path(path) for path in args.fasta_files]


def build_target_groups(fasta_paths: list[Path], *, source_identities: list[dict] | None = None) -> list[TargetGroup]:
    """Parse + pair + group every input file, independently.

    Pairing and grouping are scoped per source FASTA file (never merged
    across files, even for a repeated target_label -- see P326A/P326B-3's
    own (source_fasta, target_label) key), then concatenated in the
    caller-given file order.
    """

    all_groups: list[TargetGroup] = []
    for path in fasta_paths:
        if not path.is_file():
            raise IdtPlateContractError(f"Input FASTA not found: {path}")
        raw_data = path.read_bytes()
        text = raw_data.decode("utf-8")
        source_fasta = str(path)
        # Decode only a checksum-bound explicit new native header contract;
        # historical plain headers retain their exact existing interpretation.
        identity = export_source_identity(path)
        if hashlib.sha256(raw_data).hexdigest() != identity["sha256"]:
            raise ProvenanceError("Source FASTA changed between snapshot and provenance validation")
        if source_identities is not None:
            source_identities.append(identity)
        sidecar = path.with_suffix(path.suffix + ".provenance.json")
        contract = json.loads(sidecar.read_text()).get("header_contract") if identity["linkage_status"] == "CAPTURED" else None
        oligos = parse_split_probe_fasta(text, source_fasta=source_fasta, header_contract=contract)
        pairs = pair_oligos(oligos, source_fasta=source_fasta)
        all_groups.extend(group_by_target(pairs, source_fasta=source_fasta))
    return all_groups


def _plate_sort_key(plate_name: str) -> int:
    match = _PLATE_NUMBER_PATTERN.search(plate_name)
    return int(match.group(1)) if match else 0


def print_dry_run_summary(target_groups: list[TargetGroup], assignments: list[WellAssignment]) -> None:
    by_plate: dict[str, list[WellAssignment]] = {}
    for assignment in assignments:
        by_plate.setdefault(assignment.plate, []).append(assignment)

    for plate_name in sorted(by_plate, key=_plate_sort_key):
        print(plate_name)
        plate_assignments = by_plate[plate_name]

        target_keys_in_order: list[tuple[str, str]] = []
        columns_by_target: dict[tuple[str, str], set[int]] = {}
        pairs_by_target: dict[tuple[str, str], set[int]] = {}
        for assignment in plate_assignments:
            key = (assignment.source_fasta, assignment.target_label)
            if key not in columns_by_target:
                columns_by_target[key] = set()
                pairs_by_target[key] = set()
                target_keys_in_order.append(key)
            columns_by_target[key].add(int(assignment.well[1:]))
            pairs_by_target[key].add(assignment.pair_index)

        for key in target_keys_in_order:
            columns = sorted(columns_by_target[key])
            column_range = f"{columns[0]}-{columns[-1]}" if len(columns) > 1 else f"{columns[0]}"
            pair_count = len(pairs_by_target[key])
            _, target_label = key
            print(f"  Col {column_range}: {target_label} ({pair_count} pairs)")
        print()

    total_targets = len({(group.source_fasta, group.target_label) for group in target_groups})
    total_pairs = sum(len(group.pairs) for group in target_groups)
    total_oligos = total_pairs * 2
    total_plates = len(by_plate)
    print(f"total targets: {total_targets}")
    print(f"total pairs: {total_pairs}")
    print(f"total oligos: {total_oligos}")
    print(f"total plates: {total_plates}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "fasta_files",
        nargs="*",
        help="split-probe-designer FASTA files, in the order given on the command line",
    )
    parser.add_argument(
        "--input-dir",
        help="Directory to scan for FASTA files (alternative to positional file arguments)",
    )
    parser.add_argument(
        "--glob",
        default="*.fasta",
        help="Glob pattern used with --input-dir (default: *.fasta)",
    )
    parser.add_argument(
        "--format",
        choices=OUTPUT_FORMATS,
        default="xlsx",
        help="Output format (default: xlsx). csv/tsv need no extra dependency.",
    )
    parser.add_argument(
        "--output",
        required=True,
        help=(
            "Output filename stem (no extension). xlsx writes <output>.xlsx; "
            "csv/tsv write one <output>_Plate_NN.<format> file per plate. "
            "Every format also writes <output>_manifest.csv."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plate map summary to stdout; do not write any file (format-independent)",
    )
    parser.add_argument("--debug", action="store_true", help="Include traceback details for export errors.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _export(args)
    except (ProvenanceError, OSError, json.JSONDecodeError, UnicodeError) as exc:
        print(f"ERROR: {exc}. Verify the source FASTA and its provenance sidecar; re-export from the source run if needed.", file=sys.stderr)
        if args.debug:
            traceback.print_exc()
        return 1


def _export(args: argparse.Namespace) -> int:
    fasta_paths = _resolve_input_files(args)

    source_identities = []
    try:
        target_groups = build_target_groups(fasta_paths, source_identities=source_identities)
        if not target_groups or not any(group.pairs for group in target_groups):
            raise IdtPlateContractError("No probe pairs found across the given input(s)")
        assignments = assign_wells(target_groups)
        assignments = assign_unique_sequence_names(assignments)
    except IdtPlateContractError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if [export_source_identity(path) for path in fasta_paths] != source_identities:
        raise ProvenanceError("Source FASTA/provenance changed during plate planning")
    if args.dry_run:
        print_dry_run_summary(target_groups, assignments)
        return 0

    output_stem = Path(args.output)

    if args.format == "xlsx":
        try:
            from split_probe_designer.export.idt_plate import write_idt_workbook
        except ImportError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        xlsx_path = output_stem.parent / f"{output_stem.name}.xlsx"
        write_idt_workbook(assignments, xlsx_path)
        written_paths = [xlsx_path]
        print(f"Wrote {xlsx_path}")
    else:
        written_paths = write_idt_delimited(assignments, output_stem, fmt=args.format)
        for path in written_paths:
            print(f"Wrote {path}")

    manifest_path = manifest_output_path(output_stem)
    write_manifest_csv(assignments, manifest_path)
    if [export_source_identity(path) for path in fasta_paths] != source_identities:
        raise ProvenanceError("Source FASTA/provenance changed during IDT output")
    record_export(output_stem.parent / f"{output_stem.name}.provenance.json", {
        "schema": "F6_IDT_EXPORT_V1", "format": args.format,
        "sources": source_identities,
        "artifacts": [{"path": path.name, **file_identity(path)} for path in [*written_paths, manifest_path]],
        "transform_contract": "existing_idt_plate_assignment_unchanged",
    })
    print(f"Wrote {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
