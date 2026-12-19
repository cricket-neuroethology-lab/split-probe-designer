from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QFontDatabase, QFontInfo
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.db.asset_db import (
    analyze_genome_fasta,
    delete_adaptor_pair,
    delete_sequence_asset,
    delete_genome_asset,
    finalize_blast_db_asset_build,
    finalize_bowtie2_index_asset_build,
    get_blast_db_asset_details,
    get_environment_config,
    get_external_tool_configs,
    get_genome_asset_details,
    get_selected_adaptor_ids,
    get_selected_adaptor_pair_id,
    get_sequence_asset_details,
    import_sequence_asset_fasta_records,
    list_adaptor_pairs,
    list_blast_db_assets,
    list_bowtie2_index_assets,
    list_genome_assets,
    list_sequence_asset_genome_audits,
    list_sequence_assets,
    mark_blast_db_asset_build_failed,
    mark_bowtie2_index_asset_build_failed,
    prepare_blast_db_asset_build,
    prepare_bowtie2_index_asset_build,
    record_sequence_asset_genome_audit,
    register_adaptor_pair,
    register_genome_asset,
    register_sequence_asset,
    resolve_external_tool_executable,
    set_app_setting,
    set_genome_asset_enabled,
    set_selected_adaptor_ids,
    set_selected_adaptor_pair_id,
    set_sequence_asset_enabled,
)
from split_probe_designer.ui.external_tools_widget import ExternalToolsWidget
from split_probe_designer.ui.tabs.audit_presentation import (
    hits_from_audit_row,
    normalize_hit_row,
    pair_summary_sides,
    sequence_asset_summary_rows,
)


