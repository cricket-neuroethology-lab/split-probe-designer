from __future__ import annotations

from pathlib import Path
import re
from typing import Callable

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from split_probe_designer.db.asset_db import (
    ensure_design_run_defaults,
    get_adaptor_pair_details,
    get_blast_db_asset_details,
    get_bowtie2_index_asset_details,
    get_genome_asset_details,
    get_run_selector_state,
    get_selected_adaptor_pair_id,
    list_adaptor_pairs,
    list_blast_db_assets,
    list_bowtie2_index_assets,
    list_adapter_library_assets,
    list_genome_assets,
    list_primer3_profile_assets,
    list_score_profile_assets,
    reconcile_run_selector_state,
    set_adaptor_pair_enabled,
    set_run_selector_state,
    set_selected_adaptor_ids,
    set_selected_adaptor_pair_id,
)
from split_probe_designer.paths import default_asset_store_dir
from split_probe_designer.ui.dialogs.asset_placeholder_manager_dialog import (
    AssetPlaceholderManagerDialog,
)
# [P310] DesignSearchSettingsDialog is deprecated (see that module for why) and
# is intentionally not opened from any live UI path anymore -- do not import it
# here. DesignParametersDialog is the single reachable settings dialog.


# [P0034] begin
class RunConfigSelectorPanel(QGroupBox):
    """Run Configuration panel keyed by a single Genome Resource selector.

    Frontend:
    - one Genome Resource selector
    - Bowtie2 / BLAST are displayed as resolved status labels, not selected separately

    Backend:
    - still stores selected_genome_id in existing selector state schema
    - still relies on separate genome / bowtie2 / blast asset records
    """

    def __init__(self, parent=None) -> None:
        super().__init__("Run Configuration", parent)
        self._resource_rows: dict[str, dict[str, str]] = {}
        self._target_records_provider: Callable[[], list[object]] | None = None
        self._build_ui()
        self.refresh_from_asset_db()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(8)


        form_layout = QFormLayout()
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(8)

        self.adaptor_pair_combo = QComboBox()
        self.adaptor_pair_combo.currentIndexChanged.connect(self._on_adaptor_pair_combo_changed)
        self.resource_combo = QComboBox()
        self.resource_combo.currentIndexChanged.connect(self._on_resource_combo_changed)
        self.genome_combo = self.resource_combo  # compatibility with existing RunSetupTab
        self.adapter_combo = QComboBox()  # legacy hidden placeholder
        self.score_profile_combo = QComboBox()
        self.primer3_profile_combo = QComboBox()
        self.annotation_button = QPushButton("Annotation...")
        self.annotation_button.clicked.connect(self.open_annotation_editor_dialog)
        self.settings_button = QPushButton("Design Parameters...")
        self.settings_button.clicked.connect(self.open_design_parameters_dialog)
        self.export_configuration_button = QPushButton("Export Settings...")
        self.export_configuration_button.setToolTip(
            "Export the current probe design settings as a JSON file "
            "for batch processing with the command-line interface (CLI)."
        )

        form_layout.addRow("Adaptor Pair", self.adaptor_pair_combo)
        form_layout.addRow("Genome Resource", self.resource_combo)
        form_layout.addRow("Annotation", self.annotation_button)
        form_layout.addRow("Design Parameters", self.settings_button)
        form_layout.addRow("CLI Batch Design", self.export_configuration_button)

        root_layout.addLayout(form_layout)






        self.summary_label = QLabel("Genome Resource selectors have not been loaded yet.")
        self.summary_label.setWordWrap(True)
        self.summary_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        root_layout.addWidget(self.summary_label)

    def _make_status_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        label.setFrameShape(QFrame.StyledPanel)
        label.setMinimumHeight(42)
        return label

    def _resolve_asset_db_path(self) -> Path:
        top_level = self.window()
        runtime_context = getattr(top_level, "runtime_context", None)
        if runtime_context is not None:
            asset_db_path = getattr(runtime_context, "asset_db_path", None)
            if asset_db_path:
                return Path(asset_db_path).expanduser().resolve()
        return default_asset_store_dir() / "app_assets.sqlite3"

    def set_target_records_provider(self, provider: Callable[[], list[object]]) -> None:
        self._target_records_provider = provider

    def _current_target_records(self) -> list[object]:
        if self._target_records_provider is None:
            return []
        return list(self._target_records_provider() or [])

    def _populate_asset_combo(
        self,
        combo: QComboBox,
        items: list[dict[str, str]],
        *,
        selected_id: str,
        empty_label: str,
    ) -> None:
        combo.blockSignals(True)
        combo.clear()

        if not items:
            combo.addItem(empty_label, "")
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
            return

        selected_index = 0
        for index, item in enumerate(items):
            label = str(item["display_name"]).strip() or str(item["asset_id"]).strip()
            value = str(item["asset_id"]).strip()
            status = str(item.get("status", "")).strip()
            if status:
                label = f"{label} [{status}]"
            combo.addItem(label, value)
            if value == selected_id:
                selected_index = index

        combo.setCurrentIndex(selected_index)
        combo.blockSignals(False)

    def _populate_resource_combo(
        self,
        resources: list[dict[str, str]],
        *,
        selected_id: str,
    ) -> None:
        self.resource_combo.blockSignals(True)
        self.resource_combo.clear()
        self._resource_rows = {}

        if not resources:
            self.resource_combo.addItem("<no ready Genome Resources available>", "")
            self.resource_combo.setCurrentIndex(0)
            self.resource_combo.blockSignals(False)
            return

        short_labels = [self._resource_short_label(row) for row in resources]
        duplicate_labels = {
            label.casefold()
            for label in short_labels
            if sum(value.casefold() == label.casefold() for value in short_labels) > 1
        }
        selected_index = 0
        for index, row in enumerate(resources):
            resource_id = str(row["resource_id"])
            label = short_labels[index]
            if label.casefold() in duplicate_labels:
                label = f"{label} [{resource_id}]"
            self.resource_combo.addItem(label, resource_id)
            self.resource_combo.setItemData(index, self._resource_tooltip(row), Qt.ToolTipRole)
            self._resource_rows[resource_id] = row
            if resource_id == selected_id:
                selected_index = index

        self.resource_combo.setCurrentIndex(selected_index)
        self.resource_combo.blockSignals(False)

    @staticmethod
    def _resource_accession(row: dict[str, str]) -> str:
        haystack = " ".join(
            str(row.get(key) or "")
            for key in ("display_name", "resource_id", "source_path")
        )
        match = re.search(
            r"(?<![A-Za-z0-9])(GC[AF]_\d+)(?:[._](\d+))?(?=$|[^A-Za-z0-9])",
            haystack,
            re.IGNORECASE,
        )
        if not match:
            return ""
        accession = match.group(1).upper()
        return f"{accession}.{match.group(2)}" if match.group(2) else accession

    @classmethod
    def _resource_short_label(cls, row: dict[str, str]) -> str:
        resource_id = str(row.get("resource_id") or "").strip()
        display_name = str(row.get("display_name") or resource_id).strip() or resource_id
        short_name = re.split(r"\s+/\s+", display_name, maxsplit=1)[0].strip()
        short_name = re.sub(r"^qualified\s+", "", short_name, flags=re.IGNORECASE).strip()
        if len(short_name) > 36:
            short_name = short_name[:35].rstrip() + "…"
        accession = cls._resource_accession(row)
        if accession and accession.casefold() not in short_name.casefold():
            return f"{short_name} ({accession})"
        return short_name or resource_id

    @staticmethod
    def _resource_tooltip(row: dict[str, str]) -> str:
        lines = [
            f"Display name: {row.get('display_name') or 'N/A'}",
            f"Resource ID: {row.get('resource_id') or 'N/A'}",
            f"Status: {row.get('resource_ready_label') or 'N/A'}",
            f"Genome FASTA: {row.get('source_path') or 'N/A'}",
            f"Bowtie2 index: {row.get('bt2_prefix') or row.get('bt2_id') or 'N/A'}",
            f"BLAST database: {row.get('blast_prefix') or row.get('blast_id') or 'N/A'}",
        ]
        return "\n".join(lines)

    def _current_combo_data(self, combo: QComboBox) -> str:
        data = combo.currentData()
        return "" if data is None else str(data).strip()

    def _build_resource_rows(self, db_path: Path) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []

        bt2_assets = {}
        for row in list_bowtie2_index_assets(db_path):
            genome_id = str(row.get("genome_id") or "").strip()
            if not genome_id:
                continue
            if str(row.get("build_status", "")).strip() != "ready":
                continue
            bt2_assets.setdefault(genome_id, dict(row))

        blast_assets = {}
        for row in list_blast_db_assets(db_path):
            genome_id = str(row.get("genome_id") or "").strip()
            if not genome_id:
                continue
            if str(row.get("build_status", "")).strip() != "ready":
                continue
            blast_assets.setdefault(genome_id, dict(row))

        for item in list_genome_assets(db_path):
            resource_id = str(item.get("asset_id") or item.get("genome_id") or "").strip()
            if not resource_id:
                continue

            genome_details = dict(item)
            display_name = str(genome_details.get("display_name", resource_id) or resource_id)
            source_status = str(genome_details.get("validation_status", "") or "")
            source_sha = str(genome_details.get("genome_fasta_sha256", "") or "").strip()
            source_path = str(genome_details.get("genome_fasta_path", "") or "")

            bt2_row = bt2_assets.get(resource_id)
            blast_row = blast_assets.get(resource_id)

            bt2_ready = bt2_row is not None
            blast_ready = blast_row is not None

            if not (bt2_ready and blast_ready):
                continue

            bt2_id = str(
                bt2_row.get("bowtie2_index_id")
                or bt2_row.get("bt2_id")
                or bt2_row.get("asset_id")
                or ""
            ).strip()
            blast_id = str(
                blast_row.get("blast_db_id")
                or blast_row.get("asset_id")
                or ""
            ).strip()

            bt2_prefix = ""
            if bt2_id:
                try:
                    bt2_details = dict(get_bowtie2_index_asset_details(db_path, bt2_id))
                    bt2_prefix = str(
                        bt2_details.get("index_prefix")
                        or bt2_details.get("bt2_prefix")
                        or bt2_details.get("prefix")
                        or ""
                    ).strip()
                except Exception:
                    bt2_prefix = ""

            blast_prefix = ""
            if blast_id:
                try:
                    blast_details = dict(get_blast_db_asset_details(db_path, blast_id))
                    blast_prefix = str(
                        blast_details.get("db_prefix")
                        or blast_details.get("blast_prefix")
                        or blast_details.get("prefix")
                        or ""
                    ).strip()
                except Exception:
                    blast_prefix = ""

            rows.append(
                {
                    "resource_id": resource_id,
                    "display_name": display_name,
                    "source_ready": "1" if source_sha else "0",
                    "source_status": source_status,
                    "source_sha": source_sha,
                    "source_path": source_path,
                    "bt2_ready": "1",
                    "bt2_status": str(bt2_row.get("build_status", "") or "ready"),
                    "bt2_id": bt2_id,
                    "bt2_prefix": bt2_prefix,
                    "blast_ready": "1",
                    "blast_status": str(blast_row.get("build_status", "") or "ready"),
                    "blast_id": blast_id,
                    "blast_prefix": blast_prefix,
                    "resource_ready_label": "ready",
                }
            )

        rows.sort(key=lambda row: (row["display_name"].lower(), row["resource_id"].lower()))
        return rows

    def refresh_adaptor_pair_selector(self) -> None:
        db_path = self._resolve_asset_db_path()
        current_pair_id = str(get_selected_adaptor_pair_id(db_path) or "").strip()

        self.adaptor_pair_combo.blockSignals(True)
        self.adaptor_pair_combo.clear()
        self.adaptor_pair_combo.addItem("<select adaptor pair>", "")
        rows = list_adaptor_pairs(db_path, is_enabled=True)
        selected_index = 0
        for row in rows:
            pair_id = str(row.get("pair_id") or "").strip()
            pair_name = str(row.get("pair_name") or pair_id).strip()
            label = (
                f"{pair_name} [{pair_id}] | "
                f"5'={row.get('adaptor_5p_asset_id', '')} | "
                f"3'={row.get('adaptor_3p_asset_id', '')}"
            )
            self.adaptor_pair_combo.addItem(label, pair_id)
            if pair_id == current_pair_id:
                selected_index = self.adaptor_pair_combo.count() - 1
        self.adaptor_pair_combo.setCurrentIndex(selected_index)
        self.adaptor_pair_combo.blockSignals(False)

    def _persist_selected_adaptor_pair(self) -> None:
        db_path = self._resolve_asset_db_path()
        pair_id = self._current_combo_data(self.adaptor_pair_combo)
        if pair_id:
            pair = dict(get_adaptor_pair_details(db_path, pair_id))
            set_selected_adaptor_pair_id(db_path, pair_id)
            set_selected_adaptor_ids(
                db_path,
                adaptor_5p_id=str(pair.get("adaptor_5p_asset_id", "") or ""),
                adaptor_3p_id=str(pair.get("adaptor_3p_asset_id", "") or ""),
            )
            set_adaptor_pair_enabled(db_path, pair_id, True)
        else:
            set_selected_adaptor_pair_id(db_path, "")
            set_selected_adaptor_ids(db_path, adaptor_5p_id="", adaptor_3p_id="")

    def _persist_selected_genome_resource(self) -> None:
        db_path = self._resolve_asset_db_path()
        state = dict(get_run_selector_state(db_path))
        full_probe_qc_engine = str(state.get("full_probe_qc_engine", "viennarna") or "viennarna").strip() or "viennarna"
        set_run_selector_state(
            db_path,
            selected_genome_id=self._current_combo_data(self.resource_combo),
            selected_adapter_library_id=str(state.get("selected_adapter_library_id", "") or ""),
            selected_score_profile_id=str(state.get("selected_score_profile_id", "") or ""),
            selected_primer3_profile_id=str(state.get("selected_primer3_profile_id", "") or ""),
            selected_annotation_mode="none",
            selected_sweep_preset=str(state.get("selected_sweep_preset", "managed_via_dialog") or "managed_via_dialog"),
            full_probe_qc_engine=full_probe_qc_engine,
        )

    def _on_adaptor_pair_combo_changed(self, _index: int) -> None:
        self._persist_selected_adaptor_pair()

    def _on_resource_combo_changed(self, _index: int) -> None:
        self._persist_selected_genome_resource()

    def refresh_from_asset_db(self) -> None:
        db_path = self._resolve_asset_db_path()

        ensure_design_run_defaults(db_path)
        selector_state, corrected_keys = reconcile_run_selector_state(db_path)
        resources = self._build_resource_rows(db_path)
        pairs = list_adaptor_pairs(db_path, is_enabled=True)
        score_profiles = list_score_profile_assets(db_path)
        primer3_profiles = list_primer3_profile_assets(db_path)

        self.refresh_adaptor_pair_selector()
        self._populate_resource_combo(
            resources,
            selected_id=selector_state["selected_genome_id"],
        )

        summary = (
            f"Loaded {len(resources)} Genome Resource(s) with ready Bowtie2/BLAST assets. "
            f"Adaptor pairs={len(pairs)}. Design parameters are managed in the dialog."
        )
        if corrected_keys:
            summary += " Reconciled stale selector keys: " + ", ".join(corrected_keys)
        self.summary_label.setText(summary)



    def save_selector_state_to_asset_db(self) -> None:
        db_path = self._resolve_asset_db_path()
        self._persist_selected_adaptor_pair()
        state = dict(get_run_selector_state(db_path))
        selected_preset_id = str(state.get("selected_sweep_preset", "") or "").strip() or "default"
        full_probe_qc_engine = str(state.get("full_probe_qc_engine", "viennarna") or "viennarna").strip() or "viennarna"
        set_run_selector_state(
            db_path,
            selected_genome_id=self._current_combo_data(self.resource_combo),
            selected_adapter_library_id="",
            selected_score_profile_id="managed_in_design_parameters_dialog",
            selected_primer3_profile_id="managed_in_design_parameters_dialog",
            selected_annotation_mode="none",
            selected_sweep_preset=selected_preset_id,
            full_probe_qc_engine=full_probe_qc_engine,
        )
        self.summary_label.setText(
            f"Run Configuration selector state was saved to the asset DB. "
            f"Design parameters preset={selected_preset_id}. "
            f"Full-probe QC engine={full_probe_qc_engine}."
        )

    def open_asset_placeholder_manager(self) -> None:
        dialog = AssetPlaceholderManagerDialog(self)
        dialog.exec_()
        self.refresh_from_asset_db()


    def open_annotation_editor_dialog(self) -> None:
        from split_probe_designer.ui.dialogs.annotation_editor_dialog import AnnotationEditorDialog

        targets = self._current_target_records()
        if not targets:
            self.summary_label.setText("Load at least one target before editing annotations.")
            return

        dialog = AnnotationEditorDialog(
            self.window(),
            db_path=self._resolve_asset_db_path(),
            targets=targets,
        )
        if dialog.exec_():
            self.summary_label.setText("Annotations were updated.")


    def open_design_parameters_dialog(self) -> None:
        """Open the single, live design-parameters settings dialog.

        [P310] This used to be named open_design_search_settings_dialog while
        actually opening DesignParametersDialog -- a naming/routing mismatch
        that left DesignSearchSettingsDialog's real algorithm parameters
        (arm length, gap, homopolymer/low-complexity/repeat-motif filters,
        Bowtie2/BLAST detail flags) unreachable from the UI even though the
        pipeline read them. Those fields have since been folded into
        DesignParametersDialog (see design_parameters_dialog.py), so this is
        now the one settings entry point, correctly named.
        """
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        db_path = self._resolve_asset_db_path()
        state = dict(get_run_selector_state(db_path))
        dialog = DesignParametersDialog(
            self.window(),
            db_path=db_path,
            preset_id=str(state.get("selected_sweep_preset", "") or "").strip(),
        )
        if dialog.exec_():
            self.summary_label.setText("Design parameters were updated.")
            self.refresh_from_asset_db()


    def selector_state_summary(self) -> dict[str, str]:
        state = dict(get_run_selector_state(self._resolve_asset_db_path()))
        selected_preset_id = str(state.get("selected_sweep_preset", "") or "").strip() or "default"
        full_probe_qc_engine = str(state.get("full_probe_qc_engine", "viennarna") or "viennarna").strip() or "viennarna"
        return {
            "adaptor_pair": self.adaptor_pair_combo.currentText().strip(),
            "genome_resource": self.resource_combo.currentText().strip(),
            "design_parameters": selected_preset_id,
            "annotation_mode": "none",
            "sweep_preset": selected_preset_id,
            "full_probe_qc_engine": full_probe_qc_engine,
        }


    def selector_requirement_state(self) -> dict[str, object]:
        state = dict(get_run_selector_state(self._resolve_asset_db_path()))
        resource_id = self._current_combo_data(self.resource_combo)
        selected_adaptor_pair_id = self._current_combo_data(self.adaptor_pair_combo)
        selected_preset_id = str(state.get("selected_sweep_preset", "") or "").strip() or "default"
        full_probe_qc_engine = str(state.get("full_probe_qc_engine", "viennarna") or "viennarna").strip() or "viennarna"

        row = self._resource_rows.get(resource_id, {})
        source_ready = row.get("source_ready") == "1"
        bt2_ready = row.get("bt2_ready") == "1"
        blast_ready = row.get("blast_ready") == "1"
        resource_ready = bool(resource_id) and bt2_ready and blast_ready

        return {
            "selected_genome_id": resource_id,
            "genome_fasta_path": row.get("source_path", ""),
            "genome_fasta_sha256": row.get("source_sha", ""),
            "selected_adaptor_pair_id": selected_adaptor_pair_id,
            "selected_adapter_library_id": "",
            "selected_score_profile_id": "managed_in_design_parameters_dialog",
            "selected_primer3_profile_id": "managed_in_design_parameters_dialog",
            "selected_annotation_mode": "none",
            "selected_sweep_preset": selected_preset_id,
            "full_probe_qc_engine": full_probe_qc_engine,
            "has_required_genome": resource_ready,
            "has_required_adaptor_pair": bool(selected_adaptor_pair_id),
            "has_required_adapter_library": False,
            "has_required_score_profile": True,
            "has_required_primer3_profile": True,
            "source_ready": source_ready,
            "bowtie2_ready": bt2_ready,
            "blast_ready": blast_ready,
            "resolved_bowtie2_index_id": row.get("bt2_id", ""),
            "resolved_blast_db_id": row.get("blast_id", ""),
            "resolved_bowtie2_index_prefix": row.get("bt2_prefix", ""),
            "resolved_blast_db_prefix": row.get("blast_prefix", ""),
        }
