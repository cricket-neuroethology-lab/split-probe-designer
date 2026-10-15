"""Authoritative GUI-independent run input serialization and POSIX ownership.

No application bootstrap, widget access, tool installation or scientific algorithm.
Callers own their writable stores; references are captured read-only.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import json
from typing import Any
from split_probe_designer.application.structure_qc_contract import normalize_r5_structure_qc_snapshot
from split_probe_designer.io.fasta_io import TargetRecord
from split_probe_designer.io._owned_directory import _validate_binding
from split_probe_designer.db.history_db import create_design_run_skeleton

@dataclass(frozen=True)
class PreparationRequest:
    targets: tuple[TargetRecord, ...]
    selector_state: dict[str, Any]
    design_defaults: dict[str, Any]
    asset_db_path: str
    history_db_path: str
    adaptor_pair_id: str = ""
    adaptor_pair: dict[str, Any] = field(default_factory=dict)
    adaptor_records: tuple[dict[str, Any], ...] = ()
    adaptor_ids: dict[str, str] = field(default_factory=dict)
    sequence_assets: tuple[dict[str, Any], ...] = ()
    target_annotations: tuple[dict[str, Any], ...] = ()
    display_name: str = ""
    preview_text: str = ""
    expected_parent: tuple[int, int] | None = None

    def __post_init__(self):
        # Defensive JSON snapshots, independent from mutable controller inputs.
        for name in ('selector_state','design_defaults','adaptor_pair','adaptor_ids'):
            value=getattr(self,name)
            if type(value) is not dict: raise ValueError('INVALID_REQUEST: '+name+' must be a dictionary')
            object.__setattr__(self,name,json.loads(json.dumps(value,ensure_ascii=False,allow_nan=False)))
        object.__setattr__(
            self,
            'design_defaults',
            normalize_r5_structure_qc_snapshot(self.design_defaults),
        )
        for name in ('adaptor_records','sequence_assets','target_annotations'):
            value=json.loads(json.dumps(list(getattr(self,name)),ensure_ascii=False,allow_nan=False))
            object.__setattr__(self,name,tuple(value))
        object.__setattr__(self,'targets',tuple(self.targets))

@dataclass(frozen=True)
class PreparedRun:
    run_id: str
    output_dir: Path
    binding: dict[str, Any]
    context: dict[str, Any]
    request: PreparationRequest

    def validate_ownership(self):
        _validate_binding(self.output_dir,self.binding)

def prepare_run(request: PreparationRequest, output_dir: Path, *, run_id: str) -> PreparedRun:
    if not isinstance(request,PreparationRequest): raise TypeError('INVALID_REQUEST: expected PreparationRequest')
    output_dir=Path(output_dir)
    selector_state=request.selector_state
    from split_probe_designer.io._owned_directory import _RunDirectory, _validate_targets
    effective_targets = request.targets
    _validate_targets(effective_targets)
    expected = request.expected_parent
    with _RunDirectory(output_dir, run_id, expected) as owned:
        effective_targets = request.targets

        design_defaults = request.design_defaults
        adaptor_pair_id = request.adaptor_pair_id
        adaptor_pair = dict(request.adaptor_pair or {})
        adaptor_records = list(request.adaptor_records or [])
        adaptor_ids = request.adaptor_ids
        selected_sequence_assets = list(request.sequence_assets or [])
        runtime_context = request
        asset_db_path = str(getattr(runtime_context, "asset_db_path", "") or "") if runtime_context else ""
        history_db_path = str(getattr(runtime_context, "history_db_path", "") or "") if runtime_context else ""

        # [P312] Snapshot annotations (including exclude_design flags) into
        # run_context.json at run-creation time so the design-run subprocess
        # sees a fixed view, independent of later edits in the annotation
        # editor. This preserves the run's reproducibility contract, the
        # same way adaptor_records/design_defaults_snapshot are frozen here.
        target_annotations: list[dict[str, object]] = []
        if asset_db_path:
            target_annotations = list(request.target_annotations)

        run_context = {
            "run_id": run_id,
            "display_name": request.display_name,
            "genome_resource_id": str(selector_state.get("selected_genome_id", "") or ""),
            "genome_fasta_path": str(selector_state.get("genome_fasta_path", "") or ""),
            "genome_fasta_sha256": str(selector_state.get("genome_fasta_sha256", "") or ""),
            "screening_reference_intent": "genomic_nucleotide",
            "screening_reference_type_verification": "UNAVAILABLE",
            "resolved_bowtie2_index_id": str(selector_state.get("resolved_bowtie2_index_id", "") or ""),
            "resolved_blast_db_id": str(selector_state.get("resolved_blast_db_id", "") or ""),
            "resolved_bowtie2_index_prefix": str(selector_state.get("resolved_bowtie2_index_prefix", "") or ""),
            "resolved_blast_db_prefix": str(selector_state.get("resolved_blast_db_prefix", "") or ""),
            "adapter_library_id": str(selector_state.get("selected_adapter_library_id", "") or ""),
            "score_profile_id": str(selector_state.get("selected_score_profile_id", "") or ""),
            "primer3_profile_id": str(selector_state.get("selected_primer3_profile_id", "") or ""),
            "annotation_mode": str(selector_state.get("selected_annotation_mode", "") or ""),
            "sweep_preset": str(selector_state.get("selected_sweep_preset", "") or ""),
            "full_probe_qc_engine": str((request.design_defaults.get("full_probe_qc_engine", "viennarna") or "viennarna")),
            "asset_db_path": str(asset_db_path or ""),
            "history_db_path": str(history_db_path or ""),
            "source_ready": bool(selector_state.get("source_ready")),
            "bowtie2_ready": bool(selector_state.get("bowtie2_ready")),
            "blast_ready": bool(selector_state.get("blast_ready")),
            "target_count": len(effective_targets),
            "settings_origin": "app_level_defaults_snapshot",
            "selected_adaptor_pair_id": adaptor_pair_id,
            "selected_adaptor_pair_name": (
                str(adaptor_pair.get("pair_name", "") or adaptor_pair_id).strip()
                if adaptor_pair_id and adaptor_pair
                else ""
            ),
            "selected_adaptor_pair": adaptor_pair,
            "adaptor_5p_id": str(adaptor_ids.get("5p", "") or ""),
            "adaptor_3p_id": str(adaptor_ids.get("3p", "") or ""),
            "adaptor_records": adaptor_records,
            "selected_sequence_assets": selected_sequence_assets,
            "target_annotations": target_annotations,
            "design_defaults_snapshot": design_defaults,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "prepared",
        }
        owned.write("run_context.json", json.dumps(run_context, indent=2, ensure_ascii=False) + "\n")

        lines = [
            "target_id\ttarget_name\tlength\tstatus\tcanonical_count\tambiguous_count\tinvalid_count\tsequence"
        ]
        for record in effective_targets:
            lines.append(
                "\t".join(
                    [
                        str(record.target_id),
                        str(record.target_name),
                        str(record.length),
                        str(record.status),
                        str(record.canonical_count),
                        str(record.ambiguous_count),
                        str(record.invalid_count),
                        str(record.sequence),
                    ]
                )
            )
        owned.write("targets.tsv", "\n".join(lines) + "\n")

        fasta_lines: list[str] = []
        for record in effective_targets:
            fasta_lines.append(f">{record.target_id} {record.target_name}".rstrip())
            fasta_lines.append(str(record.sequence))
        owned.write("targets.fasta", "\n".join(fasta_lines) + "\n")

        preview_text = request.preview_text
        owned.write("setup_preview.txt", preview_text + "\n")
        binding = owned.finish()

    return PreparedRun(run_id,output_dir,binding,run_context,request)

def register_prepared_run(prepared: PreparedRun, **history_options) -> str:
    """Register only the held attempt; failed registration preserves its files."""
    prepared.validate_ownership()
    result=create_design_run_skeleton(prepared.request.history_db_path,run_id=prepared.run_id,output_dir=prepared.output_dir,targets=prepared.request.targets,selector_state=prepared.request.selector_state,**history_options)
    prepared.validate_ownership()
    return result
