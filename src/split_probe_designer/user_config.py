"""User-editable GUI/CLI configuration bridge.

This module serializes existing scientific settings and resolves them into the
already-supported SPD_HEADLESS_REQUEST_V1 contract.  It does not implement or
normalize scientific algorithms.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Iterable

from split_probe_designer.application.chemistry_control import chemistry_errors
from split_probe_designer.application.structure_qc_contract import (
    R5_SELECTION_MODE,
    normalize_r5_structure_qc_snapshot,
)
from split_probe_designer.db.asset_db import resolve_external_tool_executable
from split_probe_designer.io.fasta_io import TargetRecord, make_target_record


USER_CONFIG_SCHEMA = "SPD_USER_CONFIG_V1"
INTERNAL_REQUEST_SCHEMA = "SPD_HEADLESS_REQUEST_V1"
TEMPLATE_RESOURCE = Path(__file__).resolve().parent / "resources" / "defaults" / "spd_config_template.json"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _require_object(value: Any, label: str) -> dict[str, Any]:
    if type(value) is not dict:
        raise ValueError(f"INVALID_CONFIG: {label} must be an object")
    return dict(value)


def _required_text(value: Any, label: str, *, complete: bool) -> str:
    if not isinstance(value, str):
        raise ValueError(f"INVALID_CONFIG: {label} must be a string")
    text = value.strip()
    if complete and not text:
        raise ValueError(f"MISSING_CONFIG: {label}")
    return text


def _finite_numbers(value: Any, path: str = "design_defaults") -> None:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError(f"INVALID_CONFIG: {path} must be finite")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _finite_numbers(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _finite_numbers(item, f"{path}[{index}]")
        return
    raise ValueError(f"INVALID_CONFIG: {path} has unsupported type")


def validate_user_config(config: dict[str, Any], *, require_complete: bool = True) -> dict[str, Any]:
    """Validate the shared user format without changing scientific values."""
    value = _require_object(config, "root")
    if value.get("schema") != USER_CONFIG_SCHEMA:
        raise ValueError(f"INVALID_CONFIG_SCHEMA: expected {USER_CONFIG_SCHEMA}")
    defaults = _require_object(value.get("design_defaults"), "design_defaults")
    required_sections = ("candidate_generation", "sweep", "primer3", "search", "search_defaults", "scoring")
    for section in required_sections:
        _require_object(defaults.get(section), f"design_defaults.{section}")
    if defaults.get("scientific_selection_mode") != R5_SELECTION_MODE:
        raise ValueError(f"INVALID_DESIGN_MODE: expected {R5_SELECTION_MODE}")
    _finite_numbers(defaults)
    normalized = normalize_r5_structure_qc_snapshot(defaults)
    chemistry = chemistry_errors(normalized.get("primer3") or {})
    if chemistry:
        raise ValueError("INVALID_CONFIG: " + "; ".join(chemistry))
    candidate = defaults["candidate_generation"]
    for name in ("half_len_min_nt", "half_len_max_nt", "gap_nt", "anchor_step_nt"):
        if isinstance(candidate.get(name), bool) or not isinstance(candidate.get(name), int):
            raise ValueError(f"INVALID_CONFIG: design_defaults.candidate_generation.{name} must be an integer")
    if candidate["half_len_min_nt"] <= 0 or candidate["half_len_max_nt"] < candidate["half_len_min_nt"]:
        raise ValueError("INVALID_CONFIG: arm-length range")

    resources = _require_object(value.get("resources"), "resources")
    _required_text(resources.get("asset_db_path", ""), "resources.asset_db_path", complete=require_complete)
    genome = _require_object(resources.get("genome"), "resources.genome")
    for key in ("genome_id", "fasta_path", "bowtie2_index_id", "bowtie2_index_prefix", "blast_db_id", "blast_db_prefix"):
        _required_text(genome.get(key, ""), f"resources.genome.{key}", complete=require_complete)
    adaptor = _require_object(resources.get("adaptor_pair"), "resources.adaptor_pair")
    _required_text(adaptor.get("pair_id", ""), "resources.adaptor_pair.pair_id", complete=require_complete)
    records = adaptor.get("records")
    if not isinstance(records, list):
        raise ValueError("INVALID_CONFIG: resources.adaptor_pair.records must be an array")
    if require_complete and len(records) != 2:
        raise ValueError("MISSING_CONFIG: resources.adaptor_pair.records must contain 5p and 3p")
    sides = set()
    for index, row in enumerate(records):
        item = _require_object(row, f"resources.adaptor_pair.records[{index}]")
        side = _required_text(item.get("probe_side", ""), f"resources.adaptor_pair.records[{index}].probe_side", complete=True)
        sequence = _required_text(item.get("sequence", ""), f"resources.adaptor_pair.records[{index}].sequence", complete=True)
        if side not in {"5p", "3p"} or re.fullmatch(r"[ACGTacgt]+", sequence) is None:
            raise ValueError(f"INVALID_ADAPTOR_SEQUENCE: record {index}")
        sides.add(side)
    if require_complete and sides != {"5p", "3p"}:
        raise ValueError("INVALID_ADAPTOR_SEQUENCE: one 5p and one 3p record are required")
    tools = _require_object(resources.get("external_tools"), "resources.external_tools")
    required_tools = {"bowtie2", "blastn", "primer3_core"}
    engine = str(defaults.get("full_probe_qc_engine") or "").strip().lower()
    if engine == "viennarna":
        required_tools.add("RNAfold")
    elif engine == "rnastructure":
        required_tools.update(("Fold", "efn2"))
    for name in sorted(required_tools):
        _required_text(tools.get(name, ""), f"resources.external_tools.{name}", complete=require_complete)
    if require_complete:
        paths = [resources["asset_db_path"], genome["fasta_path"], genome["bowtie2_index_prefix"], genome["blast_db_prefix"]]
        for label, text in zip(("asset DB", "genome FASTA", "Bowtie2 prefix", "BLAST prefix"), paths):
            if label.endswith("prefix"):
                continue
            if not Path(text).expanduser().is_file():
                raise ValueError(f"INVALID_PATH: {label}: {text}")
        for name in sorted(required_tools):
            tool = Path(tools[name]).expanduser()
            if not tool.is_absolute() or not tool.is_file() or not os.access(tool, os.X_OK):
                raise ValueError(f"INVALID_TOOL_PATH: {name}: {tool}")
    result = _json_copy(value)
    result["design_defaults"] = normalized
    return result


def load_user_config(path: str | Path, *, require_complete: bool = True) -> dict[str, Any]:
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"INVALID_CONFIG_PATH: {source}")
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"INVALID_CONFIG_JSON: {exc}") from exc
    return validate_user_config(value, require_complete=require_complete)


def write_user_config(path: str | Path, config: dict[str, Any], *, overwrite: bool = False) -> Path:
    target = Path(path).expanduser()
    validate_user_config(config, require_complete=False)
    if target.exists() and not overwrite:
        raise FileExistsError(f"CONFIG_OUTPUT_EXISTS: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "w" if overwrite else "x"
    with target.open(mode, encoding="utf-8") as stream:
        json.dump(config, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    return target


def load_config_template() -> dict[str, Any]:
    return load_user_config(TEMPLATE_RESOURCE, require_complete=False)


def _prefix_files(prefix: str) -> list[Path]:
    path = Path(prefix).expanduser().resolve()
    return sorted(item for item in path.parent.glob(path.name + "*") if item.is_file() and not item.is_symlink())


def configuration_from_gui(*, asset_db_path: str | Path, selector_state: dict[str, Any], design_defaults: dict[str, Any],
                           adaptor_pair_id: str, adaptor_pair: dict[str, Any], adaptor_records: Iterable[dict[str, Any]],
                           adaptor_ids: dict[str, str], sequence_assets: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Create the user format from the same effective snapshots used by Run Design."""
    from split_probe_designer.headless import required_tool_names
    db_path = str(Path(asset_db_path).expanduser().resolve())
    tools = {
        name: str(Path(resolve_external_tool_executable(db_path, name)).expanduser().resolve())
        for name in sorted(required_tool_names(design_defaults))
    }
    value = {
        "schema": USER_CONFIG_SCHEMA,
        "design_defaults": _json_copy(design_defaults),
        "resources": {
            "asset_db_path": db_path,
            "genome": {
                "genome_id": str(selector_state.get("selected_genome_id") or ""),
                "fasta_path": str(selector_state.get("genome_fasta_path") or ""),
                "bowtie2_index_id": str(selector_state.get("resolved_bowtie2_index_id") or ""),
                "bowtie2_index_prefix": str(selector_state.get("resolved_bowtie2_index_prefix") or ""),
                "blast_db_id": str(selector_state.get("resolved_blast_db_id") or ""),
                "blast_db_prefix": str(selector_state.get("resolved_blast_db_prefix") or ""),
            },
            "adaptor_pair": {
                "pair_id": str(adaptor_pair_id or ""),
                "pair": _json_copy(adaptor_pair),
                "records": _json_copy(list(adaptor_records)),
                "ids": _json_copy(adaptor_ids),
                "sequence_assets": _json_copy(list(sequence_assets)),
            },
            "external_tools": tools,
        },
    }
    return validate_user_config(value)


