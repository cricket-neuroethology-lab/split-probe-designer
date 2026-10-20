from __future__ import annotations
import uuid
from split_probe_designer.application.chemistry_control import (
    normalize_gui_chemistry, chemistry_errors, chemistry_summary,
)
import json
from split_probe_designer.utils.design_parameters_state import (
    load_design_parameters_working_json,
)

import os

import shutil
import sqlite3
import sys
import logging
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from PyQt5.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.db.asset_db import (
    get_adaptor_pair_details,
    get_default_design_parameter_sections,
    get_design_parameter_preset,
    get_design_run_defaults,
    get_run_selector_state,
    list_target_annotations,
    get_selected_adaptor_ids,
    list_adaptor_pairs,
    get_selected_adaptor_pair_id,
    get_selected_adaptor_records,
    get_sequence_asset_details,
    set_adaptor_pair_enabled,
    set_run_selector_state,
    set_selected_adaptor_ids,
    set_selected_adaptor_pair_id,
)
from split_probe_designer.db.history_db import (
    create_design_run_skeleton,
    save_loaded_targets_snapshot,
    update_run_execution_status,
)
from split_probe_designer.io.fasta_io import (
    TargetRecord,
    build_target_preview,
    build_target_record,
    load_fasta_file,
)
from split_probe_designer.source_identity import require_current_source_qualified
from split_probe_designer.ui.dialogs.paste_sequence_dialog import PasteSequenceDialog
from split_probe_designer.ui.widgets.fasta_drop_frame import FastaDropFrame
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel
from split_probe_designer.user_config import configuration_from_gui, write_user_config