# [P0008] begin
# [P0053e-2] begin
class AssetsTab(QWidget):
    """One-slate Assets / Settings page with internal sequence-asset workspace tabs."""

    _ASSET_KIND_ITEMS = [
        ("5' adaptor", "adaptor_5p"),
        ("3' adaptor", "adaptor_3p"),
        ("Initiator", "initiator"),
        ("Hairpin", "hairpin"),
        ("Other", "other"),
    ]
    _PAIR_REGISTRY_KEY = "adaptor_pair_registry_json"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._did_initial_sync = False
        self._sequence_assets: list[dict[str, object]] = []
        self._genome_assets: list[dict[str, object]] = []
        self._bowtie2_index_assets: list[dict[str, object]] = []
        self._blast_db_assets: list[dict[str, object]] = []
        self._audit_rows: list[dict[str, object]] = []
        self._sequence_audit_view_rows: list[dict[str, object]] = []
        self._pair_audit_view_rows: list[dict[str, object]] = []
        self._pair_rows: list[dict[str, object]] = []
        self._last_asset_fasta_path: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer_layout.addWidget(scroll, 1)

        content = QWidget(scroll)
        scroll.setWidget(content)

        root_layout = QVBoxLayout(content)
        root_layout.setContentsMargins(8, 8, 8, 8)

        root_layout.addWidget(self._build_storage_group())
        root_layout.addWidget(self._build_genome_group())
        root_layout.addWidget(self._build_sequence_workspace_group())
        root_layout.addWidget(self._build_external_tools_group())
        root_layout.addStretch(1)

    def _build_storage_group(self) -> QGroupBox:
        storage_group = QGroupBox("1. Storage")
        storage_layout = QVBoxLayout(storage_group)
        storage_layout.setContentsMargins(6, 6, 6, 6)
        storage_layout.setSpacing(10)

        form_layout = QFormLayout()
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form_layout.setHorizontalSpacing(12)
        form_layout.setVerticalSpacing(10)

        self.asset_store_edit = QLineEdit()
        self.asset_store_edit.setPlaceholderText("Asset Store Path")
        form_layout.addRow(
            "Asset Store Path",
            self._with_browse_row(self.asset_store_edit, self._browse_asset_store),
        )

        self.history_store_edit = QLineEdit()
        self.history_store_edit.setPlaceholderText("Run History Store Path")
        form_layout.addRow(
            "Run History Store Path",
            self._with_browse_row(self.history_store_edit, self._browse_history_store),
        )

        storage_layout.addLayout(form_layout)

        self.status_label = QLabel("Storage settings")
        self.status_label.setWordWrap(True)
        storage_layout.addWidget(self.status_label)

        button_row = QHBoxLayout()
        button_row.addStretch(1)

        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self._reload_from_runtime_context)
        button_row.addWidget(self.reload_button)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._save_storage_settings)
        button_row.addWidget(self.save_button)

        storage_layout.addLayout(button_row)
        return storage_group

    def _build_genome_group(self) -> QGroupBox:
        genome_group = QGroupBox("2. Genome Assets")
        genome_layout = QVBoxLayout(genome_group)
        genome_layout.setContentsMargins(6, 6, 6, 6)
        genome_layout.setSpacing(10)

        genome_form = QFormLayout()
        genome_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        genome_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        genome_form.setHorizontalSpacing(12)
        genome_form.setVerticalSpacing(10)

        self.genome_id_edit = QLineEdit()
        self.genome_id_edit.setPlaceholderText("e.g. hirudo_v1")
        genome_form.addRow("Genome ID", self.genome_id_edit)

        self.genome_display_name_edit = QLineEdit()
        self.genome_display_name_edit.setPlaceholderText("Display name shown in selectors")
        genome_form.addRow("Display Name", self.genome_display_name_edit)

        self.genome_fasta_path_edit = QLineEdit()
        self.genome_fasta_path_edit.setPlaceholderText("Genome FASTA path")
        genome_form.addRow(
            "Genome FASTA",
            self._with_browse_row(self.genome_fasta_path_edit, self._browse_genome_fasta),
        )

        genome_layout.addLayout(genome_form)

        self.genome_table = QTableWidget(self)
        self.genome_table.setColumnCount(7)
        self.genome_table.setHorizontalHeaderLabels(["", "Genome ID", "Enabled", "Validation", "Bowtie2", "BLAST", "Display Name"])
        self.genome_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.genome_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.genome_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.genome_table.verticalHeader().setVisible(False)
        self.genome_table.horizontalHeader().setStretchLastSection(True)
        self.genome_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.genome_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        self.genome_table.itemSelectionChanged.connect(lambda: self._on_genome_asset_selected(self.genome_table.currentRow()))
        self.genome_table.setMaximumHeight(220)
        genome_layout.addWidget(self.genome_table)

        self.genome_status_label = QLabel(
            "Register a genome FASTA into asset DB. Validation, SHA256, sequence count, and base count are stored."
        )
        self.genome_status_label.setWordWrap(True)
        genome_layout.addWidget(self.genome_status_label)

        self.genome_build_summary_label = QLabel("Build assets: Bowtie2 index / BLAST DB status will appear here.")
        self.genome_build_summary_label.setWordWrap(True)
        genome_layout.addWidget(self.genome_build_summary_label)

        button_row = QHBoxLayout()
        button_row.addStretch(1)

        self.refresh_genome_button = QPushButton("Refresh")
        self.refresh_genome_button.clicked.connect(self._reload_genome_asset_registry)
        button_row.addWidget(self.refresh_genome_button)

        self.register_genome_button = QPushButton("Register / Update Genome")
        self.register_genome_button.clicked.connect(self._register_genome_asset)
        button_row.addWidget(self.register_genome_button)

        self.build_bowtie2_button = QPushButton("Build Bowtie2 Index")
        self.build_bowtie2_button.clicked.connect(self._build_selected_genome_bowtie2_index)
        button_row.addWidget(self.build_bowtie2_button)

        self.build_blast_button = QPushButton("Build BLAST DB")
        self.build_blast_button.clicked.connect(self._build_selected_genome_blast_db)
        button_row.addWidget(self.build_blast_button)

        self.toggle_genome_button = QPushButton("Toggle Enable")
        self.toggle_genome_button.clicked.connect(self._toggle_selected_genome_asset)
        button_row.addWidget(self.toggle_genome_button)

        self.delete_genome_button = QPushButton("Delete Selected")
        self.delete_genome_button.clicked.connect(self._delete_selected_genome_asset)
        button_row.addWidget(self.delete_genome_button)

        genome_layout.addLayout(button_row)
        return genome_group

    def _build_sequence_workspace_group(self) -> QGroupBox:
        group = QGroupBox("3. Sequence Assets / Adaptor Pairs")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)

        self.sequence_workspace_tabs = QTabWidget(self)
        self.sequence_workspace_tabs.addTab(self._build_sequence_assets_tab(), "Sequence Assets")
        self.sequence_workspace_tabs.addTab(self._build_pair_audit_tab(), "Adaptor Pairs")
        layout.addWidget(self.sequence_workspace_tabs, 1)
        return group

    def _build_sequence_assets_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        import_grid = QGridLayout()
        import_grid.setHorizontalSpacing(12)
        import_grid.setVerticalSpacing(8)

        self.asset_fasta_path_edit = QLineEdit()
        self.asset_fasta_path_edit.setPlaceholderText("Sequence asset FASTA path")
        import_grid.addWidget(QLabel("Sequence FASTA"), 0, 0)
        import_grid.addWidget(self._with_browse_row(self.asset_fasta_path_edit, self._browse_asset_fasta), 0, 1)

        self.asset_import_notes_edit = QLineEdit()
        self.asset_import_notes_edit.setPlaceholderText("Notes applied to imported records")
        import_grid.addWidget(QLabel("Import Notes"), 0, 2)
        import_grid.addWidget(self.asset_import_notes_edit, 0, 3)
        layout.addLayout(import_grid)

        import_button_row = QHBoxLayout()
        import_button_row.addStretch(1)

        self.import_sequence_asset_button = QPushButton("Import FASTA")
        self.import_sequence_asset_button.clicked.connect(self._import_sequence_asset_fasta)
        import_button_row.addWidget(self.import_sequence_asset_button)

        self.refresh_sequence_asset_button = QPushButton("Refresh")
        self.refresh_sequence_asset_button.clicked.connect(self._reload_sequence_asset_registry)
        import_button_row.addWidget(self.refresh_sequence_asset_button)
        layout.addLayout(import_button_row)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(QLabel("Filter Kind/Role"))
        self.sequence_kind_filter_combo = QComboBox(self)
        self.sequence_kind_filter_combo.addItem("All", "")
        self.sequence_kind_filter_combo.addItem("5' adaptor", "adaptor_5p")
        self.sequence_kind_filter_combo.addItem("3' adaptor", "adaptor_3p")
        self.sequence_kind_filter_combo.addItem("Initiator", "initiator")
        self.sequence_kind_filter_combo.addItem("Other", "other")
        self.sequence_kind_filter_combo.addItem("Unknown", "unknown")
        self.sequence_kind_filter_combo.currentIndexChanged.connect(self._on_sequence_kind_filter_changed)
        filter_row.addWidget(self.sequence_kind_filter_combo)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)

        self.sequence_asset_table = QTableWidget(self)
        self.sequence_asset_table.setColumnCount(11)
        self.sequence_asset_table.setHorizontalHeaderLabels(["", "Asset ID", "Kind", "Length", "Spacer", "Auto Guess", "Enabled", "Validation", "Audit", "Hits", "Sequence Preview"])
        self.sequence_asset_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sequence_asset_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.sequence_asset_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sequence_asset_table.verticalHeader().setVisible(False)
        self.sequence_asset_table.horizontalHeader().setStretchLastSection(True)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.ResizeToContents)
        self.sequence_asset_table.horizontalHeader().setSectionResizeMode(10, QHeaderView.ResizeMode.Interactive)
        self.sequence_asset_table.itemSelectionChanged.connect(lambda: self._on_sequence_asset_selected(self.sequence_asset_table.currentRow()))
        self.sequence_asset_table.setMinimumHeight(260)
        layout.addWidget(self.sequence_asset_table, 2)

        batch_button_row = QHBoxLayout()
        batch_button_row.addStretch(1)

        self.asset_check_all_button = QPushButton("Check All")
        self.asset_check_all_button.clicked.connect(self._check_all_sequence_assets)
        batch_button_row.addWidget(self.asset_check_all_button)

        self.asset_uncheck_all_button = QPushButton("Clear Checked")
        self.asset_uncheck_all_button.clicked.connect(self._clear_checked_sequence_assets)
        batch_button_row.addWidget(self.asset_uncheck_all_button)

        self.asset_apply_kind_button = QPushButton("Apply Kind")
        self.asset_apply_kind_button.clicked.connect(self._apply_kind_to_selected_or_checked_sequence_assets)
        batch_button_row.addWidget(self.asset_apply_kind_button)

        self.asset_delete_checked_button = QPushButton("Delete Checked")
        self.asset_delete_checked_button.clicked.connect(self._delete_checked_sequence_assets)
        batch_button_row.addWidget(self.asset_delete_checked_button)
        layout.addLayout(batch_button_row)

        # [P0057h-r2] begin
        detail_row = QHBoxLayout()
        detail_row.setSpacing(20)

        left_column = QVBoxLayout()
        left_column.setSpacing(10)

        left_form = QFormLayout()
        left_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        left_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        left_form.setHorizontalSpacing(12)
        left_form.setVerticalSpacing(8)

        self.asset_id_value = QLabel("-")
        left_form.addRow("Asset ID", self.asset_id_value)

        self.asset_display_name_edit = QLineEdit()
        left_form.addRow("Display Name", self.asset_display_name_edit)

        self.asset_detail_kind_combo = QComboBox()
        for label, value in self._ASSET_KIND_ITEMS:
            self.asset_detail_kind_combo.addItem(label, value)
        left_form.addRow("Kind / Role", self.asset_detail_kind_combo)

        self.asset_role_guess_value = QLabel("-")
        left_form.addRow("Auto role guess", self.asset_role_guess_value)

        self.asset_detail_notes_edit = QLineEdit()
        left_form.addRow("Notes", self.asset_detail_notes_edit)

        self.asset_sequence_value = QLabel("-")
        self.asset_sequence_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.asset_sequence_value.setWordWrap(True)
        self.asset_sequence_value.setMaximumWidth(620)
        left_form.addRow("Raw Sequence", self.asset_sequence_value)

        self.asset_spacer_value = QLabel("-")
        left_form.addRow("Spacer", self.asset_spacer_value)

        self.asset_length_value = QLabel("-")
        left_form.addRow("Full Length", self.asset_length_value)

        self.asset_validation_value = QLabel("-")
        self.asset_validation_value.setWordWrap(True)
        self.asset_validation_value.setMaximumWidth(620)
        left_form.addRow("Validation", self.asset_validation_value)

        left_container = QWidget(self)
        left_container.setLayout(left_form)
        left_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        detail_row.addWidget(left_container, 7)

        right_form = QFormLayout()
        right_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        right_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        right_form.setHorizontalSpacing(12)
        right_form.setVerticalSpacing(8)

        self.asset_audit_genome_combo = QComboBox()
        self.asset_audit_genome_combo.currentIndexChanged.connect(self._on_asset_audit_genome_changed)
        right_form.addRow("Audit Genome", self.asset_audit_genome_combo)

        # [P0290] begin: structured Audit Results replaces raw summary label + hit list
        audit_results_group = QGroupBox("Audit Results")
        audit_results_layout = QVBoxLayout(audit_results_group)
        audit_results_layout.setContentsMargins(8, 8, 8, 8)
        audit_results_layout.setSpacing(6)

        self.asset_audit_summary_default_text = "Select an audit genome to view cached sequence-asset results."
        self.asset_audit_summary_caption = QLabel(self.asset_audit_summary_default_text, audit_results_group)
        self.asset_audit_summary_caption.setWordWrap(True)
        audit_results_layout.addWidget(self.asset_audit_summary_caption)

        summary_form = QFormLayout()
        summary_form.setContentsMargins(0, 0, 0, 0)
        summary_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        summary_form.setHorizontalSpacing(12)
        summary_form.setVerticalSpacing(4)
        self.asset_audit_genome_value = QLabel("-", audit_results_group)
        self.asset_audit_status_value = QLabel("-", audit_results_group)
        self.asset_audit_asset_value = QLabel("-", audit_results_group)
        self.asset_audit_role_value = QLabel("-", audit_results_group)
        self.asset_audit_hits_value = QLabel("-", audit_results_group)
        summary_form.addRow("Genome", self.asset_audit_genome_value)
        summary_form.addRow("Status", self.asset_audit_status_value)
        summary_form.addRow("Asset", self.asset_audit_asset_value)
        summary_form.addRow("Role", self.asset_audit_role_value)
        summary_form.addRow("Hits", self.asset_audit_hits_value)
        self.asset_audit_summary_widget = QWidget(audit_results_group)
        self.asset_audit_summary_widget.setLayout(summary_form)
        audit_results_layout.addWidget(self.asset_audit_summary_widget)

        self.asset_audit_hits_table = QTableWidget(audit_results_group)
        self.asset_audit_hits_table.setColumnCount(5)
        self.asset_audit_hits_table.setHorizontalHeaderLabels(
            ["Sequence / Contig", "Identity %", "Coverage %", "Position", "Mismatch"]
        )
        self.asset_audit_hits_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.asset_audit_hits_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.asset_audit_hits_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.asset_audit_hits_table.verticalHeader().setVisible(False)
        asset_hits_header = self.asset_audit_hits_table.horizontalHeader()
        asset_hits_header.setStretchLastSection(False)
        asset_hits_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        asset_hits_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        asset_hits_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        asset_hits_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        asset_hits_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.asset_audit_hits_table.setMinimumHeight(140)
        self.asset_audit_hits_table.itemDoubleClicked.connect(
            lambda item: self._show_alignment_dialog(item.data(Qt.ItemDataRole.UserRole) or {})
        )
        audit_results_layout.addWidget(self.asset_audit_hits_table, 1)

        asset_audit_raw_row = QHBoxLayout()
        asset_audit_raw_row.addStretch(1)
        self.asset_audit_raw_button = QPushButton("View Raw Audit...", audit_results_group)
        self.asset_audit_raw_button.clicked.connect(self._show_asset_audit_raw_dialog)
        asset_audit_raw_row.addWidget(self.asset_audit_raw_button)
        audit_results_layout.addLayout(asset_audit_raw_row)

        right_form.addRow(audit_results_group)
        # [P0290] end

        right_container = QWidget(self)
        right_container.setLayout(right_form)
        right_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        detail_row.addWidget(right_container, 13)
        layout.addLayout(detail_row)

        detail_button_row = QHBoxLayout()
        detail_button_row.addStretch(1)

        self.save_sequence_asset_button = QPushButton("Save Selected")
        self.save_sequence_asset_button.clicked.connect(self._save_selected_sequence_asset)
        detail_button_row.addWidget(self.save_sequence_asset_button)

        self.toggle_sequence_asset_button = QPushButton("Toggle Enable")
        self.toggle_sequence_asset_button.clicked.connect(self._toggle_selected_sequence_asset)
        detail_button_row.addWidget(self.toggle_sequence_asset_button)

        self.asset_run_audit_button = QPushButton("Run Audit for Selected / Checked")
        self.asset_run_audit_button.clicked.connect(self._run_sequence_asset_audit_from_asset_tab)
        detail_button_row.addWidget(self.asset_run_audit_button)
        layout.addLayout(detail_button_row)

        self.sequence_asset_status_label = QLabel(
            "Import FASTA, adjust kind if needed, then audit against a selected genome. Adaptor pairs reuse these per-sequence results."
        )
        self.sequence_asset_status_label.setWordWrap(True)
        layout.addWidget(self.sequence_asset_status_label)
        return tab


    def _build_pair_audit_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        pair_layout = QVBoxLayout()
        pair_layout.setContentsMargins(0, 0, 0, 0)
        pair_layout.setSpacing(8)

        # [P306] begin: table-first workflow, matching Sequence Assets ordering
        self.pair_list = QTableWidget(self)
        self.pair_list.setColumnCount(8)
        self.pair_list.setHorizontalHeaderLabels(["", "Pair ID", "Pair Name", "5' Asset", "3' Asset", "Notes", "Audit", "Enabled"])
        self.pair_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pair_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.pair_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pair_list.verticalHeader().setVisible(False)
        self.pair_list.horizontalHeader().setStretchLastSection(True)
        self.pair_list.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        self.pair_list.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_list.itemSelectionChanged.connect(lambda: self._on_adaptor_pair_selected(self.pair_list.currentRow()))
        self.pair_list.setMinimumHeight(260)
        pair_layout.addWidget(self.pair_list, 1)

        table_button_row = QHBoxLayout()
        table_button_row.addStretch(1)

        self.pair_check_all_button = QPushButton("Check All")
        self.pair_check_all_button.clicked.connect(self._check_all_adaptor_pairs)
        table_button_row.addWidget(self.pair_check_all_button)

        self.pair_uncheck_all_button = QPushButton("Clear Checked")
        self.pair_uncheck_all_button.clicked.connect(self._clear_checked_adaptor_pairs)
        table_button_row.addWidget(self.pair_uncheck_all_button)

        self.delete_pair_button = QPushButton("Delete Checked Pairs")
        self.delete_pair_button.clicked.connect(self._delete_checked_adaptor_pairs)
        table_button_row.addWidget(self.delete_pair_button)

        self.pair_run_audit_button = QPushButton("Run Audit for Checked Pairs")
        self.pair_run_audit_button.clicked.connect(self._run_sequence_asset_audit_from_pair_tab)
        table_button_row.addWidget(self.pair_run_audit_button)
        pair_layout.addLayout(table_button_row)
        # [P306] end

        compact_row = QHBoxLayout()
        compact_row.setSpacing(20)

        left_form = QFormLayout()
        left_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        left_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        left_form.setHorizontalSpacing(12)
        left_form.setVerticalSpacing(8)

        self.pair_id_value = QLabel("(new)")
        left_form.addRow("Pair ID", self.pair_id_value)

        self.pair_name_edit = QLineEdit()
        self.pair_name_edit.setPlaceholderText("Required pair name")
        left_form.addRow("Pair Name", self.pair_name_edit)

        self.pair_5p_combo = QComboBox()
        left_form.addRow("5' adaptor", self.pair_5p_combo)

        self.pair_3p_combo = QComboBox()
        left_form.addRow("3' adaptor", self.pair_3p_combo)

        self.pair_notes_edit = QLineEdit()
        self.pair_notes_edit.setPlaceholderText("Optional notes")
        left_form.addRow("Notes", self.pair_notes_edit)

        left_container = QWidget(self)
        left_container.setLayout(left_form)
        left_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        compact_row.addWidget(left_container, 7)

        right_form = QFormLayout()
        right_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        right_form.setHorizontalSpacing(12)
        right_form.setVerticalSpacing(8)

        self.pair_audit_genome_combo = QComboBox()
        self.pair_audit_genome_combo.currentIndexChanged.connect(self._on_pair_audit_genome_changed)
        right_form.addRow("Audit Genome", self.pair_audit_genome_combo)

        self.pair_audit_summary_default_text = "Select an audit genome to view cached pair summaries."

        # [P307] begin: static pass/fail rule now lives as a tooltip, not a form row,
        # so it no longer competes with the "Audit Results" heading for vertical space.
        _pair_status_rule_text = (
            "Pair status is computed live from the two member sequence-asset audits for the selected genome."
        )

        # [P0290] begin: structured Audit Results replaces raw summary label + hit list
        audit_results_group = QGroupBox("Audit Results")
        audit_results_layout = QVBoxLayout(audit_results_group)
        audit_results_layout.setContentsMargins(8, 8, 8, 8)
        audit_results_layout.setSpacing(6)

        self.pair_audit_summary_caption = QLabel(self.pair_audit_summary_default_text, audit_results_group)
        self.pair_audit_summary_caption.setWordWrap(True)
        audit_results_layout.addWidget(self.pair_audit_summary_caption)

        top_form = QFormLayout()
        top_form.setContentsMargins(0, 0, 0, 0)
        top_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        top_form.setHorizontalSpacing(12)
        top_form.setVerticalSpacing(4)
        self.pair_audit_genome_value = QLabel("-", audit_results_group)
        self.pair_audit_status_value = QLabel("-", audit_results_group)
        self.pair_audit_status_value.setToolTip(_pair_status_rule_text)
        pair_status_row_label = QLabel("Pair Status", audit_results_group)
        pair_status_row_label.setToolTip(_pair_status_rule_text)
        top_form.addRow("Genome", self.pair_audit_genome_value)
        top_form.addRow(pair_status_row_label, self.pair_audit_status_value)
        self.pair_audit_top_widget = QWidget(audit_results_group)
        self.pair_audit_top_widget.setLayout(top_form)
        audit_results_layout.addWidget(self.pair_audit_top_widget)
        # [P307] end

        sides_grid = QGridLayout()
        sides_grid.setContentsMargins(0, 0, 0, 0)
        sides_grid.setHorizontalSpacing(16)
        sides_grid.setVerticalSpacing(4)
        side_5p_header = QLabel("5'", audit_results_group)
        side_3p_header = QLabel("3'", audit_results_group)
        side_header_font = side_5p_header.font()
        side_header_font.setBold(True)
        side_5p_header.setFont(side_header_font)
        side_3p_header.setFont(side_header_font)
        sides_grid.addWidget(side_5p_header, 0, 1)
        sides_grid.addWidget(side_3p_header, 0, 2)
        sides_grid.addWidget(QLabel("Asset", audit_results_group), 1, 0)
        sides_grid.addWidget(QLabel("Status", audit_results_group), 2, 0)
        sides_grid.addWidget(QLabel("Hits", audit_results_group), 3, 0)
        self.pair_audit_left_asset_value = QLabel("-", audit_results_group)
        self.pair_audit_right_asset_value = QLabel("-", audit_results_group)
        self.pair_audit_left_status_value = QLabel("-", audit_results_group)
        self.pair_audit_right_status_value = QLabel("-", audit_results_group)
        self.pair_audit_left_hits_value = QLabel("-", audit_results_group)
        self.pair_audit_right_hits_value = QLabel("-", audit_results_group)
        sides_grid.addWidget(self.pair_audit_left_asset_value, 1, 1)
        sides_grid.addWidget(self.pair_audit_right_asset_value, 1, 2)
        sides_grid.addWidget(self.pair_audit_left_status_value, 2, 1)
        sides_grid.addWidget(self.pair_audit_right_status_value, 2, 2)
        sides_grid.addWidget(self.pair_audit_left_hits_value, 3, 1)
        sides_grid.addWidget(self.pair_audit_right_hits_value, 3, 2)
        self.pair_audit_sides_widget = QWidget(audit_results_group)
        self.pair_audit_sides_widget.setLayout(sides_grid)
        audit_results_layout.addWidget(self.pair_audit_sides_widget)

        self.pair_audit_hits_table = QTableWidget(audit_results_group)
        self.pair_audit_hits_table.setColumnCount(6)
        self.pair_audit_hits_table.setHorizontalHeaderLabels(
            ["Side", "Sequence / Contig", "Identity %", "Coverage %", "Position", "Mismatch"]
        )
        self.pair_audit_hits_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pair_audit_hits_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.pair_audit_hits_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pair_audit_hits_table.verticalHeader().setVisible(False)
        pair_hits_header = self.pair_audit_hits_table.horizontalHeader()
        pair_hits_header.setStretchLastSection(False)
        pair_hits_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        pair_hits_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        pair_hits_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        pair_hits_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        pair_hits_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        pair_hits_header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.pair_audit_hits_table.setMinimumHeight(140)
        self.pair_audit_hits_table.itemDoubleClicked.connect(
            lambda item: self._show_alignment_dialog(item.data(Qt.ItemDataRole.UserRole) or {})
        )
        audit_results_layout.addWidget(self.pair_audit_hits_table, 1)

        pair_audit_raw_row = QHBoxLayout()
        pair_audit_raw_row.addStretch(1)
        self.pair_audit_raw_button = QPushButton("View Raw Audit...", audit_results_group)
        self.pair_audit_raw_button.clicked.connect(self._show_pair_audit_raw_dialog)
        pair_audit_raw_row.addWidget(self.pair_audit_raw_button)
        audit_results_layout.addLayout(pair_audit_raw_row)

        right_form.addRow(audit_results_group)
        # [P0290] end

        right_container = QWidget(self)
        right_container.setLayout(right_form)
        right_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        compact_row.addWidget(right_container, 13)

        pair_layout.addLayout(compact_row)

        # [P306] begin: detail-level buttons, separate from table-level buttons above
        detail_button_row = QHBoxLayout()
        detail_button_row.addStretch(1)

        self.new_pair_button = QPushButton("New Pair")
        self.new_pair_button.clicked.connect(self._start_new_pair)
        detail_button_row.addWidget(self.new_pair_button)

        self.create_pair_button = QPushButton("Save / Update Pair")
        self.create_pair_button.clicked.connect(self._create_or_update_adaptor_pair)
        detail_button_row.addWidget(self.create_pair_button)
        pair_layout.addLayout(detail_button_row)
        # [P306] end

        # [P307] begin: pair_status_label is dynamic Save/Delete/Audit feedback only,
        # positioned full-width at tab root, mirroring sequence_asset_status_label.
        self.pair_status_label = QLabel(
            "Select or create an adaptor pair, then Save/Update, Delete, or run an audit to see status here."
        )
        self.pair_status_label.setWordWrap(True)
        pair_layout.addWidget(self.pair_status_label)
        # [P307] end

        layout.addLayout(pair_layout, 1)
        return tab


    def _build_external_tools_group(self) -> QGroupBox:
        group = QGroupBox("4. External Tools / Environment + Tool Paths / Status")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        self.external_tools_widget = ExternalToolsWidget(self)
        layout.addWidget(self.external_tools_widget)
        return group

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._did_initial_sync:
            self._reload_from_runtime_context()
            self._did_initial_sync = True

    def on_runtime_context_ready(self) -> None:
        self._reload_from_runtime_context()
        callback = getattr(self.external_tools_widget, "reload_from_db", None)
        if callable(callback):
            callback()

    def _with_browse_row(self, line_edit: QLineEdit, callback) -> QWidget:
        container = QWidget(self)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(line_edit, 1)
        button = QPushButton("Browse...")
        button.clicked.connect(callback)
        layout.addWidget(button)
        return container

    def _set_readonly_table_item(self, item, user_data: str = ""):
        item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        if user_data:
            item.setData(Qt.ItemDataRole.UserRole, user_data)
        return item

    def _make_checked_table_item(self, user_data: str = ""):
        item = QTableWidgetItem("")
        item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Unchecked)
        if user_data:
            item.setData(Qt.ItemDataRole.UserRole, user_data)
        return item

    def _get_runtime_context(self):
        return getattr(self.window(), "runtime_context", None)

    def _reload_from_runtime_context(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            self.status_label.setText("Runtime context is not available yet.")
            return

        self.asset_store_edit.setText(str(context.asset_store_path))
        self.history_store_edit.setText(str(context.history_store_path))
        if self._last_asset_fasta_path:
            self.asset_fasta_path_edit.setText(self._last_asset_fasta_path)
        self.status_label.setText(
            "Loaded active startup paths from runtime context. External tools state was also reloaded from the active asset DB."
        )
        self._reload_genome_asset_registry()
        self._reload_sequence_asset_registry()
        self._reload_genome_selector_for_audit()
        self._reload_sequence_asset_audits()

    def _browse_asset_store(self) -> None:
        self._browse_directory_into(self.asset_store_edit, "Select Asset Store Directory")

    def _browse_history_store(self) -> None:
        self._browse_directory_into(self.history_store_edit, "Select Run History Store Directory")

    def _browse_directory_into(self, target_edit: QLineEdit, title: str) -> None:
        current_text = target_edit.text().strip()
        start_dir = current_text if current_text else str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, title, start_dir)
        if selected:
            target_edit.setText(selected)

    def _browse_genome_fasta(self) -> None:
        current_text = self.genome_fasta_path_edit.text().strip()
        current_path = Path(current_text).expanduser() if current_text else Path.home()
        start_dir = str(current_path.parent if current_path.exists() else Path.home())
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Genome FASTA",
            start_dir,
            "FASTA Files (*.fa *.fasta *.fna *.fas *.txt);;All Files (*)",
        )
        if selected:
            self.genome_fasta_path_edit.setText(selected)

    def _browse_asset_fasta(self) -> None:
        current_text = self.asset_fasta_path_edit.text().strip()
        current_path = Path(current_text).expanduser() if current_text else Path.home()
        start_dir = str(current_path.parent if current_path.exists() else Path.home())
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Sequence Asset FASTA",
            start_dir,
            "FASTA Files (*.fa *.fasta *.fna *.fas *.txt);;All Files (*)",
        )
        if selected:
            self.asset_fasta_path_edit.setText(selected)
            self._last_asset_fasta_path = selected

    def _save_storage_settings(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Save Error", "Runtime context is not available.")
            return

        asset_store_path = self.asset_store_edit.text().strip()
        history_store_path = self.history_store_edit.text().strip()
        if not asset_store_path or not history_store_path:
            QMessageBox.warning(self, "Invalid Input", "Both Asset Store Path and Run History Store Path must be set.")
            return

        try:
            set_app_setting(context.asset_db_path, "asset_store_path", asset_store_path)
            set_app_setting(context.asset_db_path, "run_history_store_path", history_store_path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Save Error", f"Failed to save storage settings.\n\n{type(exc).__name__}: {exc}")
            self.status_label.setText("Failed to save storage settings.")
            return

        self.status_label.setText(
            "Storage settings saved to app_setting. Restart or later startup hydration will use these persisted paths."
        )

    def _register_genome_asset(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Registration Error", "Runtime context is not available.")
            return

        genome_id = self.genome_id_edit.text().strip()
        display_name = self.genome_display_name_edit.text().strip()
        fasta_path = self.genome_fasta_path_edit.text().strip()
        if not genome_id or not display_name or not fasta_path:
            QMessageBox.warning(self, "Invalid Input", "Genome ID, Display Name, and Genome FASTA must all be provided.")
            return

        try:
            preview = analyze_genome_fasta(fasta_path)
            register_genome_asset(
                context.asset_db_path,
                genome_id=genome_id,
                display_name=display_name,
                fasta_path=fasta_path,
            )
            details = get_genome_asset_details(context.asset_db_path, genome_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Genome Registration Failed", f"Could not register genome asset.\n\n{type(exc).__name__}: {exc}")
            self.genome_status_label.setText("Genome registration failed.")
            return

        sha_short = f"{details['genome_fasta_sha256'][:16]}..." if details["genome_fasta_sha256"] else ""
        self.genome_status_label.setText(
            "Registered genome asset: "
            f"{details['genome_id']} | {details['display_name']} | "
            f"seqs={details['sequence_count']} | bases={details['total_bases']} | "
            f"sha256={sha_short} | status={details['validation_status']}"
        )
        self._reload_genome_asset_registry(selected_genome_id=genome_id)
        self._refresh_run_setup_selector_panel()
        self._reload_genome_selector_for_audit()
        QMessageBox.information(
            self,
            "Genome Registered",
            "Genome asset was validated and registered into the active asset DB.\n\n"
            f"sequences={preview['sequence_count']}\n"
            f"total_bases={preview['total_bases']}\n"
            f"sha256={str(preview['genome_fasta_sha256'])[:16]}...\n\n"
            "Run Setup selectors were refreshed.",
        )

    def _refresh_run_setup_selector_panel(self) -> None:
        main_window = self.window()
        run_setup_tab = getattr(main_window, "_run_setup_tab", None)
        if run_setup_tab is None:
            return
        panel = getattr(run_setup_tab, "run_config_panel", None)
        if panel is not None:
            callback = getattr(panel, "refresh_from_asset_db", None)
            if callable(callback):
                callback()
        refresh_validation = getattr(run_setup_tab, "refresh_validation_summary", None)
        if callable(refresh_validation):
            refresh_validation()

    # [P0055a] begin
    def _reload_genome_asset_registry(self, *, selected_genome_id: str = "") -> None:
        context = self._get_runtime_context()
        self.genome_table.setRowCount(0)
        self._genome_assets = []
        self._bowtie2_index_assets = []
        self._blast_db_assets = []
        if context is None:
            return

        self._genome_assets = list_genome_assets(context.asset_db_path, include_disabled=True)
        self._bowtie2_index_assets = list_bowtie2_index_assets(context.asset_db_path, include_disabled=True)
        self._blast_db_assets = list_blast_db_assets(context.asset_db_path, include_disabled=True)

        selected_row = -1
        for row in self._genome_assets:
            genome_id = str(row.get("asset_id") or "")
            try:
                details = get_genome_asset_details(context.asset_db_path, genome_id)
            except Exception:
                continue
            bt2_summary = self._latest_build_summary_for_genome(self._bowtie2_index_assets, genome_id, "bowtie2_index_id")
            blast_summary = self._latest_build_summary_for_genome(self._blast_db_assets, genome_id, "blast_db_id")
            table_row = self.genome_table.rowCount()
            self.genome_table.insertRow(table_row)
            self.genome_table.setItem(table_row, 0, self._make_checked_table_item(genome_id))
            self.genome_table.setItem(table_row, 1, self._set_readonly_table_item(QTableWidgetItem(genome_id), genome_id))
            self.genome_table.setItem(table_row, 2, self._set_readonly_table_item(QTableWidgetItem("yes" if int(details.get("is_enabled", 0) or 0) else "no")))
            self.genome_table.setItem(table_row, 3, self._set_readonly_table_item(QTableWidgetItem(str(details.get("validation_status", "")))))
            self.genome_table.setItem(table_row, 4, self._set_readonly_table_item(QTableWidgetItem(bt2_summary)))
            self.genome_table.setItem(table_row, 5, self._set_readonly_table_item(QTableWidgetItem(blast_summary)))
            self.genome_table.setItem(table_row, 6, self._set_readonly_table_item(QTableWidgetItem(str(details.get("display_name", genome_id)))))
            if genome_id == selected_genome_id:
                selected_row = table_row

        if self.genome_table.rowCount() == 0:
            self._clear_selected_genome_asset_detail()
            self.genome_build_summary_label.setText("Build assets: no registered genome assets.")
            return

        if selected_row >= 0:
            self.genome_table.selectRow(selected_row)
        elif self.genome_table.currentRow() < 0:
            self.genome_table.selectRow(0)

    def _selected_genome_asset_id(self) -> str:
        row_index = self.genome_table.currentRow()
        if row_index < 0:
            return ""
        item = self.genome_table.item(row_index, 1)
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()

    def _checked_genome_asset_ids(self) -> list[str]:
        ids: list[str] = []
        for row_index in range(self.genome_table.rowCount()):
            item = self.genome_table.item(row_index, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(str(item.data(Qt.ItemDataRole.UserRole) or "").strip())
        return ids

    def _selected_sequence_kind_filter(self) -> str:
        combo = getattr(self, "sequence_kind_filter_combo", None)
        if combo is None:
            return ""
        return str(combo.currentData() or "").strip()

    def _on_sequence_kind_filter_changed(self) -> None:
        self._populate_sequence_asset_controls()

    def _sequence_preview_text(self, seq: str, length_nt: int) -> str:
        if not seq:
            return "-"
        if len(seq) <= 24:
            return f"{seq} ({length_nt} nt)"
        return f"{seq[:12]}...{seq[-12:]} ({length_nt} nt)"

    def _genome_asset_store_path(self) -> str:
        current = self.asset_store_edit.text().strip()
        if current:
            return current
        context = self._get_runtime_context()
        asset_db_path = getattr(context, "asset_db_path", "") if context is not None else ""
        if asset_db_path:
            return str(Path(asset_db_path).expanduser().resolve().parent)
        raise ValueError("Asset Store Path could not be resolved.")

    def _latest_build_summary_for_genome(self, rows: list[dict[str, object]], genome_id: str, id_key: str) -> str:
        matches = [row for row in rows if str(row.get("genome_id") or "") == genome_id]
        if not matches:
            return "none"
        latest = matches[-1]
        return f"{str(latest.get(id_key) or '')}:{str(latest.get('build_status') or '')}"

    def _render_selected_genome_build_summary(self, genome_id: str) -> None:
        if not genome_id:
            self.genome_build_summary_label.setText("Build assets: no genome selected.")
            return
        bt2_rows = [row for row in self._bowtie2_index_assets if str(row.get("genome_id") or "") == genome_id]
        blast_rows = [row for row in self._blast_db_assets if str(row.get("genome_id") or "") == genome_id]
        bt2_text = ", ".join(
            f"{row.get('bowtie2_index_id', '')}:{row.get('build_status', '')}" for row in bt2_rows[-3:]
        ) or "none"
        blast_text = ", ".join(
            f"{row.get('blast_db_id', '')}:{row.get('build_status', '')}" for row in blast_rows[-3:]
        ) or "none"
        self.genome_build_summary_label.setText(
            f"Genome build assets for {genome_id} | Bowtie2={bt2_text} | BLAST={blast_text}"
        )

    # [P0056b] begin
    def _resolve_external_tool_path_for_build(self, tool_name: str) -> str:
        context = self._get_runtime_context()
        if context is None:
            raise RuntimeError("Runtime context is not available.")
        return resolve_external_tool_executable(context.asset_db_path, tool_name)
    # [P0056b] end

    def _run_subprocess_checked(self, command: list[str]) -> tuple[int, str]:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        combined_output = "\n".join(
            part for part in (completed.stdout.strip(), completed.stderr.strip()) if part
        ).strip()
        return completed.returncode, combined_output

    def _build_selected_genome_bowtie2_index(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Bowtie2 Index Error", "Runtime context is not available.")
            return
        genome_id = self._selected_genome_asset_id()
        if not genome_id:
            QMessageBox.warning(self, "Bowtie2 Index Error", "Select a genome asset first.")
            return
        try:
            executable = self._resolve_external_tool_path_for_build("bowtie2-build")
            build_plan = prepare_bowtie2_index_asset_build(
                context.asset_db_path,
                asset_store_path=self._genome_asset_store_path(),
                genome_id=genome_id,
                bowtie2_index_id=f"{genome_id}_bt2",
                display_name=f"{genome_id} Bowtie2",
                bowtie2_build_executable=executable,
            )
            rc, combined = self._run_subprocess_checked([build_plan["executable"], build_plan["fasta_path"], build_plan["index_prefix"]])
            if rc != 0:
                raise RuntimeError(f"bowtie2-build failed rc={rc}. {combined[:500]}")
            finalize_bowtie2_index_asset_build(
                context.asset_db_path,
                bowtie2_index_id=build_plan["bowtie2_index_id"],
                display_name=build_plan["display_name"],
                genome_id=build_plan["genome_id"],
                genome_fasta_sha256_snapshot=build_plan["genome_fasta_sha256_snapshot"],
                index_dir=build_plan["index_dir"],
                index_prefix=build_plan["index_prefix"],
            )
        except Exception as exc:  # noqa: BLE001
            try:
                if "build_plan" in locals():
                    mark_bowtie2_index_asset_build_failed(
                        context.asset_db_path,
                        bowtie2_index_id=build_plan["bowtie2_index_id"],
                        display_name=build_plan["display_name"],
                        genome_id=build_plan["genome_id"],
                        genome_fasta_sha256_snapshot=build_plan["genome_fasta_sha256_snapshot"],
                        index_dir=build_plan["index_dir"],
                        index_prefix=build_plan["index_prefix"],
                        build_message=f"{type(exc).__name__}: {exc}",
                    )
            except Exception:
                pass
            self._reload_genome_asset_registry(selected_genome_id=genome_id)
            QMessageBox.critical(self, "Bowtie2 Index Error", f"Could not build Bowtie2 index.\n\n{type(exc).__name__}: {exc}")
            self.genome_status_label.setText("Bowtie2 index build failed.")
            return

        self._reload_genome_asset_registry(selected_genome_id=genome_id)
        self.genome_status_label.setText(f"Built Bowtie2 index for genome asset: {genome_id}")

    def _build_selected_genome_blast_db(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "BLAST DB Error", "Runtime context is not available.")
            return
        genome_id = self._selected_genome_asset_id()
        if not genome_id:
            QMessageBox.warning(self, "BLAST DB Error", "Select a genome asset first.")
            return
        try:
            executable = self._resolve_external_tool_path_for_build("makeblastdb")
            build_plan = prepare_blast_db_asset_build(
                context.asset_db_path,
                asset_store_path=self._genome_asset_store_path(),
                genome_id=genome_id,
                blast_db_id=f"{genome_id}_blast",
                display_name=f"{genome_id} BLAST",
                dbtype="nucl",
                makeblastdb_executable=executable,
            )
            rc, combined = self._run_subprocess_checked([
                build_plan["executable"],
                "-in",
                build_plan["fasta_path"],
                "-dbtype",
                build_plan["dbtype"],
                "-out",
                build_plan["db_prefix"],
                "-parse_seqids",
            ])
            if rc != 0:
                raise RuntimeError(f"makeblastdb failed rc={rc}. {combined[:500]}")
            finalize_blast_db_asset_build(
                context.asset_db_path,
                blast_db_id=build_plan["blast_db_id"],
                display_name=build_plan["display_name"],
                genome_id=build_plan["genome_id"],
                genome_fasta_sha256_snapshot=build_plan["genome_fasta_sha256_snapshot"],
                db_dir=build_plan["db_dir"],
                db_prefix=build_plan["db_prefix"],
                dbtype=build_plan["dbtype"],
            )
        except Exception as exc:  # noqa: BLE001
            try:
                if "build_plan" in locals():
                    mark_blast_db_asset_build_failed(
                        context.asset_db_path,
                        blast_db_id=build_plan["blast_db_id"],
                        display_name=build_plan["display_name"],
                        genome_id=build_plan["genome_id"],
                        genome_fasta_sha256_snapshot=build_plan["genome_fasta_sha256_snapshot"],
                        db_dir=build_plan["db_dir"],
                        db_prefix=build_plan["db_prefix"],
                        dbtype=build_plan["dbtype"],
                        build_message=f"{type(exc).__name__}: {exc}",
                    )
            except Exception:
                pass
            self._reload_genome_asset_registry(selected_genome_id=genome_id)
            QMessageBox.critical(self, "BLAST DB Error", f"Could not build BLAST DB.\n\n{type(exc).__name__}: {exc}")
            self.genome_status_label.setText("BLAST DB build failed.")
            return

        self._reload_genome_asset_registry(selected_genome_id=genome_id)
        self.genome_status_label.setText(f"Built BLAST DB for genome asset: {genome_id}")

    def _on_genome_asset_selected(self, row_index: int) -> None:
        if row_index < 0:
            self._clear_selected_genome_asset_detail()
            return
        genome_id = self._selected_genome_asset_id()
        context = self._get_runtime_context()
        if context is None or not genome_id:
            self._clear_selected_genome_asset_detail()
            return
        try:
            details = get_genome_asset_details(context.asset_db_path, genome_id)
        except Exception:
            self._clear_selected_genome_asset_detail()
            return
        self.genome_id_edit.setText(str(details.get("genome_id") or ""))
        self.genome_display_name_edit.setText(str(details.get("display_name") or ""))
        self.genome_fasta_path_edit.setText(str(details.get("genome_fasta_path") or ""))
        self.genome_status_label.setText(
            f"Selected genome: {details.get('genome_id', '')} | enabled={details.get('is_enabled', '0')} | "
            f"status={details.get('validation_status', '')} | seqs={details.get('sequence_count', '0')} | "
            f"bases={details.get('total_bases', '0')}"
        )
        self._render_selected_genome_build_summary(genome_id)

    def _clear_selected_genome_asset_detail(self) -> None:
        self.genome_id_edit.clear()
        self.genome_display_name_edit.clear()
        self.genome_fasta_path_edit.clear()
        self.genome_build_summary_label.setText("Build assets: no genome selected.")

    def _toggle_selected_genome_asset(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Genome Toggle Error", "Runtime context is not available.")
            return
        genome_id = self._selected_genome_asset_id()
        if not genome_id:
            QMessageBox.warning(self, "Genome Toggle Error", "Select a genome asset first.")
            return
        details = get_genome_asset_details(context.asset_db_path, genome_id)
        new_enabled = not bool(int(details.get("is_enabled", 1)))
        try:
            set_genome_asset_enabled(context.asset_db_path, genome_id, new_enabled)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Genome Toggle Error", f"Failed to toggle genome asset.\n\n{type(exc).__name__}: {exc}")
            return
        self._reload_genome_asset_registry(selected_genome_id=genome_id)
        self._reload_genome_selector_for_audit()
        self._refresh_run_setup_selector_panel()
        self.genome_status_label.setText(f"{'Enabled' if new_enabled else 'Disabled'} genome asset: {genome_id}")

    def _delete_selected_genome_asset(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Genome Delete Error", "Runtime context is not available.")
            return
        genome_id = self._selected_genome_asset_id()
        if not genome_id:
            QMessageBox.warning(self, "Genome Delete Error", "Select a genome asset first.")
            return

        related_bt2 = [row for row in self._bowtie2_index_assets if str(row.get('genome_id') or '') == genome_id]
        related_blast = [row for row in self._blast_db_assets if str(row.get('genome_id') or '') == genome_id]
        if related_bt2 or related_blast:
            QMessageBox.warning(
                self,
                "Genome Delete Error",
                "Delete linked Bowtie2 / BLAST assets first.\n\n"
                f"bowtie2={len(related_bt2)}\nblast={len(related_blast)}",
            )
            return

        confirm = QMessageBox.question(self, "Delete Genome Asset", f"Delete genome asset '{genome_id}'?")
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            delete_genome_asset(context.asset_db_path, genome_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Genome Delete Error", f"Failed to delete genome asset.\n\n{type(exc).__name__}: {exc}")
            return

        self._reload_genome_asset_registry()
        self._reload_genome_selector_for_audit()
        self._refresh_run_setup_selector_panel()
        self.genome_status_label.setText(f"Deleted genome asset: {genome_id}")
    # [P0055a] end

    def _reload_sequence_asset_registry(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            self._sequence_assets = []
            self._populate_sequence_asset_controls()
            return
        self._sequence_assets = list_sequence_assets(context.asset_db_path, is_enabled=None)
        self._populate_sequence_asset_controls()
        self._reload_adaptor_pair_registry()
        self._reload_sequence_asset_audits()

    def _populate_sequence_asset_controls(self) -> None:
        current_asset_id = self._selected_sequence_asset_id()
        self.sequence_asset_table.setRowCount(0)
        self.pair_5p_combo.clear()
        self.pair_3p_combo.clear()

        if not self._sequence_assets:
            self._clear_selected_sequence_asset_detail()
            return

        selected_genome_id = self._selected_asset_audit_genome_id()
        audit_by_key = self._sequence_asset_audit_map()
        selected_row = -1
        active_filter = self._selected_sequence_kind_filter()

        for row in self._sequence_assets:
            asset_id = str(row.get("asset_id") or "")
            display_name = str(row.get("display_name") or asset_id)
            asset_kind = str(row.get("asset_kind") or "")
            validation = str(row.get("validation_status") or "")
            enabled = int(row.get("is_enabled") or 0)
            normalized_sequence = str(row.get("normalized_sequence") or "")
            length_nt = len(normalized_sequence)
            spacer = str(row.get("spacer_seq") or "")
            role_guess = self._guess_role_from_row(row)

            if active_filter:
                if active_filter == "unknown":
                    if asset_kind:
                        continue
                elif asset_kind != active_filter:
                    continue

            audit_row = audit_by_key.get((asset_id, selected_genome_id)) if selected_genome_id else None
            audit_badge = self._format_asset_audit_badge(audit_row) if selected_genome_id else "genome-not-selected"
            hit_count = str(int(audit_row.get("total_hit_count") or 0)) if audit_row else "-"
            seq_preview = self._sequence_preview_text(normalized_sequence, length_nt)

            table_row = self.sequence_asset_table.rowCount()
            self.sequence_asset_table.insertRow(table_row)

            check_item = QTableWidgetItem()
            check_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check_item.setCheckState(Qt.CheckState.Unchecked)
            check_item.setData(Qt.ItemDataRole.UserRole, asset_id)
            self.sequence_asset_table.setItem(table_row, 0, check_item)
            self.sequence_asset_table.setItem(table_row, 1, self._set_readonly_table_item(QTableWidgetItem(display_name), asset_id))
            self.sequence_asset_table.setItem(table_row, 2, self._set_readonly_table_item(QTableWidgetItem(asset_kind or "-")))
            self.sequence_asset_table.setItem(table_row, 3, self._set_readonly_table_item(QTableWidgetItem(str(length_nt))))
            self.sequence_asset_table.setItem(table_row, 4, self._set_readonly_table_item(QTableWidgetItem(spacer or "-")))
            self.sequence_asset_table.setItem(table_row, 5, self._set_readonly_table_item(QTableWidgetItem(role_guess)))
            self.sequence_asset_table.setItem(table_row, 6, self._set_readonly_table_item(QTableWidgetItem("yes" if enabled else "no")))
            self.sequence_asset_table.setItem(table_row, 7, self._set_readonly_table_item(QTableWidgetItem(validation or "-")))
            self.sequence_asset_table.setItem(table_row, 8, self._set_readonly_table_item(QTableWidgetItem(audit_badge)))
            self.sequence_asset_table.setItem(table_row, 9, self._set_readonly_table_item(QTableWidgetItem(hit_count)))
            self.sequence_asset_table.setItem(table_row, 10, self._set_readonly_table_item(QTableWidgetItem(seq_preview)))

            if asset_kind == "adaptor_5p":
                self.pair_5p_combo.addItem(f"{display_name} ({asset_id}) | spacer={spacer} | len={length_nt}", asset_id)
            elif asset_kind == "adaptor_3p":
                self.pair_3p_combo.addItem(f"{display_name} ({asset_id}) | spacer={spacer} | len={length_nt}", asset_id)

            if asset_id == current_asset_id:
                selected_row = table_row

        if self.sequence_asset_table.rowCount() > 0:
            self.sequence_asset_table.selectRow(selected_row if selected_row >= 0 else 0)
        else:
            self._clear_selected_sequence_asset_detail()

        self._refresh_sequence_asset_audit_view()

    def _clear_selected_sequence_asset_detail(self) -> None:
        self.asset_id_value.setText("-")
        self.asset_display_name_edit.clear()
        self.asset_detail_kind_combo.setCurrentIndex(0)
        self.asset_role_guess_value.setText("-")
        self.asset_detail_notes_edit.clear()
        self.asset_sequence_value.setText("-")
        self.asset_spacer_value.setText("-")
        self.asset_length_value.setText("-")
        self.asset_validation_value.setText("-")

    def _selected_sequence_asset_id(self) -> str:
        row_index = self.sequence_asset_table.currentRow()
        if row_index < 0:
            return ""
        item = self.sequence_asset_table.item(row_index, 1)
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()

    def _on_sequence_asset_selected(self, row_index: int) -> None:
        if row_index < 0 or row_index >= len(self._sequence_assets):
            self._clear_selected_sequence_asset_detail()
            self._refresh_sequence_asset_audit_view()
            return
        row = self._sequence_assets[row_index]
        self.asset_id_value.setText(str(row.get("asset_id") or "-"))
        self.asset_display_name_edit.setText(str(row.get("display_name") or ""))
        self._select_combo_value(self.asset_detail_kind_combo, str(row.get("asset_kind") or ""))
        self.asset_role_guess_value.setText(self._guess_role_from_row(row))
        self.asset_detail_notes_edit.setText(str(row.get("notes") or ""))
        self.asset_sequence_value.setText(str(row.get("raw_sequence") or "-"))
        spacer = str(row.get("spacer_seq") or "")
        if spacer:
            self.asset_spacer_value.setText(
                f"{spacer} [{row.get('spacer_start_1based')}-{row.get('spacer_end_1based')}]"
            )
        else:
            self.asset_spacer_value.setText("(none)")
        self.asset_length_value.setText(str(len(str(row.get("normalized_sequence") or ""))))
        validation_message = str(row.get("validation_message") or "")
        validation = str(row.get("validation_status") or "")
        self.asset_validation_value.setText(
            f"{validation}" + (f" | {validation_message}" if validation_message else "")
        )
        self._refresh_sequence_asset_audit_view()

    def _reload_adaptor_pair_registry(self, *, sync_selection: bool = True) -> None:
        self._pair_rows = self._load_pair_registry()
        self._populate_pair_controls(sync_selection=sync_selection)

    def _populate_pair_controls(self, *, sync_selection: bool = True) -> None:
        previous_pair_id = ""
        if sync_selection:
            current_row = self.pair_list.currentRow()
            if current_row >= 0:
                current_item = self.pair_list.item(current_row, 1)
                if current_item is not None:
                    previous_pair_id = str(current_item.data(Qt.ItemDataRole.UserRole) or current_item.text() or "").strip()

        self.pair_list.blockSignals(True)
        try:
            self.pair_list.setRowCount(0)
            active_pair_id = self._active_pair_id()
            genome_id = self._selected_pair_audit_genome_id()
            selected_row = -1
            for row in self._pair_rows:
                pair_id = str(row.get("pair_id") or "")
                pair_name = str(row.get("pair_name") or pair_id)
                left = self._sequence_asset_lookup(str(row.get("adaptor_5p_asset_id") or ""))
                right = self._sequence_asset_lookup(str(row.get("adaptor_3p_asset_id") or ""))
                left_label = str(left.get("display_name") or row.get("adaptor_5p_asset_id") or "-")
                right_label = str(right.get("display_name") or row.get("adaptor_3p_asset_id") or "-")
                notes = str(row.get("notes") or "")
                enabled_text = "yes" if int(row.get("is_enabled") or 0) else "no"
                audit_text = "-"
                if genome_id:
                    summary = self._pair_audit_summary(row, genome_id)
                    audit_text = f"{summary['pair_status']}@{genome_id}"

                table_row = self.pair_list.rowCount()
                self.pair_list.insertRow(table_row)

                check_item = QTableWidgetItem("")
                check_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                check_item.setCheckState(Qt.CheckState.Unchecked)
                check_item.setData(Qt.ItemDataRole.UserRole, pair_id)
                self.pair_list.setItem(table_row, 0, check_item)

                pair_name_display = f"{pair_name} *" if pair_id == active_pair_id else pair_name
                self.pair_list.setItem(table_row, 1, self._set_readonly_table_item(QTableWidgetItem(pair_id), pair_id))
                self.pair_list.setItem(table_row, 2, self._set_readonly_table_item(QTableWidgetItem(pair_name_display)))
                self.pair_list.setItem(table_row, 3, self._set_readonly_table_item(QTableWidgetItem(left_label)))
                self.pair_list.setItem(table_row, 4, self._set_readonly_table_item(QTableWidgetItem(right_label)))
                self.pair_list.setItem(table_row, 5, self._set_readonly_table_item(QTableWidgetItem(notes or "-")))
                self.pair_list.setItem(table_row, 6, self._set_readonly_table_item(QTableWidgetItem(audit_text)))
                self.pair_list.setItem(table_row, 7, self._set_readonly_table_item(QTableWidgetItem(enabled_text)))

                if sync_selection and pair_id == previous_pair_id:
                    selected_row = table_row

            if sync_selection and self.pair_list.rowCount() > 0:
                self.pair_list.selectRow(selected_row if selected_row >= 0 else 0)
        finally:
            self.pair_list.blockSignals(False)

        if self.pair_list.rowCount() == 0:
            self._clear_pair_editor()
            if hasattr(self, "pair_audit_summary_caption"):
                self.pair_audit_summary_caption.setText(self.pair_audit_summary_default_text)
            if hasattr(self, "pair_audit_hits_table"):
                self._populate_hit_table(self.pair_audit_hits_table, [], include_side=True)
            return

        if sync_selection:
            current_row = self.pair_list.currentRow()
            if current_row >= 0:
                self._on_adaptor_pair_selected(current_row)

    def _active_pair_id(self) -> str:
        context = self._get_runtime_context()
        if context is None:
            return ""
        return str(get_selected_adaptor_pair_id(context.asset_db_path) or "").strip()

    def _reload_genome_selector_for_audit(self) -> None:
        context = self._get_runtime_context()
        previous_asset_genome_id = self._selected_asset_audit_genome_id()
        previous_pair_genome_id = self._selected_pair_audit_genome_id()
        self.asset_audit_genome_combo.blockSignals(True)
        self.pair_audit_genome_combo.blockSignals(True)
        self.asset_audit_genome_combo.clear()
        self.pair_audit_genome_combo.clear()
        if context is None:
            self.asset_audit_genome_combo.blockSignals(False)
            self.pair_audit_genome_combo.blockSignals(False)
            return
        genomes = list_genome_assets(context.asset_db_path)
        for row in genomes:
            genome_id = str(row.get("asset_id") or row.get("genome_id") or "")
            display_name = str(row.get("display_name") or genome_id)
            label = f"{display_name} ({genome_id})"
            self.asset_audit_genome_combo.addItem(label, genome_id)
            self.pair_audit_genome_combo.addItem(label, genome_id)
        self._select_combo_value(self.asset_audit_genome_combo, previous_asset_genome_id)
        self._select_combo_value(self.pair_audit_genome_combo, previous_pair_genome_id or previous_asset_genome_id)
        self.asset_audit_genome_combo.blockSignals(False)
        self.pair_audit_genome_combo.blockSignals(False)

    def _selected_asset_audit_genome_id(self) -> str:
        return str(self.asset_audit_genome_combo.currentData() or "").strip()

    def _selected_pair_audit_genome_id(self) -> str:
        return str(self.pair_audit_genome_combo.currentData() or "").strip()

    def _refresh_pair_table_audit_column(self) -> None:
        genome_id = self._selected_pair_audit_genome_id()
        self.pair_list.blockSignals(True)
        try:
            for row_index, row in enumerate(self._pair_rows):
                if row_index >= self.pair_list.rowCount():
                    break
                audit_text = "-"
                if genome_id:
                    summary = self._pair_audit_summary(row, genome_id)
                    audit_text = f"{summary['pair_status']}@{genome_id}"
                item = self.pair_list.item(row_index, 6)
                if item is None:
                    item = self._set_readonly_table_item(QTableWidgetItem(audit_text))
                    self.pair_list.setItem(row_index, 6, item)
                else:
                    item.setText(audit_text)
        finally:
            self.pair_list.blockSignals(False)

    def _on_asset_audit_genome_changed(self, _index: int) -> None:
        self._populate_sequence_asset_controls()
        self._refresh_pair_table_audit_column()
        self._refresh_pair_audit_view()

    def _on_pair_audit_genome_changed(self, _index: int) -> None:
        self._refresh_pair_table_audit_column()
        self._refresh_pair_audit_view()

    def _sequence_asset_audit_map(self) -> dict[tuple[str, str], dict[str, object]]:
        audit_by_key: dict[tuple[str, str], dict[str, object]] = {}
        for row in self._audit_rows:
            asset_id = str(row.get("asset_id") or "").strip()
            genome_id = str(row.get("genome_id") or "").strip()
            if asset_id and genome_id:
                audit_by_key[(asset_id, genome_id)] = row
        return audit_by_key

    def _format_asset_audit_badge(self, audit_row: dict[str, object] | None) -> str:
        if not audit_row:
            return "audit=not-audited"
        total_hits = int(audit_row.get("total_hit_count") or 0)
        if total_hits > 0:
            return f"audit=FAIL hits={total_hits}"
        return "audit=PASS hits=0"

    def _pair_audit_summary(self, pair_row: dict[str, object], genome_id: str) -> dict[str, object]:
        left_id = str(pair_row.get("adaptor_5p_asset_id") or "").strip()
        right_id = str(pair_row.get("adaptor_3p_asset_id") or "").strip()
        audit_by_key = self._sequence_asset_audit_map()
        left_audit = audit_by_key.get((left_id, genome_id)) if genome_id else None
        right_audit = audit_by_key.get((right_id, genome_id)) if genome_id else None
        if not genome_id:
            pair_status = "genome-not-selected"
        elif left_audit is None or right_audit is None:
            pair_status = "incomplete"
        elif int(left_audit.get("total_hit_count") or 0) > 0 or int(right_audit.get("total_hit_count") or 0) > 0:
            pair_status = "fail"
        else:
            pair_status = "pass"
        return {
            "pair_status": pair_status,
            "left_audit": left_audit,
            "right_audit": right_audit,
        }

    def _apply_sequence_asset_summary(
        self,
        audit_row: dict[str, object] | None,
        *,
        genome_label: str,
        asset_display_name: str,
        asset_kind: str,
    ) -> None:
        rows = dict(
            sequence_asset_summary_rows(
                genome_label=genome_label,
                asset_display_name=asset_display_name,
                asset_kind=asset_kind,
                audit_row=audit_row,
            )
        )
        self.asset_audit_genome_value.setText(rows.get("Genome", "-"))
        self.asset_audit_status_value.setText(rows.get("Status", "-"))
        self.asset_audit_asset_value.setText(rows.get("Asset", "-"))
        self.asset_audit_role_value.setText(rows.get("Role", "-"))
        self.asset_audit_hits_value.setText(rows.get("Hits", "-"))

    def _apply_pair_audit_summary(
        self,
        *,
        pair_status: str,
        genome_label: str,
        left_label: str,
        left_audit: dict[str, object] | None,
        right_label: str,
        right_audit: dict[str, object] | None,
    ) -> None:
        self.pair_audit_genome_value.setText(str(genome_label or "-"))
        status_text = str(pair_status or "").strip()
        self.pair_audit_status_value.setText(status_text.upper().replace("-", " ") if status_text else "-")
        sides = pair_summary_sides(
            left_label=left_label,
            left_audit=left_audit,
            right_label=right_label,
            right_audit=right_audit,
        )
        self.pair_audit_left_asset_value.setText(sides["5'"]["asset"])
        self.pair_audit_right_asset_value.setText(sides["3'"]["asset"])
        self.pair_audit_left_status_value.setText(sides["5'"]["status"])
        self.pair_audit_right_status_value.setText(sides["3'"]["status"])
        self.pair_audit_left_hits_value.setText(sides["5'"]["hits"])
        self.pair_audit_right_hits_value.setText(sides["3'"]["hits"])

    def _hit_table_item(self, text: str, hit: dict[str, object]) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text))
        item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        item.setData(Qt.ItemDataRole.UserRole, hit)
        return item

    def _populate_hit_table(
        self,
        table: QTableWidget,
        hits: list[dict[str, object]],
        *,
        include_side: bool = False,
    ) -> None:
        table.setRowCount(0)
        if not hits:
            table.setRowCount(1)
            empty_item = QTableWidgetItem("No hits")
            empty_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            table.setItem(0, 0, empty_item)
            table.setSpan(0, 0, 1, table.columnCount())
            return
        table.setRowCount(len(hits))
        for row_index, hit in enumerate(hits):
            side = str(hit.get("_pair_side") or "") if include_side else ""
            normalized = normalize_hit_row(hit, side=side)
            col = 0
            if include_side:
                table.setItem(row_index, col, self._hit_table_item(normalized.get("side", "-"), hit))
                col += 1
            table.setItem(row_index, col, self._hit_table_item(normalized["sequence"], hit))
            col += 1
            table.setItem(row_index, col, self._hit_table_item(normalized["identity"], hit))
            col += 1
            table.setItem(row_index, col, self._hit_table_item(normalized["coverage"], hit))
            col += 1
            table.setItem(row_index, col, self._hit_table_item(normalized["position"], hit))
            col += 1
            table.setItem(row_index, col, self._hit_table_item(normalized["mismatch"], hit))
        table.resizeColumnsToContents()

    def _refresh_sequence_asset_audit_view(self) -> None:
        genome_id = self._selected_asset_audit_genome_id()
        genome_label = self.asset_audit_genome_combo.currentText().strip() or genome_id
        row_index = self.sequence_asset_table.currentRow()
        selected_asset_id = ""
        if row_index >= 0 and row_index < self.sequence_asset_table.rowCount():
            item = self.sequence_asset_table.item(row_index, 1)
            if item is not None:
                selected_asset_id = str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()
        self._sequence_audit_view_rows = []

        if not genome_id:
            self.asset_audit_summary_caption.setText(self.asset_audit_summary_default_text)
            self._apply_sequence_asset_summary(None, genome_label="-", asset_display_name="-", asset_kind="")
            self._populate_hit_table(self.asset_audit_hits_table, [])
            return

        for row in self._audit_rows:
            if str(row.get("genome_id") or "") != genome_id:
                continue
            if selected_asset_id and str(row.get("asset_id") or "") != selected_asset_id:
                continue
            self._sequence_audit_view_rows.append(row)

        asset_row = self._sequence_asset_lookup(selected_asset_id) if selected_asset_id else {}
        audit_row = self._sequence_audit_view_rows[0] if self._sequence_audit_view_rows else None

        if audit_row is not None:
            display_name = str(
                audit_row.get("asset_display_name") or asset_row.get("display_name") or audit_row.get("asset_id") or "-"
            )
            asset_kind = str(audit_row.get("asset_kind") or asset_row.get("asset_kind") or "")
            self.asset_audit_summary_caption.setText(f"Cached audit result for {display_name} on {genome_label}.")
        elif selected_asset_id:
            display_name = str(asset_row.get("display_name") or selected_asset_id)
            asset_kind = str(asset_row.get("asset_kind") or "")
            self.asset_audit_summary_caption.setText(
                f"No cached audit result for asset={selected_asset_id} on genome={genome_id}."
            )
        else:
            display_name = "-"
            asset_kind = ""
            self.asset_audit_summary_caption.setText(f"No cached audit results for genome={genome_id}.")

        self._apply_sequence_asset_summary(
            audit_row,
            genome_label=genome_label,
            asset_display_name=display_name,
            asset_kind=asset_kind,
        )
        self._populate_hit_table(self.asset_audit_hits_table, hits_from_audit_row(audit_row))

    def _refresh_pair_audit_view(self) -> None:
        genome_id = self._selected_pair_audit_genome_id()
        genome_label = self.pair_audit_genome_combo.currentText().strip() or genome_id
        self._pair_audit_view_rows = []

        if not genome_id:
            self.pair_audit_summary_caption.setText(self.pair_audit_summary_default_text)
            self._apply_pair_audit_summary(
                pair_status="-", genome_label="-", left_label="-", left_audit=None, right_label="-", right_audit=None
            )
            self._populate_hit_table(self.pair_audit_hits_table, [], include_side=True)
            return

        pair_id = ""
        current_row = self.pair_list.currentRow()
        if current_row >= 0:
            current_item = self.pair_list.item(current_row, 1)
            if current_item is not None:
                pair_id = str(current_item.data(Qt.ItemDataRole.UserRole) or current_item.text() or "").strip()
        pair_row = None
        if pair_id:
            for row in self._pair_rows:
                if str(row.get("pair_id") or "") == pair_id:
                    pair_row = row
                    break
        if pair_row is None and self._pair_rows:
            pair_row = self._pair_rows[0]
        if pair_row is None:
            self.pair_audit_summary_caption.setText("No adaptor pairs registered.")
            self._apply_pair_audit_summary(
                pair_status="-",
                genome_label=genome_label,
                left_label="-",
                left_audit=None,
                right_label="-",
                right_audit=None,
            )
            self._populate_hit_table(self.pair_audit_hits_table, [], include_side=True)
            return

        summary = self._pair_audit_summary(pair_row, genome_id)
        pair_name = str(pair_row.get("pair_name") or pair_row.get("pair_id") or "")
        left_id = str(pair_row.get("adaptor_5p_asset_id") or "")
        right_id = str(pair_row.get("adaptor_3p_asset_id") or "")
        left_asset_row = self._sequence_asset_lookup(left_id)
        right_asset_row = self._sequence_asset_lookup(right_id)
        left_label = str(left_asset_row.get("display_name") or left_id or "-")
        right_label = str(right_asset_row.get("display_name") or right_id or "-")
        self._pair_audit_view_rows.append({"pair_id": str(pair_row.get("pair_id") or ""), **summary})
        self.pair_audit_summary_caption.setText(f"{pair_name} on {genome_label}.")
        self._apply_pair_audit_summary(
            pair_status=str(summary["pair_status"]),
            genome_label=genome_label,
            left_label=left_label,
            left_audit=summary.get("left_audit"),
            right_label=right_label,
            right_audit=summary.get("right_audit"),
        )
        hits: list[dict[str, object]] = []
        for hit in hits_from_audit_row(summary.get("left_audit")):
            tagged = dict(hit)
            tagged["_pair_side"] = "5'"
            hits.append(tagged)
        for hit in hits_from_audit_row(summary.get("right_audit")):
            tagged = dict(hit)
            tagged["_pair_side"] = "3'"
            hits.append(tagged)
        self._populate_hit_table(self.pair_audit_hits_table, hits, include_side=True)

    # [P0057f-r2] begin
    def _show_asset_audit_raw_dialog(self) -> None:
        rows = list(self._sequence_audit_view_rows or [])
        if not rows:
            QMessageBox.information(self, "Raw Audit", "No cached audit result is loaded for the current selection.")
            return
        self._show_raw_audit_dialog("Raw Sequence Asset Audit", rows[0])

    def _show_pair_audit_raw_dialog(self) -> None:
        if not self._pair_audit_view_rows:
            QMessageBox.information(self, "Raw Audit", "No cached pair audit summary is loaded for the current selection.")
            return
        self._show_raw_audit_dialog("Raw Adaptor Pair Audit", self._pair_audit_view_rows[0])

    def _show_raw_audit_dialog(self, title: str, payload: dict[str, object]) -> None:
        try:
            body = json.dumps(payload, indent=2, sort_keys=True, default=str)
        except (TypeError, ValueError) as exc:
            body = f"Could not serialize raw audit payload: {type(exc).__name__}: {exc}"
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(820, 520)
        layout = QVBoxLayout(dialog)
        viewer = QPlainTextEdit(dialog)
        viewer.setReadOnly(True)
        viewer.setFont(self._fixed_width_alignment_font())
        viewer.setPlainText(body)
        layout.addWidget(viewer)
        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
        button_box.rejected.connect(dialog.reject)
        button_box.accepted.connect(dialog.accept)
        button_box.button(QDialogButtonBox.StandardButton.Close).clicked.connect(dialog.close)
        layout.addWidget(button_box)
        dialog.exec()

    def _fixed_width_alignment_font(self) -> QFont:
        for family in ("Menlo", "Courier New", "Courier"):
            font = QFont(family)
            if QFontInfo(font).family() == family:
                return font
        return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

    def _alignment_midline(self, qseq: str, sseq: str) -> str:
        width = min(len(qseq), len(sseq))
        chars = []
        for idx in range(width):
            chars.append("|" if qseq[idx] == sseq[idx] else " ")
        return "".join(chars)

    def _show_alignment_dialog(self, hit: dict[str, object]) -> None:
        qseq = str(hit.get("qseq") or "")
        sseq = str(hit.get("sseq") or "")
        if not qseq or not sseq:
            QMessageBox.information(self, "Alignment", "No stored alignment sequence is available for this hit.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Off-target Alignment")
        dialog.resize(820, 420)
        layout = QVBoxLayout(dialog)
        viewer = QPlainTextEdit(dialog)
        viewer.setReadOnly(True)
        viewer.setFont(self._fixed_width_alignment_font())
        subject = str(hit.get("sseqid") or "-")
        qstart = hit.get("qstart", "-")
        qend = hit.get("qend", "-")
        sstart = hit.get("sstart", "-")
        send = hit.get("send", "-")
        pident = hit.get("pident", "-")
        qcov = hit.get("qcovhsp", "-")
        mismatch = hit.get("mismatch", "-")
        gapopen = hit.get("gapopen", "-")
        side = str(hit.get("_pair_side") or "").strip()
        side_line = f"Pair side: {side}\n" if side else ""
        body = (
            f"{side_line}"
            f"Subject : {subject}\n"
            f"Query   : {qstart}-{qend}\n"
            f"Subject : {sstart}-{send}\n"
            f"Identity: {pident}   Qcov: {qcov}   Mismatch: {mismatch}   Gapopen: {gapopen}\n\n"
            f"Query   : {qseq}\n"
            f"Match   : {self._alignment_midline(qseq, sseq)}\n"
            f"Subject : {sseq}\n"
        )
        viewer.setPlainText(body)
        layout.addWidget(viewer)
        dialog.exec()
    # [P0057f-r2] end

    def _reload_sequence_asset_audits(self) -> None:
        context = self._get_runtime_context()
        self._audit_rows = []
        if context is not None:
            self._audit_rows = list_sequence_asset_genome_audits(context.asset_db_path)
        self._refresh_sequence_asset_audit_view()
        self._refresh_pair_audit_view()

    def _sequence_asset_lookup(self, asset_id: str) -> dict[str, object]:
        for row in self._sequence_assets:
            if str(row.get("asset_id") or "") == str(asset_id):
                return row
        return {}

    def _select_combo_value(self, combo: QComboBox, value: str) -> None:
        for idx in range(combo.count()):
            if str(combo.itemData(idx) or "") == str(value or ""):
                combo.setCurrentIndex(idx)
                return
        combo.setCurrentIndex(0)

    def _guess_role_from_row(self, row: dict[str, object]) -> str:
        kind = str(row.get("asset_kind") or "")
        if kind == "adaptor_5p":
            return "5' adaptor"
        if kind == "adaptor_3p":
            return "3' adaptor"
        spacer = str(row.get("spacer_seq") or "")
        start = row.get("spacer_start_1based")
        end = row.get("spacer_end_1based")
        seq_len = len(str(row.get("normalized_sequence") or ""))
        if spacer and start == 1:
            return "5' adaptor (auto)"
        if spacer and end == seq_len:
            return "3' adaptor (auto)"
        return "unknown"

    def _guess_kind_for_row(self, row: dict[str, object]) -> str:
        guess = self._guess_role_from_row(row)
        if guess.startswith("5' adaptor"):
            return "adaptor_5p"
        if guess.startswith("3' adaptor"):
            return "adaptor_3p"
        return "other"

    def _load_pair_registry(self) -> list[dict[str, object]]:
        context = self._get_runtime_context()
        if context is None:
            return []
        return [dict(row) for row in list_adaptor_pairs(context.asset_db_path, is_enabled=None)]

    def _save_pair_registry(self) -> None:
        return

    def _next_pair_id(self) -> str:
        existing = {str(row.get("pair_id") or "") for row in self._pair_rows}
        idx = 1
        while True:
            pair_id = f"PAIR_{idx:04d}"
            if pair_id not in existing:
                return pair_id
            idx += 1

    def _set_pair_editor_values(
        self,
        *,
        pair_id: str,
        pair_name: str,
        notes: str,
        adaptor_5p_asset_id: str,
        adaptor_3p_asset_id: str,
    ) -> None:
        self._pair_editor_loading = True
        self.pair_name_edit.blockSignals(True)
        self.pair_notes_edit.blockSignals(True)
        self.pair_5p_combo.blockSignals(True)
        self.pair_3p_combo.blockSignals(True)
        try:
            self.pair_id_value.setText(pair_id or "(new)")
            self.pair_name_edit.setText(pair_name)
            self.pair_notes_edit.setText(notes)
            self._select_combo_value(self.pair_5p_combo, adaptor_5p_asset_id)
            self._select_combo_value(self.pair_3p_combo, adaptor_3p_asset_id)
        finally:
            self.pair_name_edit.blockSignals(False)
            self.pair_notes_edit.blockSignals(False)
            self.pair_5p_combo.blockSignals(False)
            self.pair_3p_combo.blockSignals(False)
            self._pair_editor_loading = False

    def _clear_pair_editor(self) -> None:
        self._set_pair_editor_values(
            pair_id="(new)",
            pair_name="",
            notes="",
            adaptor_5p_asset_id="",
            adaptor_3p_asset_id="",
        )

    def _start_new_pair(self) -> None:
        self.pair_list.blockSignals(True)
        self.pair_list.clearSelection()
        self.pair_list.setCurrentCell(-1, -1)
        self.pair_list.blockSignals(False)
        self._clear_pair_editor()
        self.pair_audit_summary_caption.setText(self.pair_audit_summary_default_text)
        if hasattr(self, "pair_audit_hits_table"):
            self._populate_hit_table(self.pair_audit_hits_table, [], include_side=True)

    def _checked_sequence_asset_ids(self) -> list[str]:
        ids: list[str] = []
        for idx in range(self.sequence_asset_table.rowCount()):
            item = self.sequence_asset_table.item(idx, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(str(item.data(Qt.ItemDataRole.UserRole) or ""))
        return ids

    def _check_all_sequence_assets(self) -> None:
        for idx in range(self.sequence_asset_table.rowCount()):
            item = self.sequence_asset_table.item(idx, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Checked)

    def _clear_checked_sequence_assets(self) -> None:
        for idx in range(self.sequence_asset_table.rowCount()):
            item = self.sequence_asset_table.item(idx, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)

    def _apply_kind_to_selected_or_checked_sequence_assets(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Update Error", "Runtime context is not available.")
            return
        checked_ids = self._checked_sequence_asset_ids()
        target_ids = checked_ids or ([self._selected_sequence_asset_id()] if self._selected_sequence_asset_id() else [])
        if not target_ids:
            QMessageBox.warning(self, "Update Error", "Select a sequence asset or check one or more sequence assets first.")
            return
        target_kind = str(self.asset_detail_kind_combo.currentData() or "").strip()
        failures: list[str] = []
        for asset_id in target_ids:
            details = get_sequence_asset_details(context.asset_db_path, asset_id)
            try:
                register_sequence_asset(
                    context.asset_db_path,
                    asset_id=asset_id,
                    asset_name=str(details["display_name"]),
                    asset_kind=target_kind,
                    raw_sequence=str(details["raw_sequence"]),
                    notes=str(details.get("notes") or ""),
                    source_path=str(details.get("source_path") or ""),
                    status=str(details.get("status") or "registered"),
                    is_enabled=int(details.get("is_enabled", 1)),
                )
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{asset_id}: {type(exc).__name__}: {exc}")
        self._reload_sequence_asset_registry()
        if failures:
            QMessageBox.warning(self, "Kind Update Partial Failure", "\n".join(failures[:20]))
            self.sequence_asset_status_label.setText("Some checked sequence assets failed to update.")
        else:
            self.sequence_asset_status_label.setText(
                f"Updated kind for sequence assets: n={len(target_ids)} -> {target_kind}"
            )

    def _delete_checked_sequence_assets(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Delete Error", "Runtime context is not available.")
            return
        checked_ids = self._checked_sequence_asset_ids()
        if not checked_ids:
            QMessageBox.warning(self, "Delete Error", "Check one or more sequence assets first.")
            return
        referenced_pairs: list[str] = []
        for pair in self._pair_rows:
            if str(pair.get("adaptor_5p_asset_id") or "") in checked_ids or str(pair.get("adaptor_3p_asset_id") or "") in checked_ids:
                referenced_pairs.append(str(pair.get("pair_name") or pair.get("pair_id") or ""))
        if referenced_pairs:
            QMessageBox.warning(
                self,
                "Delete Error",
                "Some checked assets are used by adaptor pairs. Delete those pairs first.\n\n"
                + "\n".join(sorted(set(referenced_pairs))[:20]),
            )
            return
        confirm = QMessageBox.question(self, "Delete Checked Sequence Assets", f"Delete {len(checked_ids)} checked sequence asset(s)?")
        if confirm != QMessageBox.StandardButton.Yes:
            return
        failures: list[str] = []
        for asset_id in checked_ids:
            try:
                delete_sequence_asset(context.asset_db_path, asset_id)
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{asset_id}: {type(exc).__name__}: {exc}")
        self._reload_sequence_asset_registry()
        if failures:
            QMessageBox.warning(self, "Delete Partial Failure", "\n".join(failures[:20]))
            self.sequence_asset_status_label.setText("Some checked sequence assets failed to delete.")
        else:
            self.sequence_asset_status_label.setText(f"Deleted checked sequence assets: n={len(checked_ids)}")

    def _checked_pair_ids(self) -> list[str]:
        ids: list[str] = []
        for row_index in range(self.pair_list.rowCount()):
            item = self.pair_list.item(row_index, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(str(item.data(Qt.ItemDataRole.UserRole) or ""))
        return ids

    def _check_all_adaptor_pairs(self) -> None:
        for row_index in range(self.pair_list.rowCount()):
            item = self.pair_list.item(row_index, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Checked)

    def _clear_checked_adaptor_pairs(self) -> None:
        for row_index in range(self.pair_list.rowCount()):
            item = self.pair_list.item(row_index, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)

    def _create_or_update_adaptor_pair(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Pair Error", "Runtime context is not available.")
            return
        pair_name = self.pair_name_edit.text().strip()
        adaptor_5p_asset_id = str(self.pair_5p_combo.currentData() or "").strip()
        adaptor_3p_asset_id = str(self.pair_3p_combo.currentData() or "").strip()
        notes = self.pair_notes_edit.text().strip()
        if not pair_name:
            QMessageBox.warning(self, "Pair Error", "Pair name is required.")
            return
        if not adaptor_5p_asset_id or not adaptor_3p_asset_id:
            QMessageBox.warning(self, "Pair Error", "Select one 5' adaptor and one 3' adaptor.")
            return
        if adaptor_5p_asset_id == adaptor_3p_asset_id:
            QMessageBox.warning(self, "Pair Error", "5' adaptor and 3' adaptor must be different assets.")
            return
        pair_id = self.pair_id_value.text().strip()
        if pair_id == "(new)":
            pair_id = ""
        try:
            saved_pair_id = register_adaptor_pair(
                context.asset_db_path,
                pair_name=pair_name,
                adaptor_5p_asset_id=adaptor_5p_asset_id,
                adaptor_3p_asset_id=adaptor_3p_asset_id,
                pair_id=pair_id or None,
                notes=notes,
                is_enabled=1,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Pair Error", f"Could not create or update adaptor pair.\n\n{type(exc).__name__}: {exc}")
            self.pair_status_label.setText("Failed to save adaptor pair.")
            return
        self._reload_adaptor_pair_registry()
        for row_index in range(self.pair_list.rowCount()):
            item = self.pair_list.item(row_index, 1)
            if item is not None and str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "") == str(saved_pair_id):
                self.pair_list.selectRow(row_index)
                break
        self.pair_status_label.setText(f"Saved adaptor pair: {saved_pair_id}")

    def _on_adaptor_pair_selected(self, row_index: int) -> None:
        if getattr(self, "_pair_editor_loading", False):
            return
        if row_index < 0 or row_index >= len(self._pair_rows):
            self._clear_pair_editor()
            return
        row = self._pair_rows[row_index]
        self._set_pair_editor_values(
            pair_id=str(row.get("pair_id") or ""),
            pair_name=str(row.get("pair_name") or ""),
            notes=str(row.get("notes") or ""),
            adaptor_5p_asset_id=str(row.get("adaptor_5p_asset_id") or ""),
            adaptor_3p_asset_id=str(row.get("adaptor_3p_asset_id") or ""),
        )
        self._refresh_pair_audit_view()

    def _delete_checked_adaptor_pairs(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Pair Delete Error", "Runtime context is not available.")
            return
        checked_ids = set(self._checked_pair_ids())
        if not checked_ids:
            QMessageBox.warning(self, "Pair Delete Error", "Check one or more adaptor pairs first.")
            return
        confirm = QMessageBox.question(self, "Delete Checked Adaptor Pairs", f"Delete {len(checked_ids)} checked adaptor pair(s)?")
        if confirm != QMessageBox.StandardButton.Yes:
            return
        failures: list[str] = []
        for pair_id in checked_ids:
            try:
                delete_adaptor_pair(context.asset_db_path, pair_id)
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{pair_id}: {type(exc).__name__}: {exc}")
        self._reload_adaptor_pair_registry()
        if failures:
            QMessageBox.warning(self, "Pair Delete Partial Failure", "\n".join(failures[:20]))
            self.pair_status_label.setText("Some checked adaptor pairs failed to delete.")
        else:
            self.pair_status_label.setText(f"Deleted adaptor pairs: n={len(checked_ids)}")

    def _import_sequence_asset_fasta(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Import Error", "Runtime context is not available.")
            return
        fasta_path = self.asset_fasta_path_edit.text().strip()
        if not fasta_path:
            QMessageBox.warning(self, "Import Error", "Sequence FASTA path must be set.")
            return

        notes = self.asset_import_notes_edit.text().strip()
        try:
            rows = import_sequence_asset_fasta_records(
                context.asset_db_path,
                fasta_path=fasta_path,
                asset_kind="other",
                notes=notes,
            )
            # Auto-guess role from lowercase spacer position and update records.
            for row in rows:
                guessed_kind = self._guess_kind_for_row(row)
                if guessed_kind == "other":
                    continue
                details = get_sequence_asset_details(context.asset_db_path, str(row["asset_id"]))
                register_sequence_asset(
                    context.asset_db_path,
                    asset_id=str(details["asset_id"]),
                    asset_name=str(details["display_name"]),
                    asset_kind=guessed_kind,
                    raw_sequence=str(details["raw_sequence"]),
                    notes=str(details.get("notes") or ""),
                    source_path=str(details.get("source_path") or ""),
                    status=str(details.get("status") or "registered"),
                    is_enabled=int(details.get("is_enabled", 1)),
                )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Import Failed", f"Could not import sequence asset FASTA.\n\n{type(exc).__name__}: {exc}")
            self.sequence_asset_status_label.setText("Sequence asset FASTA import failed.")
            return

        self._last_asset_fasta_path = fasta_path
        self._reload_sequence_asset_registry()
        self.sequence_asset_status_label.setText(
            f"Imported sequence assets: n={len(rows)} | source={Path(fasta_path).name}"
        )

    def _save_selected_sequence_asset(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Save Error", "Runtime context is not available.")
            return
        asset_id = self._selected_sequence_asset_id()
        if not asset_id:
            QMessageBox.warning(self, "Save Error", "Select a sequence asset first.")
            return

        details = get_sequence_asset_details(context.asset_db_path, asset_id)
        try:
            register_sequence_asset(
                context.asset_db_path,
                asset_id=asset_id,
                asset_name=self.asset_display_name_edit.text().strip() or details["display_name"],
                asset_kind=str(self.asset_detail_kind_combo.currentData() or details["asset_kind"]),
                raw_sequence=details["raw_sequence"],
                notes=self.asset_detail_notes_edit.text().strip(),
                source_path=details.get("source_path", ""),
                status=details.get("status", "registered"),
                is_enabled=int(details.get("is_enabled", 1)),
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Save Error", f"Failed to update sequence asset.\n\n{type(exc).__name__}: {exc}")
            self.sequence_asset_status_label.setText("Failed to update sequence asset.")
            return

        self._reload_sequence_asset_registry()
        self.sequence_asset_status_label.setText(f"Saved sequence asset: {asset_id}")

    def _toggle_selected_sequence_asset(self) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Toggle Error", "Runtime context is not available.")
            return
        asset_id = self._selected_sequence_asset_id()
        if not asset_id:
            QMessageBox.warning(self, "Toggle Error", "Select a sequence asset first.")
            return

        details = get_sequence_asset_details(context.asset_db_path, asset_id)
        new_enabled = not bool(int(details.get("is_enabled", 1)))
        try:
            set_sequence_asset_enabled(context.asset_db_path, asset_id, new_enabled)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Toggle Error", f"Failed to toggle sequence asset.\n\n{type(exc).__name__}: {exc}")
            self.sequence_asset_status_label.setText("Failed to toggle sequence asset.")
            return

        self._reload_sequence_asset_registry()
        self.sequence_asset_status_label.setText(
            f"{'Enabled' if new_enabled else 'Disabled'} sequence asset: {asset_id}"
        )

    def _resolve_blastn_executable(self) -> str:
        found = shutil.which("blastn")
        if not found:
            raise FileNotFoundError("blastn executable was not found on PATH.")
        return found

    def _resolve_blast_db_for_genome(self, genome_id: str) -> dict[str, str]:
        context = self._get_runtime_context()
        if context is None:
            raise ValueError("Runtime context is not available.")
        dbs = list_blast_db_assets(context.asset_db_path, include_disabled=False)
        for row in dbs:
            if str(row.get("genome_id") or "") != str(genome_id):
                continue
            build_status = str(row.get("build_status") or "").strip().lower()
            if build_status not in {"ready", "completed"}:
                continue
            return get_blast_db_asset_details(context.asset_db_path, str(row["blast_db_id"]))
        raise ValueError(f"No ready enabled BLAST DB asset found for genome_id={genome_id}")

    def _run_sequence_asset_audit_from_asset_tab(self) -> None:
        checked_ids = self._checked_sequence_asset_ids()
        target_ids = checked_ids or ([self._selected_sequence_asset_id()] if self._selected_sequence_asset_id() else [])
        if not target_ids:
            QMessageBox.warning(self, "Audit Error", "Select or check one or more sequence assets first.")
            return
        self._run_sequence_asset_audit_job(
            asset_ids=target_ids,
            genome_id=self._selected_asset_audit_genome_id(),
            source_label="Sequence Assets",
            status_setter=self.sequence_asset_status_label.setText,
        )

    def _run_sequence_asset_audit_from_pair_tab(self) -> None:
        checked_pair_ids = self._checked_pair_ids()
        if not checked_pair_ids:
            QMessageBox.warning(self, "Audit Error", "Check one or more adaptor pairs first.")
            return
        pair_lookup = {str(row.get("pair_id") or ""): row for row in self._pair_rows}
        asset_ids: list[str] = []
        for pair_id in checked_pair_ids:
            pair_row = pair_lookup.get(pair_id)
            if not pair_row:
                continue
            for key in ("adaptor_5p_asset_id", "adaptor_3p_asset_id"):
                asset_id = str(pair_row.get(key) or "").strip()
                if asset_id and asset_id not in asset_ids:
                    asset_ids.append(asset_id)
        self._run_sequence_asset_audit_job(
            asset_ids=asset_ids,
            genome_id=self._selected_pair_audit_genome_id(),
            source_label="Adaptor Pairs",
            status_setter=self.pair_status_label.setText,
        )

    def _run_sequence_asset_audit_job(
        self,
        *,
        asset_ids: list[str],
        genome_id: str,
        source_label: str,
        status_setter,
    ) -> None:
        context = self._get_runtime_context()
        if context is None:
            QMessageBox.critical(self, "Audit Error", "Runtime context is not available.")
            return
        normalized_asset_ids = [str(asset_id).strip() for asset_id in asset_ids if str(asset_id).strip()]
        if not normalized_asset_ids or not genome_id:
            QMessageBox.warning(self, "Audit Error", "Select a genome and at least one sequence asset.")
            return

        try:
            blastn_executable = self._resolve_blastn_executable()
            blast_db = self._resolve_blast_db_for_genome(genome_id)
            audit_summaries: list[str] = []
            for asset_id in normalized_asset_ids:
                asset = get_sequence_asset_details(context.asset_db_path, asset_id)
                with tempfile.TemporaryDirectory(prefix="sequence_asset_audit_") as tmpdir:
                    tmpdir_path = Path(tmpdir)
                    query_fasta = tmpdir_path / "asset_query.fa"
                    out_tsv = tmpdir_path / "blast_hits.tsv"
                    query_fasta.write_text(
                        f">{asset['asset_id']}\n{asset['normalized_sequence']}\n",
                        encoding="utf-8",
                    )
                    command = [
                        blastn_executable,
                        "-task", "blastn-short",
                        "-db", str(blast_db["db_prefix"]),
                        "-query", str(query_fasta),
                        "-out", str(out_tsv),
                        "-outfmt", "6 qseqid sseqid length pident mismatch gapopen qstart qend sstart send evalue bitscore qcovhsp qseq sseq",
                        "-dust", "no",
                        "-soft_masking", "false",
                        "-num_threads", "1",
                        "-qcov_hsp_perc", "100",
                        "-perc_identity", "85",
                        "-max_hsps", "1",
                    ]
                    completed = subprocess.run(command, capture_output=True, text=True, check=False)
                    if completed.returncode != 0:
                        raise RuntimeError(
                            f"blastn failed for asset_id={asset_id} with returncode={completed.returncode}: {completed.stderr.strip()}"
                        )

                    hits: list[dict[str, object]] = []
                    if out_tsv.exists():
                        for line in out_tsv.read_text(encoding="utf-8").splitlines():
                            line = line.strip()
                            if not line:
                                continue
                            fields = line.split("	")
                            if len(fields) < 15:
                                continue
                            hits.append(
                                {
                                    "qseqid": fields[0],
                                    "sseqid": fields[1],
                                    "length": int(fields[2]),
                                    "pident": float(fields[3]),
                                    "mismatch": int(fields[4]),
                                    "gapopen": int(fields[5]),
                                    "qstart": int(fields[6]),
                                    "qend": int(fields[7]),
                                    "sstart": int(fields[8]),
                                    "send": int(fields[9]),
                                    "evalue": fields[10],
                                    "bitscore": fields[11],
                                    "qcovhsp": float(fields[12]),
                                    "qseq": fields[13],
                                    "sseq": fields[14],
                                }
                            )

                exact_hit_count = sum(1 for row in hits if float(row["pident"]) >= 100.0 and float(row["qcovhsp"]) >= 100.0)
                near_hit_count = sum(1 for row in hits if not (float(row["pident"]) >= 100.0 and float(row["qcovhsp"]) >= 100.0))
                total_hit_count = len(hits)
                max_identity = max((float(row["pident"]) for row in hits), default=0.0)
                max_qcov = max((float(row["qcovhsp"]) for row in hits), default=0.0)
                summary = {
                    "asset_id": asset_id,
                    "genome_id": genome_id,
                    "blast_db_id": str(blast_db["blast_db_id"]),
                    "blast_db_prefix": str(blast_db["db_prefix"]),
                    "blast_command": command,
                    "exact_hit_count": exact_hit_count,
                    "near_hit_count": near_hit_count,
                    "total_hit_count": total_hit_count,
                    "max_identity": max_identity,
                    "max_qcov": max_qcov,
                    "hits": hits[:200],
                    "source_tab": source_label,
                }
                record_sequence_asset_genome_audit(
                    context.asset_db_path,
                    asset_id=asset_id,
                    genome_id=genome_id,
                    audit_tool="blastn-short",
                    audit_status="completed",
                    off_target_detected=bool(total_hit_count > 0),
                    exact_hit_count=exact_hit_count,
                    near_hit_count=near_hit_count,
                    total_hit_count=total_hit_count,
                    max_identity=max_identity,
                    max_qcov=max_qcov,
                    summary_json=summary,
                    notes=f"Recorded from Assets / Settings {source_label} audit (full-length mismatch-tolerant).",
                )
                audit_summaries.append(f"{asset_id}: hits={total_hit_count} exact={exact_hit_count} near={near_hit_count}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Audit Failed", f"Could not run sequence asset genome audit.\n\n{type(exc).__name__}: {exc}")
            status_setter("Sequence asset genome audit failed.")
            return

        self._reload_sequence_asset_audits()
        self._populate_sequence_asset_controls()
        self._populate_pair_controls()
        status_setter(
            f"{source_label} audit completed for genome={genome_id} | n_assets={len(normalized_asset_ids)} | "
            + "; ".join(audit_summaries[:8])
        )

# [P0053e-2] end
# [P0008] end