def build_internal_request(config: dict[str, Any], targets: Iterable[TargetRecord], *, package_sha256: str | None = None) -> dict[str, Any]:
    """Resolve paths/hashes and construct the existing qualified request."""
    value = validate_user_config(config)
    resources = value["resources"]
    genome = resources["genome"]
    adaptor = resources["adaptor_pair"]
    defaults = value["design_defaults"]
    asset_db = Path(resources["asset_db_path"]).expanduser().resolve()
    fasta = Path(genome["fasta_path"]).expanduser().resolve()
    references = [fasta] + _prefix_files(genome["bowtie2_index_prefix"]) + _prefix_files(genome["blast_db_prefix"])
    if not _prefix_files(genome["bowtie2_index_prefix"]):
        raise ValueError("INVALID_REFERENCE_PATH: Bowtie2 index files are missing")
    if not _prefix_files(genome["blast_db_prefix"]):
        raise ValueError("INVALID_REFERENCE_PATH: BLAST database files are missing")
    required = {"bowtie2", "blastn", "primer3_core"}
    engine = str(defaults.get("full_probe_qc_engine") or "").strip().lower()
    if engine == "viennarna": required.add("RNAfold")
    if engine == "rnastructure": required.update(("Fold", "efn2"))
    tools = {
        name: {"path": str(Path(resources["external_tools"][name]).expanduser().resolve()),
               "sha256": sha256_file(resources["external_tools"][name])}
        for name in sorted(required)
    }
    if package_sha256 is None:
        from split_probe_designer.headless import package_identity
        package_sha256 = package_identity()["sha256"]
    selector_state = {
        "selected_genome_id": genome["genome_id"],
        "genome_fasta_path": str(fasta),
        "genome_fasta_sha256": sha256_file(fasta),
        "resolved_bowtie2_index_id": genome["bowtie2_index_id"],
        "resolved_blast_db_id": genome["blast_db_id"],
        "resolved_bowtie2_index_prefix": str(Path(genome["bowtie2_index_prefix"]).expanduser().resolve()),
        "resolved_blast_db_prefix": str(Path(genome["blast_db_prefix"]).expanduser().resolve()),
        "selected_adapter_library_id": adaptor["pair_id"],
        "selected_score_profile_id": "managed_in_design_parameters_dialog",
        "selected_primer3_profile_id": "managed_in_design_parameters_dialog",
        "selected_annotation_mode": "none",
        "selected_sweep_preset": str(defaults.get("design_parameter_preset_id") or "working_snapshot"),
        "source_ready": True, "bowtie2_ready": True, "blast_ready": True,
    }
    request_targets = [
        {"target_id": item.target_id, "target_name": item.target_name, "sequence": item.sequence}
        for item in targets
    ]
    if not request_targets:
        raise ValueError("INVALID_FASTA: no records")
    return {
        "schema": INTERNAL_REQUEST_SCHEMA,
        "package_sha256": package_sha256,
        "asset_db_source": str(asset_db),
        "asset_db_sha256": sha256_file(asset_db),
        "reference_files": {str(path.resolve()): sha256_file(path) for path in references},
        "tools": tools,
        "preparation": {
            "selector_state": selector_state,
            "design_defaults": defaults,
            "adaptor_pair_id": adaptor["pair_id"],
            "adaptor_pair": adaptor.get("pair") or {},
            "adaptor_records": adaptor["records"],
            "adaptor_ids": adaptor.get("ids") or {},
            "sequence_assets": adaptor.get("sequence_assets") or [],
            "target_annotations": [],
            "display_name": "Headless design",
            "preview_text": "Generated from SPD_USER_CONFIG_V1",
        },
        "targets": request_targets,
    }