# [P0012] begin
class RunSetupTab(QWidget):
    """Run Setup tab skeleton with Validation / Summary panel.

    P0013 added FASTA loading skeleton.
    P0014 adds paste-input skeleton for a single target sequence.
    P0015 adds draft history-db persistence for loaded targets.
    P0015a fixes action-row visibility by splitting controls across two rows.
    P0015c refocuses the tab so the target list is the main working area.
    P0016 adds genome / adapter / profile selector skeletons.
    P0022 adds selector-required conditions to Run Setup validation.
    P0023 adds Preview Setup when selector conditions are satisfied.
    P0024 saves Preview Setup content to run_history as preview snapshots.
    P0025 adds preview snapshot reread/view browsing.
    P0026 reapplies selected preview snapshot to selector/target working UI.
    P0027 immediately persists selector state and target state after reapply.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._targets: list[TargetRecord] = []
        self._last_saved_run_id: str = ""
        self._last_preview_run_id: str = ""
        self._last_applied_preview_run_id: str = ""
        self._last_reapplied_target_snapshot_run_id: str = ""
        self._last_design_run_id: str = ""
        self._last_design_output_dir: str = ""
        self._active_design_run_id: str = ""
        self._active_design_output_dir: str = ""
        self._design_run_process: QProcess | None = None
        self._design_run_output_buffer: list[str] = []
        self._design_run_launch_error_message: str = ""
        self._abort_requested_by_user = False
        self._batch_active = False
        self._batch_queue = []
        self._batch_total = 0
        self._batch_id = None
        self._batch_index = 0
        self._batch_failures = []
        self._batch_completed_run_ids = []
        self._batch_current_target_name = ""
        self._batch_current_target = None
        self._batch_stop_requested = False
        self._target_runtime_status_by_id = {}
        self._status_polling_stopped = False
        self._status_poll_timer = QTimer(self)
        self._status_poll_timer.setInterval(1000)
        self._status_poll_timer.timeout.connect(self._poll_run_status)
        self._status_poll_timer.start()
        self._last_blocking_errors: int = 0
        self._validation_log_lines: list[str] = []
        self._build_ui()
        self._reload_adaptor_pair_selector()
        self.refresh_validation_summary()
        self._poll_run_status()

    def on_tab_activated(self) -> None:
        self.refresh_validation_summary()

    def stop_status_polling(self) -> None:
        self._status_polling_stopped = True
        self._status_poll_timer.stop()

    def resume_status_polling(self) -> None:
        if self._status_polling_stopped:
            self._status_polling_stopped = False
            self._status_poll_timer.start()

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            self.stop_status_polling()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.resume_status_polling()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(12)

        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.addWidget(self._build_target_input_group())
        self.main_splitter.addWidget(self._build_lower_panel())
        self.main_splitter.setStretchFactor(0, 5)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setSizes([560, 180])

        root_layout.addWidget(self.main_splitter, 1)
        root_layout.addWidget(self._build_action_row(), 0)

    def _build_target_input_group(self) -> QGroupBox:
        group = QGroupBox("Target Input")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(8)

        self.load_fasta_button = QPushButton("Load FASTA...")
        self.load_fasta_button.clicked.connect(self._load_fasta)

        self.paste_sequence_button = QPushButton("Paste Sequence...")
        self.paste_sequence_button.clicked.connect(self._open_paste_dialog)

        self.clear_targets_button = QPushButton("Clear")
        self.clear_targets_button.clicked.connect(self._clear_targets)
        self.check_all_targets_button = QPushButton("Check all")
        self.check_all_targets_button.clicked.connect(self._check_all_targets)

        self.clear_checked_targets_button = QPushButton("Clear all")
        self.clear_checked_targets_button.clicked.connect(self._clear_all_target_checks)

        self.invert_target_checks_button = QPushButton("Invert checks")
        self.invert_target_checks_button.clicked.connect(self._invert_target_checks)

        self.delete_checked_targets_button = QPushButton("Delete checked")
        self.delete_checked_targets_button.clicked.connect(self._delete_checked_targets)

        self.target_count_label = QLabel("Targets: 0")
        self.target_count_label.setFrameShape(QFrame.StyledPanel)
        self.target_count_label.setMinimumWidth(110)

        button_row.addWidget(self.load_fasta_button)
        button_row.addWidget(self.paste_sequence_button)
        button_row.addWidget(self.clear_targets_button)
        button_row.addWidget(self.check_all_targets_button)
        button_row.addWidget(self.clear_checked_targets_button)
        button_row.addWidget(self.invert_target_checks_button)
        button_row.addWidget(self.delete_checked_targets_button)
        button_row.addStretch(1)
        button_row.addWidget(self.target_count_label, 0)
        layout.addLayout(button_row)

        # [P0061c-targetfix] begin: split table and preview vertically to prevent overlap
        self.target_table = QTableWidget(0, 5)
        self.target_table.setHorizontalHeaderLabels(
            ["use", "target_id", "target_name", "length", "status"]
        )
        self.target_table.horizontalHeader().setStretchLastSection(True)
        self.target_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.target_table.setSelectionMode(QTableWidget.SingleSelection)
        self.target_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.target_table.itemSelectionChanged.connect(self._update_preview_from_selection)
        self.target_table.itemChanged.connect(self._on_target_table_item_changed)

        table_container = QWidget()
        table_layout = QVBoxLayout(table_container)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(0)
        table_layout.addWidget(self.target_table)

        self.target_preview_label = QLabel(
            "No target loaded yet. Sequence preview will appear here."
        )
        self.target_preview_label.setWordWrap(True)
        self.target_preview_label.setFrameShape(QFrame.StyledPanel)
        self.target_preview_label.setFrameShadow(QFrame.Sunken)
        self.target_preview_label.setMinimumHeight(96)

        preview_container = QWidget()
        preview_layout = QVBoxLayout(preview_container)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(0)
        preview_layout.addWidget(self.target_preview_label)

        self.target_input_splitter = QSplitter(Qt.Vertical)
        self.target_input_splitter.addWidget(table_container)
        self.target_input_splitter.addWidget(preview_container)
        self.target_input_splitter.setChildrenCollapsible(False)
        self.target_input_splitter.setStretchFactor(0, 6)
        self.target_input_splitter.setStretchFactor(1, 1)
        self.target_input_splitter.setSizes([420, 90])

        self.target_drop_frame = FastaDropFrame()
        self.target_drop_frame.filesDropped.connect(self._load_fasta_paths)
        drop_layout = QVBoxLayout(self.target_drop_frame)
        drop_layout.setContentsMargins(4, 4, 4, 4)
        drop_layout.setSpacing(0)
        drop_layout.addWidget(self.target_input_splitter)

        layout.addWidget(self.target_drop_frame, 1)
        # [P0061c-targetfix] end

        return group

    def _build_lower_panel(self) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.run_config_panel = RunConfigSelectorPanel()
        self.run_config_panel.set_target_records_provider(lambda: list(self._targets))
        self.export_run_configuration_button = self.run_config_panel.export_configuration_button
        self.export_run_configuration_button.clicked.connect(self._export_run_configuration)
        self.adaptor_pair_combo = self.run_config_panel.adaptor_pair_combo
        self.run_config_panel.adaptor_pair_combo.currentIndexChanged.connect(lambda _idx: self.refresh_validation_summary())
        self.run_config_panel.resource_combo.currentIndexChanged.connect(lambda _idx: self.refresh_validation_summary())

        self.validation_group = self._build_validation_group()
        layout.addWidget(self.run_config_panel, 1)
        layout.addWidget(self.validation_group, 2)
        return container

    def _open_design_parameters_dialog(self) -> None:
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        runtime_context = self._runtime_context()
        if runtime_context is None:
            QMessageBox.warning(
                self,
                "Design Parameters",
                "runtime_context is not available.",
            )
            return
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            QMessageBox.warning(
                self,
                "Design Parameters",
                "asset_db_path is missing from runtime_context.",
            )
            return

        selector_state = self._selector_requirement_state()
        dialog = DesignParametersDialog(
            self.window(),
            db_path=asset_db_path,
            preset_id=str(selector_state.get("selected_sweep_preset", "") or "").strip(),
        )
        if dialog.exec_():
            self.run_config_panel.refresh_from_asset_db()
            self.refresh_validation_summary()

    def _build_validation_group(self) -> QGroupBox:
        group = QGroupBox("Validation / Summary")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        summary_title = QLabel("Summary")
        layout.addWidget(summary_title, 0)

        self.summary_label = QPlainTextEdit()
        self.summary_label.setReadOnly(True)
        self.summary_label.setPlaceholderText("Execution summary will appear here.")
        self.summary_label.setMinimumHeight(88)
        self.summary_label.setMaximumHeight(120)
        layout.addWidget(self.summary_label, 0)

        validation_title = QLabel("Validation / Log")
        layout.addWidget(validation_title, 0)

        self.validation_log = QPlainTextEdit()
        self.validation_log.setReadOnly(True)
        self.validation_log.setPlaceholderText("Validation and log lines will appear here.")
        self.validation_log.setMinimumHeight(120)
        self.validation_log.setMaximumHeight(160)
        layout.addWidget(self.validation_log, 1)

        return group

    def _build_action_row(self) -> QWidget:
        container = QWidget()
        root_layout = QVBoxLayout(container)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)

        self.run_design_button = QPushButton("Run Design")
        self.run_design_button.hide()
        self.run_checked_targets_button = QPushButton("Run Design")
        self.stop_run_button = QPushButton("Stop Run")
        self.stop_run_button.setEnabled(False)
        self.run_design_button.clicked.connect(self._run_design)
        self.run_checked_targets_button.clicked.connect(self._run_checked_targets)
        self.stop_run_button.clicked.connect(self._stop_active_run)
        self.run_design_button.setEnabled(False)

        bottom_row.addStretch(1)
        bottom_row.addWidget(self.run_checked_targets_button, 0)
        bottom_row.addWidget(self.stop_run_button, 0)

        root_layout.addLayout(bottom_row)
        return container

    def _runtime_context(self):
        return getattr(self.window(), "runtime_context", None)

    def _build_user_configuration(self) -> dict[str, object]:
        """Capture the same effective values used by Run Design without mutation."""
        runtime = self._runtime_context()
        if runtime is None or not getattr(runtime, "asset_db_path", None):
            raise ValueError("Application asset database is unavailable.")
        selector_state = self._selector_requirement_state()
        return configuration_from_gui(
            asset_db_path=runtime.asset_db_path,
            selector_state=selector_state,
            design_defaults=self._design_run_defaults_snapshot(),
            adaptor_pair_id=self._selected_adaptor_pair_id(),
            adaptor_pair=self._selected_adaptor_pair_details(),
            adaptor_records=self._selected_adaptor_records(),
            adaptor_ids=self._selected_adaptor_ids(),
            sequence_assets=self._selected_sequence_asset_records(),
        )

    def _export_run_configuration(self) -> None:
        try:
            config = self._build_user_configuration()
        except Exception as exc:  # Show exact missing/invalid field before opening Save.
            QMessageBox.critical(self, "Export Run Configuration", str(exc))
            return
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Export Run Configuration",
            "spd_config.json",
            "JSON files (*.json);;All files (*)",
        )
        if not selected:
            return
        try:
            write_user_config(selected, config)
        except FileExistsError:
            # QFileDialog already asks about replacement. Use an explicit write
            # only after that user choice, without changing application state.
            write_user_config(selected, config, overwrite=True)
        except Exception as exc:
            QMessageBox.critical(self, "Export Run Configuration", str(exc))
            return
        QMessageBox.information(self, "Export Run Configuration", f"Saved configuration to:\n{selected}")

    def _check_path_exists(self, path_value) -> tuple[bool, str]:
        if not path_value:
            return False, "missing"
        path = Path(path_value)
        return path.exists(), str(path)

    def _read_environment_test_status(self) -> tuple[str, str]:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return "unknown", "runtime_context missing"

        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return "unknown", "asset_db_path missing"

        try:
            connection = sqlite3.connect(str(asset_db_path))
            cursor = connection.cursor()
            row = cursor.execute(
                "SELECT last_test_status, last_test_message "
                "FROM environment_config WHERE config_name = 'default'"
            ).fetchone()
            connection.close()
        except Exception as exc:  # noqa: BLE001
            return "failed", f"environment_config read failed: {exc}"

        if row is None:
            return "unknown", "external tools test has not been run yet"

        status = str(row[0] or "unknown")
        message = str(row[1] or "")
        return status, message

    def _add_validation_item(self, text: str, level: str = "info") -> None:
        if level == "ok":
            line = f"[OK] {text}"
        elif level == "warning":
            line = f"[WARN] {text}"
        elif level == "error":
            line = f"[ERROR] {text}"
        else:
            line = f"[INFO] {text}"
        self._validation_log_lines.append(line)
        self.validation_log.setPlainText("\n".join(self._validation_log_lines))

    def _set_summary_text(self, text: str) -> None:
        self.summary_label.setPlainText(str(text or ""))

    def _build_validation_summary_text(self, summary: str, *, selector_state: dict[str, object] | None = None) -> str:
        selector_state = selector_state or self._selector_requirement_state()
        design_defaults_snapshot = self._design_run_defaults_snapshot()
        engine = str(design_defaults_snapshot.get("full_probe_qc_engine", "none") or "none").strip().lower()
        if engine == "none":
            depth = "Primer3 only"
        else:
            depth = f"Primer3 + {engine} single-structure QC"
        lines = [
            f"Active preset: {design_defaults_snapshot.get('design_parameter_preset_id') or 'working_snapshot'}",
            f"Full-probe QC engine: {engine}",
            f"Execution depth: {depth}",
            "Chemistry: " + chemistry_summary(design_defaults_snapshot.get("primer3") or {}),
        ]
        if self._last_design_run_id:
            lines.append(f"Last design run: {self._last_design_run_id}")
        if self._active_design_run_id:
            lines.append(f"Active design run: {self._active_design_run_id}")
        lines.extend(["", "Summary:", str(summary or "")])
        return "\n".join(lines)

    def _refresh_target_table(self) -> None:
        self.target_table.blockSignals(True)
        try:
            self.target_table.setRowCount(len(self._targets))
            for row_index, record in enumerate(self._targets):
                check_item = QTableWidgetItem()
                check_item.setFlags(
                    Qt.ItemIsUserCheckable
                    | Qt.ItemIsEnabled
                    | Qt.ItemIsSelectable
                )
                check_item.setCheckState(Qt.Checked if getattr(record, "checked", True) else Qt.Unchecked)
                self.target_table.setItem(row_index, 0, check_item)

                self.target_table.setItem(row_index, 1, QTableWidgetItem(record.target_id))
                self.target_table.setItem(row_index, 2, QTableWidgetItem(record.target_name))
                self.target_table.setItem(row_index, 3, QTableWidgetItem(str(record.length)))
                self.target_table.setItem(row_index, 4, QTableWidgetItem(self._combined_target_status_label(record)))
        finally:
            self.target_table.blockSignals(False)

        checked_count = sum(1 for record in self._targets if getattr(record, "checked", True))
        self.target_count_label.setText(f"Targets: {len(self._targets)} (checked: {checked_count})")

        if self._targets:
            current_row = self.target_table.currentRow()
            if not (0 <= current_row < len(self._targets)):
                current_row = 0
            self.target_table.selectRow(current_row)
            self._update_preview_from_selection()
        else:
            self.target_preview_label.setText("No target loaded yet. Sequence preview will appear here.")

        self._update_action_states()

    def _selector_requirement_state(self) -> dict[str, object]:
        state = self.run_config_panel.selector_requirement_state()
        state["has_required_adaptor_pair"] = bool(
            state.get("selected_adaptor_pair_id") or self._selected_adaptor_pair_id()
        )
        return state

    # [P0055a] begin
    def _reload_adaptor_pair_selector(self) -> None:
        self.run_config_panel.refresh_adaptor_pair_selector()

    def _on_adaptor_pair_combo_changed(self, _index: int) -> None:
        self.refresh_validation_summary()
    # [P0055a] end

    # [P0035] begin
    def _resource_snapshot_label(self, selector_state: dict[str, object]) -> str:
        resource_id = str(selector_state.get("selected_genome_id", "") or "").strip()
        if not resource_id:
            return "<no Genome Resource selected>"
        return resource_id

    def _resource_snapshot_notes(self, selector_state: dict[str, object]) -> str:
        resource_id = self._resource_snapshot_label(selector_state)
        resolved_bt2 = str(selector_state.get("resolved_bowtie2_index_id", "") or "").strip() or "<unresolved>"
        resolved_blast = str(selector_state.get("resolved_blast_db_id", "") or "").strip() or "<unresolved>"
        source_ready = "1" if bool(selector_state.get("source_ready")) else "0"
        bowtie2_ready = "1" if bool(selector_state.get("bowtie2_ready")) else "0"
        blast_ready = "1" if bool(selector_state.get("blast_ready")) else "0"
        return (
            f"genome_resource={resource_id}; "
            f"bowtie2_index={resolved_bt2}; "
            f"blast_db={resolved_blast}; "
            f"source_ready={source_ready}; "
            f"bowtie2_ready={bowtie2_ready}; "
            f"blast_ready={blast_ready}"
        )

    def _resource_snapshot_display_name(self, prefix: str, selector_state: dict[str, object]) -> str:
        resource_id = str(selector_state.get("selected_genome_id", "") or "").strip()
        if not resource_id:
            return prefix
        return f"{prefix} / {resource_id}"
    # [P0035] end

# [P0043b] begin
    def _design_run_defaults_snapshot(self) -> dict[str, object]:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            raise RuntimeError("runtime_context is not available.")

        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            raise RuntimeError("asset_db_path is missing from runtime_context.")

        legacy_defaults = get_design_run_defaults(asset_db_path)
        working_payload = load_design_parameters_working_json()
        return self._build_run_ready_design_defaults_snapshot(
            legacy_defaults=legacy_defaults,
            working_payload=working_payload,
        )

    # [P0064-run-working-source-of-truth] begin
    def _build_run_ready_design_defaults_snapshot(
        self,
        *,
        legacy_defaults: dict[str, object] | None,
        working_payload: dict[str, object] | None,
    ) -> dict[str, object]:
        snapshot = dict(legacy_defaults or {})
        working_sections = self._extract_design_parameter_sections(working_payload)

        if working_sections is None:
            default_sections = get_default_design_parameter_sections()
            snapshot["design_parameter_source"] = "legacy_defaults"
            snapshot["scientific_selection_mode"] = "structure_aware_uncapped_v1"
            snapshot.setdefault("sweep", dict(default_sections["sweep"]))
            snapshot.setdefault("search", dict(default_sections["search"]))
            snapshot.setdefault("primer3", dict(default_sections["primer3"]))
            snapshot.setdefault("scoring", dict(default_sections["scoring"]))
            snapshot.setdefault("full_probe_qc_engine", "viennarna")
            snapshot["search"] = dict(snapshot["search"])
            snapshot["search"].pop("max_hsps", None)
            snapshot["search_defaults"] = self._merge_search_defaults_from_search_section(snapshot.get("search_defaults"), {})
            candidate = dict(snapshot.get("candidate_generation") or {})
            snapshot["sweep"] = dict(snapshot["sweep"])
            snapshot["primer3"] = dict(snapshot["primer3"])
            for recorded, effective in (("half_len_min", "half_len_min_nt"), ("half_len_max", "half_len_max_nt"),
                                        ("gap_nt", "gap_nt"), ("scan_step", "anchor_step_nt"),
                                        ("max_homopolymer_nt", "max_homopolymer_nt"),
                                        ("low_complexity_entropy_min", "low_complexity_entropy_min"),
                                        ("repeat_motif_min_repeats_2mer", "repeat_motif_min_repeats_2mer"),
                                        ("repeat_motif_min_repeats_3mer", "repeat_motif_min_repeats_3mer"),
                                        ("repeat_motif_min_repeats_4mer", "repeat_motif_min_repeats_4mer")):
                if effective in candidate:
                    snapshot["sweep"][recorded] = candidate[effective]
            for recorded, effective in (("gc_min", "gc_min_fraction"), ("gc_max", "gc_max_fraction")):
                if effective in candidate:
                    snapshot["primer3"][recorded] = candidate[effective] * 100
            blast = snapshot["search_defaults"]["blast_short"]
            for recorded, effective in (("percent_identity", "perc_identity"), ("query_coverage", "qcov_hsp_perc"),
                                        ("max_qualifying_loci", "max_qualifying_loci"), ("blast_dust", "dust"),
                                        ("blast_soft_masking", "soft_masking")):
                if effective in blast:
                    snapshot["search"][recorded] = blast[effective]
            bowtie2 = snapshot["search_defaults"].get("bowtie2", {})
            for recorded, effective in (("bowtie2_alignment_mode", "alignment_mode"),
                                        ("bowtie2_sensitivity_preset", "sensitivity_preset"), ("bowtie2_no_unaligned", "no_unaligned")):
                if effective in bowtie2:
                    snapshot["search"][recorded] = bowtie2[effective]
            snapshot["primer3"] = normalize_gui_chemistry(snapshot["primer3"])
            return snapshot

        sweep_section = self._as_dict_section(working_sections.get("sweep"))
        search_section = self._as_dict_section(working_sections.get("search"))
        search_section.pop("max_hsps", None)
        primer3_section = self._as_dict_section(working_sections.get("primer3"))
        scoring_section = self._as_dict_section(working_sections.get("scoring"))

        snapshot["sweep"] = dict(sweep_section)
        snapshot["search"] = dict(search_section)
        snapshot["primer3"] = dict(primer3_section)
        snapshot["scoring"] = dict(scoring_section)

        candidate_generation = self._merge_candidate_generation_from_sweep(
            snapshot.get("candidate_generation"),
            sweep_section,
        )
        candidate_generation = self._merge_candidate_generation_from_primer3(
            candidate_generation,
            primer3_section,
        )
        if candidate_generation:
            snapshot["candidate_generation"] = candidate_generation

        search_defaults = self._merge_search_defaults_from_search_section(
            snapshot.get("search_defaults"),
            search_section,
        )
        if search_defaults:
            snapshot["search_defaults"] = search_defaults

        full_probe_qc_engine = str((working_payload or {}).get("full_probe_qc_engine", "viennarna") or "viennarna").strip().lower() or "viennarna"
        snapshot["full_probe_qc_engine"] = full_probe_qc_engine
        snapshot["scientific_selection_mode"] = "structure_aware_uncapped_v1"
        snapshot["design_parameter_source"] = "working_snapshot"
        snapshot["design_parameter_preset_id"] = str((working_payload or {}).get("preset_id", "") or "").strip()
        snapshot["primer3"] = normalize_gui_chemistry(snapshot["primer3"])
        return snapshot

    def _extract_design_parameter_sections(
        self,
        payload: dict[str, object] | None,
    ) -> dict[str, object] | None:
        if not isinstance(payload, dict):
            return None

        sections = {
            "sweep": self._as_dict_section(payload.get("sweep")),
            "search": self._as_dict_section(payload.get("search")),
            "primer3": self._as_dict_section(payload.get("primer3")),
            "scoring": self._as_dict_section(payload.get("scoring")),
        }
        if not any(section for section in sections.values()):
            return None
        return sections

    def _as_dict_section(self, value: object) -> dict[str, object]:
        return dict(value) if isinstance(value, dict) else {}

    def _merge_candidate_generation_from_sweep(
        self,
        existing_section: object,
        sweep_section: dict[str, object],
    ) -> dict[str, object]:
        candidate_generation = self._as_dict_section(existing_section)
        if not sweep_section:
            return candidate_generation

        self._copy_int_setting_if_present(
            source=sweep_section,
            source_key="half_len_min",
            target=candidate_generation,
            target_key="half_len_min_nt",
        )
        # [P315-1] half_len_pref_nt is intentionally no longer copied: the
        # candidate-generation engine never reads it (it exhaustively sweeps
        # half_len_min_nt..half_len_max_nt with no preference bias -- see
        # docs/algorithm_audit_v2.md). A legacy sweep_section may still carry
        # the key; it is simply not propagated into new run_context snapshots.
        self._copy_int_setting_if_present(
            source=sweep_section,
            source_key="half_len_max",
            target=candidate_generation,
            target_key="half_len_max_nt",
        )
        self._copy_int_setting_if_present(
            source=sweep_section,
            source_key="scan_step",
            target=candidate_generation,
            target_key="anchor_step_nt",
        )

        # [P310] "gap_nt" is now a directly editable field in
        # DesignParametersDialog's Sweep group; prefer it explicitly.
        # _derive_gap_nt_from_sweep is kept as a fallback for older working
        # JSON / presets saved before gap_nt existed as its own key (it only
        # had probe_len_*/half_len_* to infer gap from).
        if "gap_nt" in sweep_section:
            self._copy_int_setting_if_present(
                source=sweep_section,
                source_key="gap_nt",
                target=candidate_generation,
                target_key="gap_nt",
            )
        else:
            derived_gap = self._derive_gap_nt_from_sweep(sweep_section)
            if derived_gap is not None:
                candidate_generation["gap_nt"] = derived_gap
            elif "gap_nt" not in candidate_generation:
                candidate_generation["gap_nt"] = 2

        self._copy_int_setting_if_present(
            source=sweep_section,
            source_key="max_homopolymer_nt",
            target=candidate_generation,
            target_key="max_homopolymer_nt",
        )
        self._copy_float_setting_if_present(
            source=sweep_section,
            source_key="low_complexity_entropy_min",
            target=candidate_generation,
            target_key="low_complexity_entropy_min",
        )
        for mer in ("2mer", "3mer", "4mer"):
            key = f"repeat_motif_min_repeats_{mer}"
            self._copy_int_setting_if_present(
                source=sweep_section,
                source_key=key,
                target=candidate_generation,
                target_key=key,
            )

        return candidate_generation

    def _merge_candidate_generation_from_primer3(
        self,
        existing_section: object,
        primer3_section: dict[str, object],
    ) -> dict[str, object]:
        candidate_generation = self._as_dict_section(existing_section)
        if not primer3_section:
            return candidate_generation

        gc_min = self._to_float_or_none(primer3_section.get("gc_min"))
        gc_max = self._to_float_or_none(primer3_section.get("gc_max"))

        if gc_min is not None:
            candidate_generation["gc_min_fraction"] = gc_min / 100.0
        if gc_max is not None:
            candidate_generation["gc_max_fraction"] = gc_max / 100.0

        return candidate_generation

    def _merge_search_defaults_from_search_section(
        self,
        existing_section: object,
        search_section: dict[str, object],
    ) -> dict[str, object]:
        from split_probe_designer.scientific_contracts import BLAST_OUTFMT
        search_defaults = self._as_dict_section(existing_section)
        blast_short = self._as_dict_section(search_defaults.get("blast_short"))
        blast_short.setdefault('outfmt', BLAST_OUTFMT)
        blast_short.pop("max_hsps", None)
        blast_short.setdefault("max_qualifying_loci", 1)
        blast_short.setdefault("qcov_hsp_perc", 100.0)
        bowtie2 = self._as_dict_section(search_defaults.get("bowtie2"))  # [P310]
        if not search_section:
            if blast_short:
                search_defaults["blast_short"] = blast_short
            if bowtie2:
                search_defaults["bowtie2"] = bowtie2
            return search_defaults

        self._copy_float_setting_if_present(
            source=search_section,
            source_key="percent_identity",
            target=blast_short,
            target_key="perc_identity",
        )
        self._copy_float_setting_if_present(
            source=search_section,
            source_key="query_coverage",
            target=blast_short,
            target_key="qcov_hsp_perc",
        )
        if 'max_qualifying_loci' in search_section:
            # Preserve invalid legacy values for an explicit preflight error, never truncate.
            blast_short['max_qualifying_loci'] = search_section['max_qualifying_loci']
        # [P310] begin: Bowtie2/BLAST detail flags, previously only editable
        # via the unreachable DesignSearchSettingsDialog.
        self._copy_str_setting_if_present(
            source=search_section,
            source_key="blast_dust",
            target=blast_short,
            target_key="dust",
        )
        self._copy_str_setting_if_present(
            source=search_section,
            source_key="blast_soft_masking",
            target=blast_short,
            target_key="soft_masking",
        )
        # [P315-2] bowtie2_report_all_alignments is intentionally no longer
        # copied: _run_bowtie2() never reads report_all_alignments (it always
        # uses a fixed -k contract -- see docs/algorithm_audit_v2.md). A
        # legacy search_section may still carry the key; it is simply not
        # propagated into new run_context snapshots.
        self._copy_bool_setting_if_present(
            source=search_section,
            source_key="bowtie2_no_unaligned",
            target=bowtie2,
            target_key="no_unaligned",
        )
        self._copy_str_setting_if_present(
            source=search_section,
            source_key="bowtie2_alignment_mode",
            target=bowtie2,
            target_key="alignment_mode",
        )
        self._copy_str_setting_if_present(
            source=search_section,
            source_key="bowtie2_sensitivity_preset",
            target=bowtie2,
            target_key="sensitivity_preset",
        )
        # [P310] end
        if blast_short:
            search_defaults["blast_short"] = blast_short
        if bowtie2:
            search_defaults["bowtie2"] = bowtie2
        return search_defaults

    def _derive_gap_nt_from_sweep(self, sweep_section: dict[str, object]) -> int | None:
        for suffix in ("pref", "min", "max"):
            half_key = f"half_len_{suffix}"
            probe_key = f"probe_len_{suffix}"
            half_value = self._to_int_or_none(sweep_section.get(half_key))
            probe_value = self._to_int_or_none(sweep_section.get(probe_key))
            if half_value is None or probe_value is None:
                continue
            derived_gap = probe_value - (2 * half_value)
            if derived_gap > 0:
                return derived_gap
        return None

    def _copy_int_setting_if_present(
        self,
        *,
        source: dict[str, object],
        source_key: str,
        target: dict[str, object],
        target_key: str,
    ) -> None:
        if source_key not in source:
            return

        value = self._to_int_or_none(source.get(source_key))
        if value is None:
            return
        target[target_key] = value

    def _copy_float_setting_if_present(
        self,
        *,
        source: dict[str, object],
        source_key: str,
        target: dict[str, object],
        target_key: str,
    ) -> None:
        if source_key not in source:
            return

        value = self._to_float_or_none(source.get(source_key))
        if value is None:
            return
        target[target_key] = value

    # [P310] begin
    def _copy_bool_setting_if_present(
        self,
        *,
        source: dict[str, object],
        source_key: str,
        target: dict[str, object],
        target_key: str,
    ) -> None:
        if source_key not in source:
            return
        target[target_key] = bool(source.get(source_key))

    def _copy_str_setting_if_present(
        self,
        *,
        source: dict[str, object],
        source_key: str,
        target: dict[str, object],
        target_key: str,
    ) -> None:
        if source_key not in source:
            return
        value = str(source.get(source_key) or "").strip()
        if not value:
            return
        target[target_key] = value
    # [P310] end

    def _to_int_or_none(self, value: object) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _to_float_or_none(self, value: object) -> float | None:
        if value in (None, ""):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    # [P0064-run-working-source-of-truth] end
    # [P0043b] end

    # [P0053c] begin
    def _selected_adaptor_records(self) -> list[dict[str, object]]:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return []
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return []
        rows = get_selected_adaptor_records(asset_db_path)
        return [
            {
                "asset_id": str(row.get("asset_id") or row.get("record_id") or ""),
                "probe_side": str(row.get("probe_side") or ""),
                "sequence": str(row.get("sequence") or row.get("raw_sequence") or ""),
            }
            for row in (rows or [])
        ]

    def _selected_sequence_asset_records(self) -> list[dict[str, object]]:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return []
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return []
        selected_ids = self._selected_adaptor_ids()
        rows: list[dict[str, object]] = []
        for side, kind in (("5p", "adaptor_5p"), ("3p", "adaptor_3p")):
            asset_id = str(selected_ids.get(side) or "").strip()
            if not asset_id:
                continue
            details = get_sequence_asset_details(asset_db_path, asset_id)
            rows.append(
                {
                    "asset_id": str(details.get("asset_id") or ""),
                    "asset_kind": str(details.get("asset_kind") or kind),
                    "raw_sequence": str(details.get("raw_sequence") or ""),
                    "normalized_sequence": str(details.get("normalized_sequence") or ""),
                    "spacer_seq": str(details.get("spacer_seq") or ""),
                    "spacer_start_1based": details.get("spacer_start_1based"),
                    "spacer_end_1based": details.get("spacer_end_1based"),
                    "validation_status": str(details.get("validation_status") or ""),
                    "is_enabled": details.get("is_enabled"),
                }
            )
        return rows

    def _selected_adaptor_pair_id(self) -> str:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return ""
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return ""
        return str(get_selected_adaptor_pair_id(asset_db_path) or "").strip()

    def _selected_adaptor_pair_details(self) -> dict[str, object]:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return {}
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return {}
        pair_id = self._selected_adaptor_pair_id()
        if not pair_id:
            return {}
        try:
            return dict(get_adaptor_pair_details(asset_db_path, pair_id))
        except Exception:
            return {}

    def _selected_adaptor_ids(self) -> dict[str, str]:
        pair = self._selected_adaptor_pair_details()
        if pair:
            return {
                "5p": str(pair.get("adaptor_5p_asset_id", "") or ""),
                "3p": str(pair.get("adaptor_3p_asset_id", "") or ""),
            }
        runtime_context = self._runtime_context()
        if runtime_context is None:
            return {"5p": "", "3p": ""}
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            return {"5p": "", "3p": ""}
        return get_selected_adaptor_ids(asset_db_path)
    # [P0053c] end

    # [P0038] begin
    def _can_run_design(self) -> bool:
        return self._last_blocking_errors == 0 and self._design_run_process is None

    def _make_design_run_id(self) -> str:
        return datetime.now(timezone.utc).strftime("RUN_%Y%m%dT%H%M%S%fZ")

    def _run_output_root(self) -> Path:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            raise RuntimeError("runtime_context is not available.")
        history_store_path = getattr(runtime_context, "history_store_path", None)
        if not history_store_path:
            raise RuntimeError("history_store_path is missing from runtime_context.")
        root = Path(history_store_path).expanduser().resolve() / "runs"
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        return root

    def _write_design_run_files(self, output_dir: Path, *, run_id: str,
                                selector_state: dict[str, object],
                                targets: list[TargetRecord] | None = None) -> None:
        from split_probe_designer.application.preparation import PreparationRequest, prepare_run
        effective_targets = targets if targets is not None else self._targets
        runtime = self._runtime_context()
        asset = str(getattr(runtime, "asset_db_path", "") or "") if runtime else ""
        history = str(getattr(runtime, "history_db_path", "") or "") if runtime else ""
        request = PreparationRequest(
            targets=tuple(effective_targets), selector_state=selector_state,
            design_defaults=self._design_run_defaults_snapshot(),
            asset_db_path=asset, history_db_path=history,
            adaptor_pair_id=self._selected_adaptor_pair_id(),
            adaptor_pair=dict(self._selected_adaptor_pair_details() or {}),
            adaptor_records=tuple(self._selected_adaptor_records() or []),
            adaptor_ids=self._selected_adaptor_ids(),
            sequence_assets=tuple(self._selected_sequence_asset_records() or []),
            target_annotations=tuple(list_target_annotations(asset, target_ids=[str(t.target_id) for t in effective_targets]) if asset else []),
            display_name=self._resource_snapshot_display_name("Design run", selector_state),
            preview_text=self._collect_preview_text(),
            expected_parent=getattr(self, "_preparation_parent_identity", None),
        )
        prepared = prepare_run(request, output_dir, run_id=run_id)
        self._prepared_directory_binding = prepared.binding
        self._prepared_run = prepared

    def _design_run_stub_script_path(self) -> Path:
        return Path(__file__).resolve().parents[2] / "jobs" / "design_run_stub.py"

    # [P0041] begin

    def _has_bowtie2_index_files(self, prefix: str) -> bool:
        normalized_prefix = str(prefix or "").strip()
        if not normalized_prefix:
            return False
        prefix_path = Path(normalized_prefix)
        parent = prefix_path.parent
        stem = prefix_path.name
        if not parent.exists():
            return False
        matches = list(parent.glob(f"{stem}*.bt2")) + list(parent.glob(f"{stem}*.bt2l"))
        return len(matches) > 0
    # [P0041] end

    def _design_run_output_log_path(self) -> Path:
        if not self._active_design_output_dir:
            raise RuntimeError("No active Design Run output dir.")
        return Path(self._active_design_output_dir).expanduser().resolve() / "worker_stdout.log"

    def _append_design_run_output(self) -> None:
        if self._design_run_process is None or not self._active_design_output_dir:
            return
        data = bytes(self._design_run_process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if not data:
            return
        self._design_run_output_buffer.append(data)
        lines = [line.strip() for line in data.splitlines() if line.strip()]
        if lines:
            self._set_summary_text(
                f"Design Run active: {self._active_design_run_id} | last={lines[-1]}"
            )

    def _on_design_run_error(self, error, process) -> None:
        # FailedToStart emits no finished signal. Route only this owned failed
        # launch through the existing durable failure/finalization path.
        if process is not self._design_run_process or error != QProcess.FailedToStart:
            return
        self._design_run_output_buffer.append(f"Worker failed to start: {process.errorString()}\n")
        self._on_design_run_finished(-1, QProcess.CrashExit)

    def _on_design_run_started(self) -> None:
        runtime_context = self._runtime_context()
        if runtime_context is None or not self._active_design_run_id:
            return

        history_db_path = getattr(runtime_context, "history_db_path", None)
        if not history_db_path:
            return
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            QMessageBox.critical(
                self,
                "Asset DB Missing",
                "asset_db_path is missing from runtime_context.",
            )
            return

        # Only the actual QProcess.started signal establishes running state.
        targets_for_status = (
            [self._batch_current_target]
            if self._batch_active and self._batch_current_target is not None
            else self._targets
        )
        self._set_runtime_status_for_records(targets_for_status, "running")
        self._refresh_target_table()
        started_at = datetime.now(timezone.utc).isoformat()
        try:
            update_run_execution_status(
                history_db_path,
                run_id=self._active_design_run_id,
                run_status="running",
                notes_append="P0046 worker started.",
                started_at=started_at,
            )
        except Exception as exc:  # noqa: BLE001
            self._set_summary_text(
                f"Design Run started, but history update failed: {type(exc).__name__}: {exc}"
            )
            return

        self._set_summary_text(
            f"Design Run worker started: {self._active_design_run_id} | output_dir={self._active_design_output_dir}"
        )
        self.refresh_validation_summary()
        self._poll_run_status()

    def _cleanup_design_run_process(self) -> None:
        if self._design_run_process is not None:
            self._design_run_process.deleteLater()
        self._design_run_process = None
        self._design_run_output_buffer = []
        self._design_run_launch_error_message = ""
        self._abort_requested_by_user = False
        self._active_design_run_id = ""
        self._active_design_output_dir = ""
        self._update_action_states()
        self._poll_run_status()

    def _completion_target_display_name(self, records: list) -> str:
        # [P319B] A single Run Design covers whichever targets were loaded
        # at launch time (self._targets), not necessarily just one -- show
        # the single name when there's exactly one, otherwise a short
        # summary rather than silently picking just the first.
        names = [
            str(getattr(record, "target_name", "") or getattr(record, "target_id", "") or "").strip()
            for record in records
        ]
        names = [name for name in names if name]
        if not names:
            return "(unknown)"
        if len(names) == 1:
            return names[0]
        preview = ", ".join(names[:3])
        if len(names) > 3:
            preview += f", +{len(names) - 3} more"
        return f"{len(names)} targets ({preview})"

    def _on_design_run_finished(self, exit_code: int, exit_status) -> None:
        self._append_design_run_output()

        runtime_context = self._runtime_context()
        active_run_id = self._active_design_run_id
        active_output_dir = self._active_design_output_dir
        abort_requested = bool(self._abort_requested_by_user)

        if runtime_context is None or not active_run_id:
            self._cleanup_design_run_process()
            self._update_stop_run_button_state()
            return

        history_db_path = getattr(runtime_context, "history_db_path", None)
        if not history_db_path:
            self._cleanup_design_run_process()
            return

        combined_output = "".join(self._design_run_output_buffer).strip()
        finished_at = datetime.now(timezone.utc).isoformat()

        try:
            if abort_requested:
                self._set_summary_text(
                    f"Design Run aborted: {active_run_id} | output_dir={active_output_dir}"
                )
            elif int(exit_code) == 0:
                update_run_execution_status(
                    history_db_path,
                    run_id=active_run_id,
                    run_status="completed",
                    notes_append="P0046 worker completed.",
                    finished_at=finished_at,
                )
                self._set_summary_text(
                    f"Design Run completed: {active_run_id} | output_dir={active_output_dir}"
                )
                targets_for_status = (
                    [self._batch_current_target]
                    if self._batch_active and self._batch_current_target is not None
                    else self._targets
                )
                self._set_runtime_status_for_records(targets_for_status, "completed")
                self._refresh_target_table()
                if self._batch_active:
                    # [P319C] Individual batch-target completions never show
                    # a modal and never touch Results -- the run_id is only
                    # queued (pending_new_result state) for the batch-level
                    # summary in _finalize_batch_run.
                    self._batch_completed_run_ids.append(active_run_id)
                else:
                    # [P319B] Completion only *offers* to show the new
                    # result; Results is never changed just by this dialog
                    # appearing, and "Keep current results" is the default
                    # button (Enter/Esc/closing the box does nothing).
                    completion_box = QMessageBox(self)
                    completion_box.setIcon(QMessageBox.Information)
                    completion_box.setWindowTitle("Run completed")
                    completion_box.setText(
                        "Run completed\n\n"
                        f"Target: {self._completion_target_display_name(targets_for_status)}\n"
                        f"Run ID: {active_run_id}\n\n"
                        "The new result has been saved.\n\n"
                        "Display this run in Results?"
                    )
                    keep_button = completion_box.addButton("Keep current results", QMessageBox.RejectRole)
                    show_new_button = completion_box.addButton("Show new results", QMessageBox.AcceptRole)
                    completion_box.setDefaultButton(keep_button)
                    completion_box.exec_()

                    if completion_box.clickedButton() is show_new_button:
                        main_window = self.window()
                        show_results = getattr(main_window, "show_results_tab_for_run", None)
                        if callable(show_results):
                            show_results(active_run_id, refresh_now=True)
            else:
                update_run_execution_status(
                    history_db_path,
                    run_id=active_run_id,
                    run_status="failed",
                    notes_append=(
                        "P0046 worker failed. "
                        + (combined_output[-1000:] if combined_output else "No worker output.")
                    ),
                    finished_at=finished_at,
                )
                self._set_summary_text(
                    f"Design Run failed: {active_run_id} | output_dir={active_output_dir}"
                )
                targets_for_status = (
                    [self._batch_current_target]
                    if self._batch_active and self._batch_current_target is not None
                    else self._targets
                )
                self._set_runtime_status_for_records(targets_for_status, "failed")
                self._refresh_target_table()
                if self._batch_active:
                    self._batch_failures.append(
                        self._batch_current_target_name or active_run_id
                    )
                else:
                    QMessageBox.critical(
                        self,
                        "Design Run Failed",
                        "Design Run worker stub failed.\n\n"
                        f"run_id={active_run_id}\n"
                        f"exit_code={exit_code}",
                    )
        except Exception as exc:  # noqa: BLE001
            self._set_summary_text(
                f"Design Run finished, but history update failed: {type(exc).__name__}: {exc}"
            )
        finally:
            self._last_design_run_id = active_run_id
            self._last_design_output_dir = str(active_output_dir)
            self._cleanup_design_run_process()
            if self._batch_active:
                self._launch_next_batch_target()
            else:
                self.refresh_validation_summary()
                self._poll_run_status()

    def _start_design_run_worker(self, *, run_id: str, output_dir: Path) -> None:
        worker_script_path = self._design_run_stub_script_path().resolve()
        if not worker_script_path.exists():
            raise FileNotFoundError(f"Design Run stub script not found: {worker_script_path}")

        repo_root = worker_script_path.parents[3]
        src_root = repo_root / "src"

        process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("SPLIT_PROBE_WORKER_OWNER_PID", str(os.getpid()))
        # Select this package's parent for both checkout and installed wheels.
        # Inherited PYTHONPATH can otherwise shadow the qualified package.
        env.insert("PYTHONPATH", str(worker_script_path.parents[2]))
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(repo_root))

        process.setProgram(sys.executable)
        process.setArguments(
            [
                "-m",
                "split_probe_designer.jobs.design_run_stub",
                "--run-id",
                str(run_id),
                "--output-dir",
                str(output_dir),
            ]
        )
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(self._append_design_run_output)
        process.started.connect(self._on_design_run_started)
        process.errorOccurred.connect(lambda error, owned=process: self._on_design_run_error(error, owned))
        process.finished.connect(self._on_design_run_finished)

        print(f"[WORKER-LAUNCH] worker_script_path={worker_script_path}")
        print(f"[WORKER-LAUNCH] repo_root={repo_root}")
        print(f"[WORKER-LAUNCH] src_root={src_root}")
        print(f"[WORKER-LAUNCH] PYTHONPATH={env.value('PYTHONPATH')}")

        self._design_run_process = process
        self._update_stop_run_button_state()
        self._design_run_output_buffer = []
        self._active_design_run_id = str(run_id)
        self._active_design_output_dir = str(output_dir)
        self._update_action_states()
        process.start()
        self._update_stop_run_button_state()
    # [P0039] end

    # [P0040] begin

    def _selected_engine_preflight_errors(self) -> list[str]:
        snapshot = self._design_run_defaults_snapshot()
        if str(snapshot.get("full_probe_qc_engine", "none") or "none").strip().lower() != "rnastructure":
            return []
        runtime_context = self._runtime_context()
        asset_db_path = (runtime_context.get("asset_db_path") if isinstance(runtime_context, dict)
                         else getattr(runtime_context, "asset_db_path", None))
        if not asset_db_path:
            return ["RNAstructure is selected but the asset DB is unavailable."]
        try:
            from split_probe_designer.full_probe_qc.rnastructure_adapter import resolve_execution_environment
            # Reuse the worker's existing executable/DNA-table resolver; no
            # scientific calculation or new equivalence rule is introduced.
            resolve_execution_environment({"asset_db_path": str(asset_db_path)})
        except Exception as exc:  # noqa: BLE001 - report before allocating a run.
            return [f"RNAstructure is selected but its required environment is unavailable: {exc}"]
        return []

    def _collect_preflight_errors(self) -> list[str]:
        errors: list[str] = []

        if not self._targets:
            errors.append("No targets are loaded.")
            return errors

        errors.extend(chemistry_errors(self._design_run_defaults_snapshot().get("primer3") or {}))
        errors.extend(RunSetupTab._selected_engine_preflight_errors(self))

        selector_state = self._selector_requirement_state()

        if not selector_state.get("has_required_genome"):
            errors.append("A ready Genome Resource is required.")
        adaptor_pair_id = self._selected_adaptor_pair_id()
        if not adaptor_pair_id:
            errors.append("Adaptor Pair is required.")

        seen_target_ids: set[str] = set()
        duplicate_target_ids: list[str] = []

        for index, record in enumerate(self._targets, start=1):
            target_id = str(getattr(record, "target_id", "") or "").strip()
            target_name = str(getattr(record, "target_name", "") or "").strip()
            sequence = str(getattr(record, "sequence", "") or "").strip()
            invalid_count = int(getattr(record, "invalid_count", 0) or 0)
            length = int(getattr(record, "length", 0) or 0)

            label = target_id or target_name or f"row{index}"

            if not target_id:
                errors.append(f"Target row {index} is missing target_id.")
            elif target_id in seen_target_ids:
                duplicate_target_ids.append(target_id)
            else:
                seen_target_ids.add(target_id)

            if not sequence:
                errors.append(f"Target {label} has an empty sequence.")
            if length <= 0:
                errors.append(f"Target {label} has non-positive length.")
            if invalid_count > 0:
                errors.append(f"Target {label} contains invalid sequence characters.")

        if duplicate_target_ids:
            duplicate_text = ", ".join(sorted(set(duplicate_target_ids)))
            errors.append(f"Duplicate target_id values are present: {duplicate_text}")

        try:
            run_id = self._make_design_run_id()
            output_dir = self._run_output_root() / run_id
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Could not resolve run output root: {type(exc).__name__}: {exc}")
            output_dir = None

        if output_dir is not None and output_dir.exists():
            errors.append(f"Output directory already exists: {output_dir}")

        resolved_bowtie2_prefix = str(selector_state.get("resolved_bowtie2_index_prefix", "") or "").strip()
        if not resolved_bowtie2_prefix:
            errors.append("Resolved Bowtie2 index prefix is missing.")
        elif not self._has_bowtie2_index_files(resolved_bowtie2_prefix):
            errors.append(f"Resolved Bowtie2 index files are missing: {resolved_bowtie2_prefix}")

        resolved_blast_prefix = str(selector_state.get("resolved_blast_db_prefix", "") or "").strip()
        if not resolved_blast_prefix:
            errors.append("Resolved BLAST DB prefix is missing.")
        else:
            missing_blast_files = [
                suffix
                for suffix in (".nhr", ".nin", ".nsq")
                if not Path(f"{resolved_blast_prefix}{suffix}").exists()
            ]
            if missing_blast_files:
                errors.append(
                    "Resolved BLAST DB files are missing: "
                    f"{resolved_blast_prefix} ({', '.join(missing_blast_files)})"
                )

        if shutil.which("bowtie2") is None:
            errors.append("bowtie2 executable is not available on PATH.")
        if shutil.which("blastn") is None:
            errors.append("blastn executable is not available on PATH.")

        try:
            script_path = self._design_run_stub_script_path()
            if not script_path.exists():
                errors.append(f"Design Run stub script is missing: {script_path}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Could not resolve Design Run stub script path: {type(exc).__name__}: {exc}")

        return errors

    def _format_preflight_error_message(self, errors: list[str]) -> str:
        lines = ["Design Run preflight failed:", ""]
        for item in errors:
            lines.append(f"- {item}")
        return "\n".join(lines)
    # [P0040] end

    def _checked_target_records(self) -> list[TargetRecord]:
        return [record for record in self._targets if bool(getattr(record, "checked", True))]

    def _run_checked_targets(self) -> None:
        if self._design_run_process is not None:
            QMessageBox.information(
                self,
                "Run Design",
                "A design run is already active.",
            )
            return

        # Settings may have changed since the last Run Setup activation.
        self.refresh_validation_summary()
        if not self._can_run_design():
            self._run_design()  # Present the existing validation warning, without queuing targets.
            return

        checked_records = self._checked_target_records()
        if not checked_records:
            QMessageBox.information(
                self,
                "Run Design",
                "No checked targets are selected for Run Design.",
            )
            return

        self._target_runtime_status_by_id = {}
        self._set_runtime_status_for_records(checked_records, "queued")
        self._refresh_target_table()
        self._batch_active = True
        self._batch_queue = list(checked_records)
        self._batch_total = len(checked_records)
        self._batch_id = f"BATCH_{uuid.uuid4().hex[:12].upper()}"
        self._batch_index = 0
        self._batch_failures = []
        self._batch_completed_run_ids = []
        self._batch_current_target_name = ""
        self._launch_next_batch_target()

    def _launch_next_batch_target(self) -> None:
        if not self._batch_active:
            return

        if not self._batch_queue:
            self._finalize_batch_run()
            return

        current = self._batch_queue.pop(0)
        self._batch_index += 1
        self._batch_current_target = current
        self._batch_current_target_name = str(
            getattr(current, "target_name", "") or getattr(current, "target_id", "")
        ).strip()
        self._set_runtime_status_for_target_id(current.target_id, "queued")
        self._refresh_target_table()

        self._set_summary_text(
            f"Run Design preparing {self._batch_index}/{self._batch_total}: {self._batch_current_target_name}"
        )
        if self._run_design() is False:
            self._set_runtime_status_for_target_id(current.target_id, "blocked")
            self._set_runtime_status_for_records(self._batch_queue, "cancelled")
            self._batch_failures.append(self._batch_current_target_name)
            completed = len(self._batch_completed_run_ids)
            failed = len(self._batch_failures)
            cancelled = len(self._batch_queue)
            self._batch_active = False
            self._batch_queue = []
            self._batch_current_target = None
            self._batch_current_target_name = ""
            self._batch_total = 0
            self._batch_index = 0
            self._batch_id = None
            self._refresh_target_table()
            self._update_stop_run_button_state()
            self.refresh_validation_summary()
            self._set_summary_text(
                "Run Design blocked before worker launch; no new worker is running. "
                f"Batch completed={completed}, failed={failed}, cancelled_remaining={cancelled}."
            )

    def _finalize_batch_run(self) -> None:
        completed = len(self._batch_completed_run_ids)
        failed = len(self._batch_failures)
        cancelled_remaining = len(self._batch_queue)
        stopped_by_user = bool(self._batch_stop_requested)
        # [P319D] Captured before batch state is cleared below -- both are
        # needed for the summary dialog's "Show latest completed run" /
        # "Open batch results..." actions.
        batch_id = self._batch_id
        latest_completed_run_id = self._batch_completed_run_ids[-1] if self._batch_completed_run_ids else ""

        self._batch_active = False
        self._batch_queue = []
        self._batch_total = 0
        self._batch_id = None
        self._batch_index = 0
        self._batch_current_target_name = ""
        self._batch_current_target = None
        self._batch_stop_requested = False

        self._refresh_target_table()
        self._update_stop_run_button_state()
        self.refresh_validation_summary()

        summary_lines = [
            "Run Design stopped by user." if stopped_by_user else "Run Design finished.",
            "",
            f"Batch: {batch_id or '(unknown)'}",
            f"Completed: {completed}",
            f"Failed: {failed}",
            f"Cancelled remaining: {cancelled_remaining}",
        ]
        if latest_completed_run_id:
            summary_lines.append(f"Latest completed run: {latest_completed_run_id}")
        if self._batch_failures:
            summary_lines.append("")
            summary_lines.append("Failed targets:")
            summary_lines.extend(self._batch_failures[:20])

        self._set_summary_text(
            (
                f"Run Design stopped: completed={completed}, failed={failed}, cancelled_remaining={cancelled_remaining}"
                if stopped_by_user
                else f"Run Design completed: completed={completed}, failed={failed}, cancelled_remaining={cancelled_remaining}"
            )
        )

        # [P319D] One summary dialog for the whole batch. Results is never
        # changed just by this dialog appearing -- "Keep current results"
        # is the default button, and "Show latest completed run" is only
        # offered at all when at least one target actually succeeded
        # (P319G: zero-success batches must not offer it).
        summary_box = QMessageBox(self)
        summary_box.setIcon(QMessageBox.Information)
        summary_box.setWindowTitle("Run Design Batch Completed")
        summary_box.setText("\n".join(summary_lines))

        keep_button = summary_box.addButton("Keep current results", QMessageBox.RejectRole)
        show_latest_button = (
            summary_box.addButton("Show latest completed run", QMessageBox.AcceptRole)
            if latest_completed_run_id
            else None
        )
        open_batch_button = summary_box.addButton("Open batch results...", QMessageBox.ActionRole)
        summary_box.setDefaultButton(keep_button)
        summary_box.exec_()

        clicked = summary_box.clickedButton()
        if show_latest_button is not None and clicked is show_latest_button:
            main_window = self.window()
            show_results = getattr(main_window, "show_results_tab_for_run", None)
            if callable(show_results):
                show_results(latest_completed_run_id, refresh_now=True)
        elif clicked is open_batch_button:
            self._open_batch_results(batch_id)

    def _open_batch_results(self, batch_id: str | None) -> None:
        # [P319D/E] Reuses the existing Saved Results dialog (no new
        # history-browsing dialog) and highlights this batch's rows rather
        # than adding new filter UI.
        runtime_context = self._runtime_context()
        history_db_path = (
            getattr(runtime_context, "history_db_path", None) if runtime_context is not None else None
        )
        if not history_db_path:
            return

        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        dialog = SavedRunsDialog(
            self,
            history_db_path=str(history_db_path),
            initial_batch_id=str(batch_id or ""),
        )
        if not dialog.exec_():
            return

        action = str(dialog.selected_action() or "set_run_id").strip().lower()
        if action != "set_run_id":
            # Append Targets from this entry point is out of scope for
            # P319 -- the dialog simply closes with no further action.
            return

        run_id = str(dialog.selected_run_id() or "").strip()
        if not run_id:
            return
        main_window = self.window()
        show_results = getattr(main_window, "show_results_tab_for_run", None)
        if callable(show_results):
            show_results(run_id, refresh_now=True)

    def _update_stop_run_button_state(self) -> None:
        active = self.has_active_design_worker()
        self.stop_run_button.setEnabled(active)
        self.stop_run_button.setText("Stop Batch" if active and self._batch_active else "Stop Run")

    def _stop_active_run(self) -> None:
        if not self.has_active_design_worker():
            self._update_stop_run_button_state()
            QMessageBox.information(
                self,
                "Stop Run",
                "No active design run is currently running.",
            )
            return

        if self._batch_active:
            title = "Stop Batch Run"
            message = (
                "A batch run is currently active.\n\n"
                "Stopping now will terminate the current run and cancel the remaining queued targets.\n\n"
                f"Current target: {self._batch_current_target_name or '<unknown>'}\n"
                f"run_id={self._active_design_run_id or '<unknown>'}\n"
                f"output_dir={self._active_design_output_dir or '<unknown>'}\n\n"
                "Do you want to stop the batch?"
            )
        else:
            title = "Stop Design Run"
            message = (
                "A design run is currently active.\n\n"
                "Stopping now will terminate the current run.\n\n"
                f"run_id={self._active_design_run_id or '<unknown>'}\n"
                f"output_dir={self._active_design_output_dir or '<unknown>'}\n\n"
                "Do you want to stop the run?"
            )

        decision = QMessageBox.question(
            self,
            title,
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if decision != QMessageBox.Yes:
            return

        if self._batch_active:
            self._batch_queue = []
            self._batch_stop_requested = True
        else:
            self._batch_stop_requested = False

        self.request_abort_active_design_worker()
        self._update_stop_run_button_state()

    def _run_design(self) -> bool:
        self._update_stop_run_button_state()
        targets_for_run = (
            [self._batch_current_target]
            if self._batch_active and self._batch_current_target is not None
            else self._targets
        )
        self.refresh_validation_summary()
        if not self._can_run_design():
            QMessageBox.warning(
                self,
                "Run Design Unavailable",
                "Fix validation errors before running the design skeleton.",
            )
            return False

        runtime_context = self._runtime_context()
        if isinstance(runtime_context, dict):
            asset_db_path = runtime_context.get("asset_db_path")
        else:
            asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            raise RuntimeError("asset_db_path is missing from runtime context")

        if runtime_context is None:
            QMessageBox.critical(
                self,
                "Runtime Context Missing",
                "runtime_context is not available. Cannot start Design Run.",
            )
            return False

        history_db_path = getattr(runtime_context, "history_db_path", None)
        if not history_db_path:
            QMessageBox.critical(
                self,
                "History DB Missing",
                "history_db_path is missing from runtime_context.",
            )
            return False

        self._reload_adaptor_pair_selector()
        selector_state = self._selector_requirement_state()
        preflight_errors = self._collect_preflight_errors()
        if preflight_errors:
            message = self._format_preflight_error_message(preflight_errors)
            self._set_summary_text("Design Run preflight failed.")
            QMessageBox.warning(
                self,
                "Run Design Preflight Failed",
                message,
            )
            self.refresh_validation_summary()
            self._poll_run_status()
            return False

        try:
            require_current_source_qualified()
        except Exception as exc:  # noqa: BLE001 - fail closed at the UI boundary.
            self._set_runtime_status_for_records(targets_for_run, "blocked")
            self._refresh_target_table()
            self._set_summary_text("Design Run blocked: source qualification failed.")
            QMessageBox.critical(
                self,
                "Source Qualification Failed",
                "The imported application source is not qualified for execution.\n\n"
                f"{type(exc).__name__}: {exc}",
            )
            return False

        run_id = self._make_design_run_id()
        run_root = self._run_output_root()
        parent_stat = run_root.lstat()
        self._preparation_parent_identity = (parent_stat.st_dev, parent_stat.st_ino)
        output_dir = run_root / run_id
        target_ids_for_run = [
            str(getattr(record, "target_id", "") or "").strip()
            for record in targets_for_run
            if str(getattr(record, "target_id", "") or "").strip()
        ]
        annotation_rows = list_target_annotations(
            asset_db_path,
            target_ids=target_ids_for_run,
        )

        try:
            self._write_design_run_files(
                output_dir,
                run_id=run_id,
                selector_state=selector_state,
                targets=targets_for_run,
            )
            from split_probe_designer.io._owned_directory import _validate_binding
            _validate_binding(output_dir, self._prepared_directory_binding)
            from split_probe_designer.application.preparation import register_prepared_run
            register_prepared_run(
                self._prepared_run,
                display_name=self._resource_snapshot_display_name("Design run", selector_state),
                notes="Created from Run Design skeleton. " + self._resource_snapshot_notes(selector_state),
                batch_id=self._batch_id if self._batch_active else None,
                batch_index=self._batch_index if self._batch_active else None,
                batch_total=self._batch_total if self._batch_active else None,
                annotation_rows=annotation_rows,
            )
        except Exception as exc:  # noqa: BLE001
            # Preserve preparation evidence. mkdir(exist_ok=False) can fail on
            # a pre-existing or concurrently allocated directory; this caller
            # must never delete a path whose ownership it cannot prove.
            # A failed preparation always needs a fresh run identity.
            QMessageBox.critical(
                self,
                "Run Design Failed",
                f"Could not create Design Run skeleton.\n\n{type(exc).__name__}: {exc}",
            )
            return False

        self._last_design_run_id = run_id
        self._last_design_output_dir = str(output_dir)

        try:
            from split_probe_designer.io._owned_directory import _validate_binding
            _validate_binding(output_dir, self._prepared_directory_binding)
            self._start_design_run_worker(
                run_id=run_id,
                output_dir=output_dir,
            )
        except Exception as exc:  # noqa: BLE001
            try:
                update_run_execution_status(
                    history_db_path,
                    run_id=run_id,
                    run_status="failed",
                    notes_append=f"P0046 worker launch failed: {type(exc).__name__}: {exc}",
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
            except Exception:
                pass
            QMessageBox.critical(
                self,
                "Run Design Failed",
                f"Design Run skeleton was created, but worker launch failed.\n\n{type(exc).__name__}: {exc}",
            )
            self.refresh_validation_summary()
            self._poll_run_status()
            return False

        self._set_summary_text(
            "Design Run skeleton created and worker launch requested: "
            f"{run_id} | output_dir={output_dir}"
        )
        self.refresh_validation_summary()
        self._poll_run_status()
        return True

    def _target_status_counts(self) -> dict[str, int]:
        return {
            "target_count": len(self._targets),
            "loaded_targets": sum(1 for record in self._targets if record.status == "loaded"),
            "ambiguous_targets": sum(1 for record in self._targets if record.status == "contains_ambiguity"),
            "invalid_targets": sum(1 for record in self._targets if record.status == "invalid_chars"),
            "ambiguous_only_targets": sum(1 for record in self._targets if record.status == "ambiguous_only"),
            "empty_targets": sum(1 for record in self._targets if record.status == "empty"),
        }

    def _update_action_states(self) -> None:
        has_targets = len(self._targets) > 0
        self.clear_targets_button.setEnabled(has_targets)
        self.run_design_button.setEnabled(self._can_run_design())
        # [P0027b] begin
        # Keep this button clickable even during startup, because runtime_context
        # may be injected after widget construction. The click handler itself
        # performs the real runtime/history DB checks and shows explicit errors.
        # [P0027b] end

    def _append_targets(self, records: list[TargetRecord]) -> None:
        if not records:
            return

        start_index = len(self._targets) + 1
        normalized_records: list[TargetRecord] = []
        for offset, record in enumerate(records):
            normalized_records.append(
                TargetRecord(
                    target_id=f"T{start_index + offset:03d}",
                    target_name=record.target_name,
                    sequence=record.sequence,
                    length=record.length,
                    canonical_count=record.canonical_count,
                    ambiguous_count=record.ambiguous_count,
                    invalid_count=record.invalid_count,
                    status=record.status,
                    checked=True,
                )
            )

        self._targets.extend(normalized_records)
        self._refresh_target_table()
        self.refresh_validation_summary()

    def restore_targets(self, records: list[dict], *, mode: str = "replace") -> None:
        normalized = []

        for row in records or []:
            sequence = str((row or {}).get("sequence") or "").strip()
            if not sequence:
                continue

            target_name = str((row or {}).get("target_name") or "").strip() or "unnamed_target"
            target_id = str((row or {}).get("target_id") or "").strip() or None

            normalized.append(
                build_target_record(
                    target_name,
                    sequence,
                    target_id=target_id,
                )
            )

        if not normalized:
            QMessageBox.information(
                self,
                "Restore Targets",
                "No target records were available to restore.",
            )
            return

        if str(mode or "").strip().lower() == "replace":
            self._clear_targets()

        self._append_targets(normalized)
        QMessageBox.information(
            self,
            "Restore Targets",
            f"Restored {len(normalized)} target(s).",
        )

    def _load_fasta_paths(self, paths: list[str]) -> None:
        loaded_total = 0
        failures: list[str] = []

        for raw_path in paths:
            path = str(raw_path or "").strip()
            if not path:
                continue
            try:
                records = load_fasta_file(path)
                if records:
                    self._append_targets(records)
                    loaded_total += len(records)
            except Exception as exc:
                failures.append(f"{path}: {exc}")

        if failures:
            QMessageBox.warning(
                self,
                "FASTA Import",
                "Some dropped files could not be loaded.\n\n" + "\n".join(failures[:10]),
            )

    def _load_fasta(self) -> None:
        selected_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select FASTA File",
            str(Path.home()),
            "FASTA Files (*.fa *.fasta *.fna *.txt);;All Files (*)",
        )
        if not selected_path:
            return

        self._load_fasta_paths([selected_path])

    def _open_paste_dialog(self) -> None:
        dialog = PasteSequenceDialog(self, next_target_index=len(self._targets) + 1)
        if dialog.exec_() != dialog.Accepted:
            return

        record = dialog.get_record()
        if record is None:
            return

        self._append_targets([record])

    def _combined_target_status_label(self, record: TargetRecord) -> str:
        base = str(getattr(record, "status", "") or "").strip()
        runtime = str(self._target_runtime_status_by_id.get(record.target_id, "") or "").strip()
        if base and runtime:
            return f"{base} | {runtime}"
        return runtime or base or ""

    def _set_runtime_status_for_records(self, records, runtime_status: str) -> None:
        runtime_status = str(runtime_status or "").strip()
        for record in records or []:
            target_id = str(getattr(record, "target_id", "") or "").strip()
            if not target_id:
                continue
            if runtime_status:
                self._target_runtime_status_by_id[target_id] = runtime_status
            else:
                self._target_runtime_status_by_id.pop(target_id, None)

    def _set_runtime_status_for_target_id(self, target_id: str, runtime_status: str) -> None:
        target_id = str(target_id or "").strip()
        if not target_id:
            return
        runtime_status = str(runtime_status or "").strip()
        if runtime_status:
            self._target_runtime_status_by_id[target_id] = runtime_status
        else:
            self._target_runtime_status_by_id.pop(target_id, None)

    def _on_target_table_item_changed(self, item: QTableWidgetItem) -> None:
        if item is None:
            return
        if item.column() != 0:
            return
        row_index = item.row()
        if not (0 <= row_index < len(self._targets)):
            return
        checked = item.checkState() == Qt.Checked
        record = self._targets[row_index]
        if getattr(record, "checked", True) == checked:
            return
        self._targets[row_index] = TargetRecord(
            target_id=record.target_id,
            target_name=record.target_name,
            sequence=record.sequence,
            length=record.length,
            canonical_count=record.canonical_count,
            ambiguous_count=record.ambiguous_count,
            invalid_count=record.invalid_count,
            status=record.status,
            checked=checked,
        )
        checked_count = sum(1 for rec in self._targets if getattr(rec, "checked", True))
        self.target_count_label.setText(f"Targets: {len(self._targets)} (checked: {checked_count})")

    def _set_all_target_checks(self, checked: bool) -> None:
        updated = []
        for record in self._targets:
            updated.append(
                TargetRecord(
                    target_id=record.target_id,
                    target_name=record.target_name,
                    sequence=record.sequence,
                    length=record.length,
                    canonical_count=record.canonical_count,
                    ambiguous_count=record.ambiguous_count,
                    invalid_count=record.invalid_count,
                    status=record.status,
                    checked=bool(checked),
                )
            )
        self._targets = updated
        self._refresh_target_table()

    def _check_all_targets(self) -> None:
        self._set_all_target_checks(True)

    def _clear_all_target_checks(self) -> None:
        self._set_all_target_checks(False)

    def _invert_target_checks(self) -> None:
        updated = []
        for record in self._targets:
            current = bool(getattr(record, "checked", True))
            updated.append(
                TargetRecord(
                    target_id=record.target_id,
                    target_name=record.target_name,
                    sequence=record.sequence,
                    length=record.length,
                    canonical_count=record.canonical_count,
                    ambiguous_count=record.ambiguous_count,
                    invalid_count=record.invalid_count,
                    status=record.status,
                    checked=not current,
                )
            )
        self._targets = updated
        self._refresh_target_table()

    def _delete_checked_targets(self) -> None:
        kept = [record for record in self._targets if not bool(getattr(record, "checked", True))]
        self._targets = kept
        self._refresh_target_table()
        self.refresh_validation_summary()

    def _clear_targets(self) -> None:
        self._targets.clear()
        self.target_table.setRowCount(0)
        self.target_count_label.setText("Targets: 0")
        self.target_preview_label.setText("No target loaded yet. Sequence preview will appear here.")
        self._last_saved_run_id = ""
        self._last_preview_run_id = ""
        self._last_applied_preview_run_id = ""
        self._last_reapplied_target_snapshot_run_id = ""
        self._update_action_states()
        self.refresh_validation_summary()

    def _update_preview_from_selection(self) -> None:
        selected_rows = self.target_table.selectionModel().selectedRows()
        if not selected_rows:
            if self._targets:
                self.target_preview_label.setText(build_target_preview(self._targets[0]))
            return

        row = selected_rows[0].row()
        if 0 <= row < len(self._targets):
            self.target_preview_label.setText(build_target_preview(self._targets[row]))

    def _collect_preview_text(self) -> str:
        runtime_context = self._runtime_context()
        selector_state = self._selector_requirement_state()
        counts = self._target_status_counts()
        env_status, env_message = self._read_environment_test_status()

        lines: list[str] = []
        lines.append("=== Run Setup Preview (Skeleton) ===")
        lines.append("")
        lines.append("[Runtime Context]")
        lines.append(f"asset_store_path = {getattr(runtime_context, 'asset_store_path', '') if runtime_context else ''}")
        lines.append(f"history_store_path = {getattr(runtime_context, 'history_store_path', '') if runtime_context else ''}")
        lines.append(f"asset_db_path = {getattr(runtime_context, 'asset_db_path', '') if runtime_context else ''}")
        lines.append(f"history_db_path = {getattr(runtime_context, 'history_db_path', '') if runtime_context else ''}")
        lines.append("")
        lines.append("[External Tools]")
        lines.append(f"status = {env_status}")
        lines.append(f"message = {env_message}")
        lines.append("")
        lines.append(f"selected_genome_resource_id = {selector_state['selected_genome_id']}")
        lines.append(f"resolved_bowtie2_index_id = {selector_state.get('resolved_bowtie2_index_id', '')}")
        lines.append(f"resolved_blast_db_id = {selector_state.get('resolved_blast_db_id', '')}")
        lines.append(f"source_ready = {selector_state.get('source_ready', False)}")
        lines.append(f"bowtie2_ready = {selector_state.get('bowtie2_ready', False)}")
        lines.append(f"blast_ready = {selector_state.get('blast_ready', False)}")
        lines.append(f"selected_adapter_library_id = {selector_state['selected_adapter_library_id']}")
        adaptor_pair_id = self._selected_adaptor_pair_id()
        adaptor_pair = self._selected_adaptor_pair_details()
        adaptor_ids = self._selected_adaptor_ids()
        selected_sequence_assets = list(self._selected_sequence_asset_records() or [])
        lines.append(f"selected_adaptor_pair_id = {adaptor_pair_id}")
        if adaptor_pair:
            lines.append(
                "selected_adaptor_pair = "
                f"{adaptor_pair.get('pair_name', '')} | "
                f"5'={adaptor_pair.get('adaptor_5p_asset_id', '')} "
                f"(len={adaptor_pair.get('adaptor_5p_length_nt', 0)}, spacer={adaptor_pair.get('adaptor_5p_spacer_seq', '')}) | "
                f"3'={adaptor_pair.get('adaptor_3p_asset_id', '')} "
                f"(len={adaptor_pair.get('adaptor_3p_length_nt', 0)}, spacer={adaptor_pair.get('adaptor_3p_spacer_seq', '')})"
            )
        else:
            lines.append("selected_adaptor_pair = <none>")
        lines.append(f"selected_adaptor_5p_id = {adaptor_ids.get('5p', '')}")
        lines.append(f"selected_adaptor_3p_id = {adaptor_ids.get('3p', '')}")
        lines.append(f"selected_adaptor_record_count = {len(self._selected_adaptor_records())}")
        lines.append(f"selected_sequence_asset_count = {len(selected_sequence_assets)}")
        if selected_sequence_assets:
            for row in selected_sequence_assets:
                lines.append(
                    "selected_sequence_asset = "
                    f"{row.get('asset_id', '')} | kind={row.get('asset_kind', '')} | "
                    f"display_name={row.get('display_name', '')} | side={row.get('probe_side', '')} | "
                    f"spacer={row.get('spacer_seq', '')}"
                )
        else:
            lines.append("selected_sequence_asset = <none>")
        lines.append(f"selected_score_profile_id = {selector_state['selected_score_profile_id']}")
        lines.append(f"selected_primer3_profile_id = {selector_state['selected_primer3_profile_id']}")
        lines.append(f"selected_annotation_mode = {selector_state['selected_annotation_mode']}")
        lines.append(f"selected_sweep_preset = {selector_state['selected_sweep_preset']}")
        lines.append("")
        lines.append("[Target Summary]")
        lines.append(f"target_count = {counts['target_count']}")
        lines.append(f"loaded_targets = {counts['loaded_targets']}")
        lines.append(f"ambiguous_targets = {counts['ambiguous_targets']}")
        lines.append(f"ambiguous_only_targets = {counts['ambiguous_only_targets']}")
        lines.append(f"invalid_targets = {counts['invalid_targets']}")
        lines.append(f"empty_targets = {counts['empty_targets']}")
        lines.append("")
        lines.append("[Targets]")
        if not self._targets:
            lines.append("<no targets loaded>")
        else:
            for record in self._targets:
                lines.append(
                    f"{record.target_id} | {record.target_name} | "
                    f"len={record.length} | status={record.status} | "
                    f"canonical={record.canonical_count} | ambiguous={record.ambiguous_count} | invalid={record.invalid_count}"
                )
        lines.append("")
        lines.append("[Validation]")
        lines.append(f"blocking_errors = {self._last_blocking_errors}")
        lines.append("run_design_enabled = False")
        return "\n".join(lines)

    def _set_combo_by_data(self, combo, target_value: str) -> bool:
        normalized = str(target_value or "").strip()
        if not normalized:
            combo.setCurrentIndex(0)
            return True

        for index in range(combo.count()):
            data = combo.itemData(index)
            if str(data or "").strip() == normalized:
                combo.setCurrentIndex(index)
                return True
        return False

    def _persist_current_selector_state_to_asset_db(self) -> None:
        runtime_context = self._runtime_context()
        if runtime_context is None:
            raise ValueError("runtime_context is not available.")

        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if not asset_db_path:
            raise ValueError("asset_db_path is missing from runtime_context.")

        selector_state = self._selector_requirement_state()
        set_run_selector_state(
            asset_db_path,
            selected_genome_id=str(selector_state["selected_genome_id"]),
            selected_adapter_library_id=str(selector_state["selected_adapter_library_id"]),
            selected_score_profile_id=str(selector_state["selected_score_profile_id"]),
            selected_primer3_profile_id=str(selector_state["selected_primer3_profile_id"]),
            selected_annotation_mode=str(selector_state["selected_annotation_mode"]),
            selected_sweep_preset=str(selector_state["selected_sweep_preset"]),
            full_probe_qc_engine=str((self._design_run_defaults_snapshot().get("full_probe_qc_engine", "viennarna") or "viennarna")),
        )

    def _status_output_dir_path(self) -> Path | None:
        chosen = self._active_design_output_dir or self._last_design_output_dir
        if not chosen:
            return None
        return Path(chosen).expanduser().resolve()

    def _status_file_payload(self) -> tuple[Path | None, dict[str, object] | None]:
        output_dir = self._status_output_dir_path()
        if output_dir is None:
            return None, None

        status_path = output_dir / "worker_status.json"
        if status_path.exists():
            try:
                return output_dir, json.loads(status_path.read_text(encoding="utf-8"))
            except Exception:
                return output_dir, None
        return output_dir, None

    def _set_run_status_labels(
        self,
        *,
        state_text: str,
        run_id_text: str,
        output_dir_text: str,
        message_text: str,
    ) -> None:
        parts = [f"Design Run {state_text}"]
        if run_id_text and run_id_text != "-":
            parts.append(f"run_id={run_id_text}")
        if message_text and message_text != "-":
            parts.append(message_text)
        if output_dir_text and output_dir_text != "-":
            parts.append(f"output={output_dir_text}")
        self._set_summary_text(" | ".join(parts))

    def _run_status_from_history_db(self, run_id: str | None) -> tuple[str | None, str | None]:
        runtime_context = self._runtime_context()
        history_db_path = str(getattr(runtime_context, "history_db_path", "") or "").strip() if runtime_context else ""
        run_id_text = str(run_id or "").strip()
        if not history_db_path or not run_id_text:
            return None, None

        try:
            # Polling must never recreate a deleted history database.
            uri = Path(history_db_path).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT run_status, notes FROM run WHERE run_id = ? LIMIT 1",
                    (run_id_text,),
                ).fetchone()
        except sqlite3.Error as exc:
            logging.warning(
                "run status DB read failed for run_id=%s path=%s: %s",
                run_id_text, history_db_path, exc,
            )
            return "unknown", f"History DB unavailable: {exc}"

        if row is None:
            return None, None
        state_text = str(row["run_status"] or "").strip() or None
        notes_text = str(row["notes"] or "").strip() or None
        return state_text, notes_text

    def _poll_run_status(self) -> None:
        if self._status_polling_stopped:
            return
        output_dir, payload = self._status_file_payload()

        if payload is not None:
            state_text = str(payload.get("status", "-") or "-")
            run_id_text = str(
                payload.get("run_id", self._active_design_run_id or self._last_design_run_id) or "-"
            )
            message_text = str(payload.get("message", "-") or "-")
            self._set_run_status_labels(
                state_text=state_text,
                run_id_text=run_id_text,
                output_dir_text=str(output_dir) if output_dir is not None else "-",
                message_text=message_text,
            )
            return

        if self.has_active_design_worker():
            self._set_run_status_labels(
                state_text="running",
                run_id_text=self._active_design_run_id or "-",
                output_dir_text=str(output_dir) if output_dir is not None else "-",
                message_text="Launch requested or worker is starting.",
            )
            return

        if output_dir is not None:
            run_id_text = self._last_design_run_id or "-"
            db_state_text, db_message_text = self._run_status_from_history_db(run_id_text)
            self._set_run_status_labels(
                state_text=db_state_text or "unknown",
                run_id_text=run_id_text,
                output_dir_text=str(output_dir),
                message_text=db_message_text or "No worker_status.json was found for the latest run.",
            )

    def has_active_design_worker(self) -> bool:
        process = self._design_run_process
        if process is None:
            return False
        return process.state() != QProcess.NotRunning

    def active_design_worker_close_message(self) -> str:
        return (
            "Design Run is still running.\n\n"
            "Closing now may interrupt the run and leave partial outputs.\n\n"
            f"run_id={self._active_design_run_id or '<unknown>'}\n"
            f"output_dir={self._active_design_output_dir or '<unknown>'}\n\n"
            "Do you want to stop the run and close the app?"
        )

    def request_abort_active_design_worker(self) -> bool:
        process = self._design_run_process
        if process is None:
            return True

        self._abort_requested_by_user = True

        runtime_context = self._runtime_context()
        run_id = self._active_design_run_id
        output_dir = self._active_design_output_dir
        finished_at = datetime.now(timezone.utc).isoformat()
        abort_warnings: list[str] = []

        try:
            if sys.platform == "linux" and int(process.processId()) > 0:
                from split_probe_designer.process_ownership import terminate_tree
                terminate_tree(int(process.processId()))
                if not process.waitForFinished(2000):
                    raise RuntimeError("Owned worker did not exit after process-tree cleanup")
            elif sys.platform == "darwin" and int(process.processId()) > 0:
                from split_probe_designer.process_ownership import (
                    mac_process_identity_is_live,
                    terminate_worker_descendants_macos,
                )
                worker_pid = int(process.processId())
                cleanup = terminate_worker_descendants_macos(worker_pid)
                worker_identity = next(
                    item for item in cleanup["identities"] if item["pid"] == worker_pid
                )
                process.terminate()
                if not process.waitForFinished(3000):
                    process.kill()
                    if not process.waitForFinished(2000):
                        if mac_process_identity_is_live(worker_pid, worker_identity["start"]):
                            raise RuntimeError("Owned worker did not exit after Darwin cleanup")
                        # Qt can retain a stale Running state after an externally
                        # verified child exit; close its channels before disposal.
                        process.setProcessState(QProcess.NotRunning)
                        process.close()
            elif process.state() != QProcess.NotRunning:
                process.terminate()
                if not process.waitForFinished(3000):
                    process.kill()
                    if not process.waitForFinished(2000):
                        raise RuntimeError("Worker did not exit after bounded cleanup")
        except Exception as exc:
            import logging
            logging.warning("Owned design worker cleanup failed for run_id=%s: %s", run_id, exc)
            abort_warnings.append(f"owned worker cleanup failed: {exc}")
            # A cleanup failure must not certify a successful Stop.
            return False

        if runtime_context is not None and run_id:
            history_db_path = getattr(runtime_context, "history_db_path", None)
            if history_db_path:
                try:
                    update_run_execution_status(
                        history_db_path,
                        run_id=run_id,
                        run_status="aborted",
                        notes_append="P0046b worker terminated by user via Stop Run/Stop Batch.",
                        finished_at=finished_at,
                    )
                except Exception as exc:
                    import logging
                    logging.warning("update_run_execution_status failed for run_id=%s: %s", run_id, exc)
                    abort_warnings.append(f"history DB update failed: {exc}")

        try:
            self._write_worker_status_payload(
                output_dir=output_dir,
                run_id=run_id,
                status="aborted",
                message="Design Run was terminated by user via Stop Run/Stop Batch.",
                updated_at_utc=finished_at,
            )
        except Exception as exc:
            import logging
            logging.warning("worker_status write failed for run_id=%s output_dir=%s: %s", run_id, output_dir, exc)
            abort_warnings.append(f"worker_status write failed: {exc}")

        self._last_design_run_id = run_id
        self._last_design_output_dir = output_dir
        if abort_warnings:
            self._set_summary_text(
                "Design Run stop requested with warnings: "
                f"{run_id or '<unknown>'} | output_dir={output_dir or '<unknown>'} | "
                + " ; ".join(abort_warnings)
            )
        else:
            self._set_summary_text(
                f"Design Run aborted: {run_id or '<unknown>'} | output_dir={output_dir or '<unknown>'}"
            )
        self.refresh_validation_summary()
        self._poll_run_status()
        self._update_stop_run_button_state()
        return True

        # [P0046] end

    def _write_worker_status_payload(
        self,
        *,
        output_dir: str | Path | None,
        run_id: str,
        status: str,
        message: str,
        updated_at_utc: str,
    ) -> None:
        if not output_dir:
            return
        status_path = Path(output_dir).expanduser().resolve() / "worker_status.json"
        status_path.write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": status,
                    "message": message,
                    "updated_at_utc": updated_at_utc,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    def _reconcile_stale_running_runs(self) -> None:
        runtime_context = self._runtime_context()
        if runtime_context is None or self.has_active_design_worker():
            return

        history_db_path = getattr(runtime_context, "history_db_path", None)
        if not history_db_path:
            return

        conn = sqlite3.connect(str(history_db_path))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT run_id, output_dir FROM run WHERE run_status = 'running' ORDER BY run_pk DESC"
            ).fetchall()
        finally:
            conn.close()

        now = datetime.now(timezone.utc).isoformat()
        for row in rows:
            run_id = str(row["run_id"] or "").strip()
            output_dir = str(row["output_dir"] or "").strip()
            status_path = Path(output_dir).expanduser().resolve() / "worker_status.json" if output_dir else None

            reconciled_status = "aborted"
            notes_append = (
                "P0046b stale running reconcile: no active worker was detected at startup."
            )
            finished_at = now
            message = "Design Run was reconciled as aborted because no active worker was detected at startup."

            if status_path is not None and status_path.exists():
                try:
                    payload = json.loads(status_path.read_text(encoding="utf-8"))
                except Exception:
                    payload = {}
                payload_status = str(payload.get("status", "") or "").strip().lower()
                payload_updated = str(payload.get("updated_at_utc", "") or "").strip()
                if payload_updated:
                    finished_at = payload_updated

                if payload_status in {"completed", "failed", "aborted"}:
                    reconciled_status = payload_status
                    notes_append = (
                        f"P0046b stale running reconcile from worker_status.json: {payload_status}."
                    )
                    message = str(
                        payload.get("message", f"Design Run was reconciled as {payload_status}.")
                        or f"Design Run was reconciled as {payload_status}."
                    )
                elif payload_status == "running":
                    reconciled_status = "aborted"
                    notes_append = (
                        "P0046b stale running reconcile: worker_status.json remained running but no active worker was detected at startup."
                    )
                    message = "Design Run was reconciled as aborted because worker_status.json remained running but no active worker was detected at startup."
                else:
                    reconciled_status = "aborted"
                    notes_append = (
                        "P0046b stale running reconcile: worker_status.json was unreadable or ambiguous."
                    )
                    message = "Design Run was reconciled as aborted because worker_status.json was unreadable or ambiguous."
            else:
                reconciled_status = "aborted"
                notes_append = (
                    "P0046b stale running reconcile: worker_status.json was missing and no active worker was detected at startup."
                )
                message = "Design Run was reconciled as aborted because worker_status.json was missing and no active worker was detected at startup."

            try:
                update_run_execution_status(
                    history_db_path,
                    run_id=run_id,
                    run_status=reconciled_status,
                    notes_append=notes_append,
                    finished_at=finished_at,
                )
            except Exception:
                continue

            try:
                self._write_worker_status_payload(
                    output_dir=output_dir,
                    run_id=run_id,
                    status=reconciled_status,
                    message=message,
                    updated_at_utc=finished_at,
                )
            except Exception:
                pass
    # [P0046b] end

    def on_runtime_context_ready(self) -> None:
        self.run_config_panel.refresh_from_asset_db()
        self._reload_adaptor_pair_selector()
        self._reconcile_stale_running_runs()
        self.refresh_validation_summary()
        self._poll_run_status()
        # [P0027c] end

    def refresh_validation_summary(self) -> None:
        self.validation_log.setPlainText("")
        self._validation_log_lines = []

        runtime_context = self._runtime_context()
        if runtime_context is not None:
            self._reload_adaptor_pair_selector()
        if runtime_context is None:
            self._add_validation_item("runtime_context is missing.", "error")
            self._set_summary_text(
                "Run setup cannot validate paths because runtime_context is not available."
            )
            self._last_blocking_errors = 1
            self._update_action_states()
            return

        asset_store_path = getattr(runtime_context, "asset_store_path", None)
        history_store_path = getattr(runtime_context, "history_store_path", None)
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        history_db_path = getattr(runtime_context, "history_db_path", None)

        asset_store_ok, asset_store_display = self._check_path_exists(asset_store_path)
        history_store_ok, history_store_display = self._check_path_exists(history_store_path)
        asset_db_ok, asset_db_display = self._check_path_exists(asset_db_path)
        history_db_ok, history_db_display = self._check_path_exists(history_db_path)

        self._add_validation_item(
            f"Asset store path: {asset_store_display}",
            "ok" if asset_store_ok else "error",
        )
        self._add_validation_item(
            f"Run history store path: {history_store_display}",
            "ok" if history_store_ok else "error",
        )
        self._add_validation_item(
            f"Asset DB path: {asset_db_display}",
            "ok" if asset_db_ok else "error",
        )
        self._add_validation_item(
            f"History DB path: {history_db_display}",
            "ok" if history_db_ok else "error",
        )

        env_status, env_message = self._read_environment_test_status()
        if env_status == "success":
            self._add_validation_item(
                f"External tools status: {env_status} ({env_message})",
                "ok",
            )
        elif env_status in {"warning", "unknown"}:
            self._add_validation_item(
                f"External tools status: {env_status} ({env_message})",
                "warning",
            )
        else:
            self._add_validation_item(
                f"External tools status: {env_status} ({env_message})",
                "error",
            )

        selector_state = self.run_config_panel.selector_requirement_state()

        if selector_state["has_required_genome"]:
            self._add_validation_item(
                f"Genome Resource OK: {selector_state['selected_genome_id']}",
                "ok",
            )
            self._add_validation_item(
                f"Resolved assets: bt2={selector_state.get('resolved_bowtie2_index_id', '') or '<missing>'}, "
                f"blast={selector_state.get('resolved_blast_db_id', '') or '<missing>'}",
                "info",
            )
        else:
            self._add_validation_item("A ready Genome Resource is required.", "error")

        adaptor_pair_id = self._selected_adaptor_pair_id()
        adaptor_pair = self._selected_adaptor_pair_details()
        if adaptor_pair_id and adaptor_pair:
            self._add_validation_item(
                f"Adaptor Pair OK: {adaptor_pair.get('pair_name', adaptor_pair_id)} "
                f"(5'={adaptor_pair.get('adaptor_5p_asset_id', '')}, 3'={adaptor_pair.get('adaptor_3p_asset_id', '')})",
                "ok",
            )
        else:
            self._add_validation_item("Adaptor Pair is required.", "error")

        selected_sequence_assets = list(self._selected_sequence_asset_records() or [])
        selected_asset_text = ", ".join(
            f"{row.get('asset_id', '')}[{row.get('asset_kind', '')}]"
            for row in selected_sequence_assets
        ) or "<none>"
        self._add_validation_item(
            f"Selected sequence assets: {selected_asset_text}",
            "info" if selected_sequence_assets else "warning",
        )

        self._add_validation_item(
            "Design parameters are managed in the Design Parameters dialog.",
            "info",
        )
        self._add_validation_item("Annotations are managed with the Annotation dialog.", "info")
        design_defaults_snapshot = self._design_run_defaults_snapshot()
        full_probe_qc_engine = str(design_defaults_snapshot.get("full_probe_qc_engine", "none") or "none").strip().lower()
        execution_depth = (
            "Primer3 only"
            if full_probe_qc_engine == "none"
            else f"Primer3 + {full_probe_qc_engine} single-structure QC"
        )
        self._add_validation_item(
            f"Full-probe QC engine: {full_probe_qc_engine}",
            "info",
        )
        self._add_validation_item(
            f"Execution depth: {execution_depth}",
            "info",
        )
        self._add_validation_item(
            f"Design parameters preset: {selector_state['selected_sweep_preset'] or 'design_parameters_dialog'}",
            "info",
        )

        counts = self._target_status_counts()
        target_count = counts["target_count"]
        loaded_targets = counts["loaded_targets"]
        ambiguous_targets = counts["ambiguous_targets"]
        invalid_targets = counts["invalid_targets"]
        ambiguous_only_targets = counts["ambiguous_only_targets"]
        empty_targets = counts["empty_targets"]

        if target_count == 0:
            self._add_validation_item("No targets loaded yet.", "warning")
        else:
            self._add_validation_item(f"Targets loaded: {target_count}", "ok")
            self._add_validation_item(
                f"Targets with status=loaded: {loaded_targets}",
                "ok" if loaded_targets else "warning",
            )
            if ambiguous_targets:
                self._add_validation_item(
                    f"Targets containing ambiguity codes: {ambiguous_targets}",
                    "warning",
                )
            if ambiguous_only_targets:
                self._add_validation_item(
                    f"Targets containing only ambiguity codes: {ambiguous_only_targets}",
                    "warning",
                )
            if invalid_targets:
                self._add_validation_item(
                    f"Targets containing invalid characters: {invalid_targets}",
                    "error",
                )
            if empty_targets:
                self._add_validation_item(
                    f"Empty targets: {empty_targets}",
                    "error",
                )

        if self._last_saved_run_id:
            self._add_validation_item(
                f"Last saved draft run snapshot: {self._last_saved_run_id}",
                "ok",
            )

        if self._last_reapplied_target_snapshot_run_id:
            self._add_validation_item(
                "ok",
            )

        if self._last_design_run_id:
            self._add_validation_item(
                f"Last Design Run skeleton: {self._last_design_run_id}",
                "ok",
            )
        if self._last_design_output_dir:
            self._add_validation_item(
                f"Last Design output dir: {self._last_design_output_dir}",
                "info",
            )
        if self._active_design_run_id:
            self._add_validation_item(
                f"Active Design Run worker: {self._active_design_run_id}",
                "info",
            )
        if self._design_run_launch_error_message:
            self._add_validation_item(
                f"Last QProcess error: {self._design_run_launch_error_message}",
                "error",
            )

        preflight_errors = self._collect_preflight_errors()
        if preflight_errors:
            self._add_validation_item(
                f"Design Run preflight: {len(preflight_errors)} blocking issue(s).",
                "error",
            )
            for item in preflight_errors[:5]:
                self._add_validation_item(item, "error")
            if len(preflight_errors) > 5:
                self._add_validation_item(
                    f"... and {len(preflight_errors) - 5} more preflight issue(s).",
                    "error",
                )
        else:
            self._add_validation_item("Design Run preflight OK.", "ok")

        blocking_errors = 0
        blocking_errors += 0 if asset_store_ok else 1
        blocking_errors += 0 if history_store_ok else 1
        blocking_errors += 0 if asset_db_ok else 1
        blocking_errors += 0 if history_db_ok else 1
        blocking_errors += 0 if env_status == "success" else 1

        blocking_errors += 0 if selector_state["has_required_genome"] else 1
        blocking_errors += 0 if self._selected_adaptor_pair_id() else 1

        blocking_errors += invalid_targets
        blocking_errors += empty_targets
        if target_count == 0:
            blocking_errors += 1

        self._last_blocking_errors = blocking_errors

        if blocking_errors == 0:
            preflight_errors = self._collect_preflight_errors()
            if preflight_errors:
                summary = (
                    "Base validation is passing, but Design Run preflight still has blocking issues. "
                    "Fix the remaining preflight items before execution."
                )
            else:
                summary = (
                    "Bootstrap, external-tools checks, target input, Genome Resource readiness, "
                    "selected Adaptor Pair, and Design Run preflight are currently passing."
                )
        else:
            summary = (
                f"Validation found {blocking_errors} blocking issue(s). "
                "Fix storage/bootstrap, external-tools configuration, Genome Resource readiness, "
                "Adaptor Pair selection, or target input before proceeding."
            )

        if self._last_saved_run_id:
            summary += f" Last saved draft snapshot: {self._last_saved_run_id}."
        if self._last_reapplied_target_snapshot_run_id:
            summary += f" Last saved reapplied target snapshot: {self._last_reapplied_target_snapshot_run_id}."
        if self._last_design_run_id:
            summary += f" Last Design Run skeleton: {self._last_design_run_id}."
        if self._last_design_output_dir:
            summary += f" Output dir: {self._last_design_output_dir}."
        if self._active_design_run_id:
            summary += f" Active Design Run worker: {self._active_design_run_id}."
        if self._design_run_launch_error_message:
            summary += f" Last QProcess error: {self._design_run_launch_error_message}."

        self._set_summary_text(self._build_validation_summary_text(summary, selector_state=selector_state))
        self._update_action_states()
# [P0012] end