@dataclass(frozen=True)
class BatchTarget:
    source_fasta: str
    source_record_index: int
    original_identifier: str
    header: str
    record: TargetRecord
    execution_identity: str
    input_error: str = ""


def _safe_component(value: str, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip()).strip("._-")
    return (text or fallback)[:48]


def load_fasta_batch(paths: Iterable[str | Path]) -> list[BatchTarget]:
    results: list[BatchTarget] = []
    global_index = 0
    for source in paths:
        path = Path(source).expanduser().resolve()
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"INVALID_FASTA_PATH: {path}")
        header: str | None = None
        chunks: list[str] = []
        record_index = 0

        def flush() -> None:
            nonlocal header, chunks, record_index, global_index
            if header is None:
                return
            record_index += 1; global_index += 1
            original = header.split()[0] if header.split() else f"record_{record_index}"
            sequence = "".join(chunks)
            input_error = "" if sequence and re.fullmatch(r"[ACGTacgt]+", sequence) else f"INVALID_FASTA_SEQUENCE: {path}:{original}"
            identity = f"R{global_index:04d}_{_safe_component(path.stem, 'fasta')}_{_safe_component(original, 'record')}"
            internal_id = f"Q{global_index:04d}_{_safe_component(original, 'record')}"[:128]
            record = make_target_record(internal_id, header, sequence)
            results.append(BatchTarget(str(path), record_index, original, header, record, identity, input_error))
            header = None; chunks = []

        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith(">"):
                flush(); header = line[1:].strip() or f"record_{record_index + 1}"
            else:
                if header is None:
                    raise ValueError(f"INVALID_FASTA: sequence before header: {path}")
                chunks.append(line)
        flush()
        if record_index == 0:
            raise ValueError(f"INVALID_FASTA: no records: {path}")
    return results
