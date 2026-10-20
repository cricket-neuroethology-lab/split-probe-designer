from __future__ import annotations

# [P0010] begin
from pathlib import Path
from datetime import datetime, timezone
import json
import re
import uuid

from PyQt5.QtCore import QSettings, QThread, Qt
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QSizePolicy,
)

from split_probe_designer.db.asset_db import (
    get_environment_config,
    get_external_tool_profile,
    get_external_tool_configs,
    get_external_tool_definitions,
    set_environment_config,
    set_external_tool_config,
    set_rna_tool_config,
    save_external_tool_profile,
)
from split_probe_designer.external.async_tool_worker import ExternalToolWorker
from split_probe_designer.external.tool_profile import (
    build_profile,
    configuration_fingerprint,
)
from split_probe_designer.external.tool_resolver import (
    RNA_LOGICAL_TOOL_NAMES,
    TOOL_NAMES,
    detect_rna_tools,
    detect_tools_conda_env,
    detect_tools_explicit_paths,
    results_to_json,
    summarize_test_results,
    resolve_rnastructure_dir_paths,
    resolve_viennarna_conda_paths,
    test_rna_tools,
    test_tools_conda_env,
    test_tools_explicit_paths,
    ToolTestResult,
)
from split_probe_designer.paths import default_asset_store_dir, resolve_user_path


VIENNA_EXECUTABLE_IDS = ("RNAfold", "RNAduplex")
PERSISTED_GENERIC_TOOL_NAMES = tuple(name for name in TOOL_NAMES if name not in VIENNA_EXECUTABLE_IDS)

TOOL_GRID_TOOL_MIN_WIDTH = 158
TOOL_GRID_VERSION_MIN_WIDTH = 144
TOOL_GRID_HORIZONTAL_SPACING = 24
SUPPORTED_STATUS_LABELS = (
    "Ready", "Detected", "Detecting", "Not configured", "Not tested", "not tested for this mode", "Failed",
)
CONDA_TOOL_TABLE_WIDTHS_KEY = "ui/conda_tool_resolution/column_widths_v1"
CONDA_TOOL_TABLE_COLUMN_COUNT = 4
CONDA_TOOL_TABLE_MIN_PATH_WIDTH = 320


class ExternalToolsWidget(QWidget):
    """External Tools / Environment settings UI.

    P0011 adds executable testing and version probing.
    P0011a keeps status/version labels readable in conda mode by disabling
    only explicit-path input widgets instead of disabling the entire group.
    P0011c adds Conda executable auto-detection.
    P0055e splits the UI by resolution mode so Conda mode shows a read-only
    resolved-path summary while Explicit mode shows editable per-tool paths.
    P0060b-r5b-4a-rev adds RNAstructure settings and RNA-aware tool handling.
    P0060b-r5b-4b-rev2 integrates ViennaRNA into the generic external tools
    list and keeps only RNAstructure as a dedicated section.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.tool_definitions = get_external_tool_definitions()
        self._tool_path_edits: dict[str, QLineEdit] = {}
        self._tool_status_labels: dict[str, QLabel] = {}
        self._tool_browse_buttons: dict[str, QPushButton] = {}
        self._tool_version_labels: dict[str, QLabel] = {}
        self._tool_name_labels: dict[str, QLabel] = {}
        self._conda_resolved_path_labels: dict[str, QLabel] = {}
        self._conda_status_labels: dict[str, QLabel] = {}
        self._conda_version_labels: dict[str, QLabel] = {}
        self._tool_last_results: dict[str, dict] = {}
        self._tool_results_mode = ""
        self._detection_state = "NOT_TESTED"
        self._detection_busy = False
        self._results_origin = "persisted"
        self._results_form_snapshot = None
        self._session_id = uuid.uuid4().hex
        self._active_request: dict | None = None
        self._worker: ExternalToolWorker | None = None
        self._worker_thread: QThread | None = None
        self._closing = False
        self._loading_profile = False
        self._profile_state = "SAVED"
        self._validation_state = "STALE"
        self._loaded_profile: dict | None = None
        self._environment_prefix = ""
        self._diagnostic_events: list[str] = []
        self._conda_column_widths_ready = False
        self._restoring_conda_column_widths = False

        self._rna_mode_combos: dict[str, QComboBox] = {}
        self._rna_fixed_mode_labels: dict[str, QLabel] = {}
        self._rna_conda_env_edits: dict[str, QLineEdit] = {}
        self._rna_conda_env_labels: dict[str, QLabel] = {}
        self._rna_executable_dir_edits: dict[str, QLineEdit] = {}
        self._rna_executable_dir_labels: dict[str, QLabel] = {}
        self._rna_executable_dir_browse_buttons: dict[str, QPushButton] = {}
        self._rna_path_edits: dict[str, dict[str, QLineEdit]] = {}
        self._rna_browse_buttons: dict[str, dict[str, QPushButton]] = {}
        self._rna_status_labels: dict[str, dict[str, QLabel]] = {}
        self._rna_version_labels: dict[str, dict[str, QLabel]] = {}
        self._rna_mode_summary_labels: dict[str, QLabel] = {}
        self._rna_last_results: dict[str, dict[str, dict]] = {}

        self._build_ui()
        self._wire_profile_state_signals()
        self.reload_from_db()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown_workers)

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(6)

        root_layout.addWidget(self._build_resolution_group())
        root_layout.addWidget(self._build_mode_stack(), 0)
        root_layout.addWidget(self._build_shared_executable_group())
        root_layout.addWidget(self._build_diagnostics_group())
        root_layout.addWidget(self._build_action_row())

    def _build_resolution_group(self) -> QGroupBox:
        group = QGroupBox("External Tools / Environment")
        layout = QGridLayout(group)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(4)

        self.resolution_mode_combo = QComboBox()
        self.resolution_mode_combo.addItem("Conda Environment", "conda_env")
        self.resolution_mode_combo.addItem("External Tool Paths", "external_path")
        self.resolution_mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.resolution_mode_combo.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.resolution_mode_combo.currentIndexChanged.connect(self._update_mode_ui)

        self.conda_executable_edit = QLineEdit()
        self.conda_browse_button = QPushButton("Browse...")
        self.conda_browse_button.clicked.connect(self._browse_conda_executable)

        conda_row = QHBoxLayout()
        conda_row.setContentsMargins(0, 0, 0, 0)
        conda_row.setSpacing(6)
        conda_row.addWidget(self.conda_executable_edit, 1)
        conda_row.addWidget(self.conda_browse_button, 0)

        self.conda_env_name_edit = QLineEdit()
        self.env_python_path_edit = QLineEdit()
        self.mode_summary_label = QLabel("Mode summary will appear here.")
        self.mode_summary_label.setWordWrap(True)

        layout.addWidget(QLabel("Resolution Mode"), 0, 0)
        layout.addWidget(self.resolution_mode_combo, 0, 1, 1, 1, Qt.AlignLeft)
        layout.addWidget(QLabel("Conda Executable"), 1, 0)
        layout.addWidget(self._wrap_layout(conda_row), 1, 1, 1, 3)
        layout.addWidget(QLabel("Conda Environment Name"), 2, 0)
        layout.addWidget(self.conda_env_name_edit, 2, 1, 1, 3)
        layout.addWidget(QLabel("Env Python Path (optional)"), 3, 0)
        layout.addWidget(self.env_python_path_edit, 3, 1, 1, 3)
        layout.addWidget(self.mode_summary_label, 4, 0, 1, 4)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(2, 1)
        layout.setColumnStretch(3, 6)

        self._resolution_group = group
        return group

    def _build_mode_stack(self) -> QStackedWidget:
        self.mode_stack = QStackedWidget()

        conda_page = QWidget()
        conda_layout = QVBoxLayout(conda_page)
        conda_layout.setContentsMargins(0, 0, 0, 0)
        conda_layout.setSpacing(0)
        conda_layout.addWidget(self._build_conda_mode_group(), 0, Qt.AlignTop)

        explicit_page = QWidget()
        explicit_layout = QVBoxLayout(explicit_page)
        explicit_layout.setContentsMargins(0, 0, 0, 0)
        explicit_layout.setSpacing(0)

        self.mode_stack.addWidget(conda_page)
        self.mode_stack.addWidget(explicit_page)
        return self.mode_stack

    def _build_conda_mode_group(self) -> QGroupBox:
        group = QGroupBox("Conda Environment Tool Resolution")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        table = QTableWidget(len(TOOL_NAMES), 4)
        table.setObjectName("condaToolResolutionTable")
        table.setHorizontalHeaderLabels(["Tool", "Version", "Status", "Executable Path"])
        table.setFocusPolicy(Qt.NoFocus)
        table.setAlternatingRowColors(True)

        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionsMovable(False)
        header.setCascadingSectionResizes(False)
        header.setMinimumSectionSize(48)
        for column in range(CONDA_TOOL_TABLE_COLUMN_COUNT):
            header.setSectionResizeMode(column, QHeaderView.Interactive)

        self._conda_resolved_path_labels.clear()
        self._conda_version_labels.clear()
        self._conda_status_labels.clear()

        for row, tool_name in enumerate(TOOL_NAMES):
            label_item = QTableWidgetItem(tool_name)
            label_item.setFlags(label_item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 0, label_item)

            path_label = QLabel("N/A")
            path_label.setWordWrap(False)
            version_label = QLabel("N/A")
            version_label.setWordWrap(True)
            status_label = QLabel("not tested")
            status_label.setWordWrap(True)

            table.setCellWidget(row, 1, version_label)
            table.setCellWidget(row, 2, status_label)
            table.setCellWidget(row, 3, path_label)

            self._conda_resolved_path_labels[tool_name] = path_label
            self._conda_version_labels[tool_name] = version_label
            self._conda_status_labels[tool_name] = status_label

        table.verticalHeader().setVisible(False)
        table.setSelectionMode(table.NoSelection)
        table.setEditTriggers(table.NoEditTriggers)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        row_height = max(22, table.verticalHeader().defaultSectionSize())
        header_height = max(24, table.horizontalHeader().sizeHint().height())
        visible_rows = min(7, max(1, table.rowCount()))
        table_height = header_height + row_height * visible_rows + 8
        table.setMinimumHeight(table_height)
        table.setMaximumHeight(table_height)

        self.conda_results_table = table
        self._restore_conda_table_widths()
        header.sectionResized.connect(self._persist_conda_table_widths)
        layout.addWidget(table, 0)
        return group

    def _saved_conda_table_widths(self) -> list[int] | None:
        raw = QSettings().value(CONDA_TOOL_TABLE_WIDTHS_KEY, "")
        if not raw:
            return None
        try:
            widths = json.loads(str(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if (
            not isinstance(widths, list)
            or len(widths) != CONDA_TOOL_TABLE_COLUMN_COUNT
            or any(not isinstance(width, int) or width < 48 for width in widths)
        ):
            return None
        return widths

    def _default_conda_table_widths(self) -> list[int]:
        table = self.conda_results_table
        metrics = table.fontMetrics()
        tool_width = max(
            150,
            metrics.horizontalAdvance(max(TOOL_NAMES, key=len)) + 32,
            table.horizontalHeader().sectionSizeHint(0) + 24,
        )
        version_width = max(120, metrics.horizontalAdvance("2.16.0+") + 40)
        status_width = max(
            150,
            max(metrics.horizontalAdvance(label) for label in SUPPORTED_STATUS_LABELS) + 40,
            table.horizontalHeader().sectionSizeHint(2) + 24,
        )
        available = max(0, table.viewport().width())
        path_width = max(
            CONDA_TOOL_TABLE_MIN_PATH_WIDTH,
            available - tool_width - version_width - status_width,
        )
        return [tool_width, version_width, status_width, path_width]

    def _apply_conda_table_widths(self, widths: list[int]) -> None:
        self._restoring_conda_column_widths = True
        try:
            for column, width in enumerate(widths):
                self.conda_results_table.setColumnWidth(column, int(width))
        finally:
            self._restoring_conda_column_widths = False
            self._conda_column_widths_ready = True

    def _restore_conda_table_widths(self) -> None:
        saved = self._saved_conda_table_widths()
        if saved is not None:
            self._apply_conda_table_widths(saved)

    def _apply_default_conda_table_widths(self) -> None:
        if self._conda_column_widths_ready:
            return
        self._apply_conda_table_widths(self._default_conda_table_widths())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_default_conda_table_widths()

    def _persist_conda_table_widths(
        self,
        _logical_index: int,
        _old_size: int,
        _new_size: int,
    ) -> None:
        if not self._conda_column_widths_ready or self._restoring_conda_column_widths:
            return
        widths = [
            self.conda_results_table.columnWidth(column)
            for column in range(CONDA_TOOL_TABLE_COLUMN_COUNT)
        ]
        settings = QSettings()
        settings.setValue(CONDA_TOOL_TABLE_WIDTHS_KEY, json.dumps(widths))
        settings.sync()

    def _build_shared_executable_group(self) -> QGroupBox:
        """Build both executable sections in one structural column system."""
        group = QGroupBox("Executable Configuration")
        layout = QGridLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setHorizontalSpacing(TOOL_GRID_HORIZONTAL_SPACING)
        layout.setVerticalSpacing(4)
        layout.setColumnMinimumWidth(0, TOOL_GRID_TOOL_MIN_WIDTH)
        layout.setColumnMinimumWidth(1, TOOL_GRID_VERSION_MIN_WIDTH)
        status_minimum = max(
            QLabel(text).sizeHint().width() for text in SUPPORTED_STATUS_LABELS
        )
        layout.setColumnMinimumWidth(2, status_minimum)
        layout.setColumnStretch(3, 1)
        layout.setColumnStretch(4, 0)
        self._shared_executable_grid = layout
        self._explicit_tools_layout = layout
        self._rna_tools_layout = layout
        self._external_grid_widgets: list[QWidget] = []

        row = 0
        external_section = QLabel("External Tool Paths")
        external_section.setStyleSheet("font-weight: 600;")
        layout.addWidget(external_section, row, 0, 1, 5)
        self._external_grid_widgets.append(external_section)
        row += 1
        tool_header = QLabel("Tool")
        version_header = QLabel("Version")
        status_header = QLabel("Status")
        path_header = QLabel("Executable Path")
        browse_header = QLabel("Browse")
        external_headers = (tool_header, version_header, status_header, path_header, browse_header)
        for column, header in enumerate(external_headers):
            layout.addWidget(header, row, column)
        self._external_grid_widgets.extend(external_headers)
        self._external_tool_headers = external_headers
        row += 1

        self._tool_path_edits.clear()
        self._tool_browse_buttons.clear()
        self._tool_version_labels.clear()
        self._tool_status_labels.clear()
        self._tool_name_labels.clear()

        for tool_name in TOOL_NAMES:
            spec = dict(self.tool_definitions.get(tool_name) or {})
            display_name = str(spec.get("display_name") or tool_name)

            tool_label = QLabel(display_name)
            path_edit = QLineEdit()
            browse_button = QPushButton("Browse...")
            browse_button.clicked.connect(
                lambda _checked=False, name=tool_name: self._browse_tool_path(name)
            )
            version_label = QLabel("N/A")
            version_label.setWordWrap(False)
            status_label = QLabel("not tested")
            status_label.setWordWrap(False)
            path_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

            layout.addWidget(tool_label, row, 0)
            layout.addWidget(version_label, row, 1)
            layout.addWidget(status_label, row, 2)
            layout.addWidget(path_edit, row, 3)
            layout.addWidget(browse_button, row, 4)
            self._external_grid_widgets.extend(
                (tool_label, version_label, status_label, path_edit, browse_button)
            )

            self._tool_path_edits[tool_name] = path_edit
            self._tool_browse_buttons[tool_name] = browse_button
            self._tool_version_labels[tool_name] = version_label
            self._tool_status_labels[tool_name] = status_label
            self._tool_name_labels[tool_name] = tool_label
            row += 1

        rna_section = QLabel("RNAstructure")
        rna_section.setStyleSheet("font-weight: 600;")
        layout.addWidget(rna_section, row, 0, 1, 5)
        row += 1
        summary = QLabel(
            "RNAstructure is managed as an external executable directory. "
            "Set the exe directory and the widget will auto-fill Fold, efn2, and bifold."
        )
        summary.setWordWrap(True)
        layout.addWidget(summary, row, 0, 1, 5)
        row += 1

        logical_tool_id = "rnastructure"
        spec = self.tool_definitions[logical_tool_id]
        allowed_modes = list(spec.get("allowed_modes") or [])
        executables = dict(spec.get("executables") or {})
        if len(allowed_modes) > 1:
            combo = QComboBox()
            for mode in allowed_modes:
                combo.addItem(self._display_mode_text(mode), mode)
            combo.currentIndexChanged.connect(
                lambda _index, tool_id=logical_tool_id: self._update_rna_tool_ui(tool_id)
            )
            layout.addWidget(QLabel("Install Mode"), row, 0)
            layout.addWidget(combo, row, 1, 1, 4)
            self._rna_mode_combos[logical_tool_id] = combo
        else:
            fixed_label = QLabel(self._display_mode_text(allowed_modes[0]))
            layout.addWidget(QLabel("Install Mode"), row, 0)
            layout.addWidget(fixed_label, row, 1, 1, 4)
            self._rna_fixed_mode_labels[logical_tool_id] = fixed_label
        row += 1

        conda_edit = QLineEdit()
        conda_edit.setPlaceholderText("Use legacy Conda env when blank")
        conda_label = QLabel("Conda Environment Name")
        layout.addWidget(conda_label, row, 0)
        layout.addWidget(conda_edit, row, 1, 1, 4)
        self._rna_conda_env_edits[logical_tool_id] = conda_edit
        self._rna_conda_env_labels[logical_tool_id] = conda_label
        row += 1

        executable_dir_edit = QLineEdit()
        executable_dir_browse = QPushButton("Browse...")
        executable_dir_browse.clicked.connect(
            lambda _checked=False, tool_id=logical_tool_id: self._browse_rna_executable_dir(tool_id)
        )
        executable_dir_label = QLabel("Executable Directory")
        layout.addWidget(executable_dir_label, row, 0)
        layout.addWidget(executable_dir_edit, row, 1, 1, 3)
        layout.addWidget(executable_dir_browse, row, 4)
        self._rna_executable_dir_edits[logical_tool_id] = executable_dir_edit
        self._rna_executable_dir_labels[logical_tool_id] = executable_dir_label
        self._rna_executable_dir_browse_buttons[logical_tool_id] = executable_dir_browse
        row += 1

        executable_header = QLabel("Executable")
        version_header = QLabel("Version")
        status_header = QLabel("Status")
        path_header = QLabel("Executable Path")
        browse_header = QLabel("Browse")
        rna_headers = (executable_header, version_header, status_header, path_header, browse_header)
        for column, header in enumerate(rna_headers):
            layout.addWidget(header, row, column)
        self._rna_tool_headers = rna_headers
        row += 1

        self._rna_path_edits[logical_tool_id] = {}
        self._rna_browse_buttons[logical_tool_id] = {}
        self._rna_status_labels[logical_tool_id] = {}
        self._rna_version_labels[logical_tool_id] = {}

        for executable_id, executable_spec in executables.items():
            label = QLabel(str(executable_spec.get("label") or executable_id))
            edit = QLineEdit()
            browse_button = QPushButton("Browse...")
            browse_button.clicked.connect(
                lambda _checked=False, tool_id=logical_tool_id, exe_id=executable_id: self._browse_rna_tool_path(tool_id, exe_id)
            )
            version_label = QLabel("N/A")
            status_label = QLabel("not tested")
            status_label.setWordWrap(False)

            layout.addWidget(label, row, 0)
            layout.addWidget(version_label, row, 1)
            layout.addWidget(status_label, row, 2)
            layout.addWidget(edit, row, 3)
            layout.addWidget(browse_button, row, 4)

            self._rna_path_edits[logical_tool_id][executable_id] = edit
            self._rna_browse_buttons[logical_tool_id][executable_id] = browse_button
            self._rna_status_labels[logical_tool_id][executable_id] = status_label
            self._rna_version_labels[logical_tool_id][executable_id] = version_label
            row += 1

        summary_label = QLabel("Tool summary will appear here.")
        summary_label.setWordWrap(True)
        layout.addWidget(summary_label, row, 0, 1, 5)
        self._rna_mode_summary_labels[logical_tool_id] = summary_label
        return group
    # [P0060b-r5b-4a-rev] end

    def _build_action_row(self) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.status_label = QLabel("External tools UI loaded.")
        self.status_label.setWordWrap(True)

        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self.reload_from_db)

        self.auto_detect_button = QPushButton("Auto Detect")
        self.auto_detect_button.clicked.connect(self.auto_detect_tools)

        self.test_all_button = QPushButton("Test All")
        self.test_all_button.clicked.connect(self.test_all_tools)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self.save_to_db)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_active_operation)

        self.profile_state_label = QLabel("Configuration: SAVED")
        self.validation_state_label = QLabel("Validation: STALE")
        self.last_verified_label = QLabel("Last verified: never")
        state_column = QVBoxLayout()
        state_column.setContentsMargins(0, 0, 0, 0)
        state_column.setSpacing(2)
        state_column.addWidget(self.profile_state_label)
        state_column.addWidget(self.validation_state_label)
        state_column.addWidget(self.last_verified_label)

        layout.addWidget(self.status_label, 1)
        layout.addLayout(state_column, 0)
        layout.addWidget(self.reload_button, 0)
        layout.addWidget(self.auto_detect_button, 0)
        layout.addWidget(self.test_all_button, 0)
        layout.addWidget(self.cancel_button, 0)
        layout.addWidget(self.save_button, 0)
        return container

    def _build_diagnostics_group(self) -> QGroupBox:
        group = QGroupBox("Tool Diagnostics")
        group.setCheckable(True)
        group.setChecked(False)

        outer = QVBoxLayout(group)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)
        body = QWidget(group)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(6)

        selector_row = QHBoxLayout()
        selector_row.setContentsMargins(0, 0, 0, 0)
        selector_row.addWidget(QLabel("Selected tool"), 0)
        self._diagnostic_selector = QComboBox(body)
        for tool_name in TOOL_NAMES:
            self._diagnostic_selector.addItem(tool_name, ("generic", tool_name))
        for executable_id in ("Fold", "efn2", "bifold"):
            self._diagnostic_selector.addItem(
                f"RNAstructure — {executable_id}",
                ("rna", "rnastructure", executable_id),
            )
        self._diagnostic_selector.currentIndexChanged.connect(self._refresh_diagnostics)
        selector_row.addWidget(self._diagnostic_selector, 1)
        copy_button = QPushButton("Copy Diagnostics", body)
        copy_button.clicked.connect(self._copy_diagnostics)
        selector_row.addWidget(copy_button, 0)
        body_layout.addLayout(selector_row)

        self._diagnostic_text = QTextEdit(body)
        self._diagnostic_text.setReadOnly(True)
        self._diagnostic_text.setMinimumHeight(120)
        body_layout.addWidget(self._diagnostic_text, 1)
        outer.addWidget(body)
        body.setVisible(False)
        group.toggled.connect(body.setVisible)
        group.toggled.connect(lambda _checked: self._refresh_diagnostics())
        self._diagnostics_body = body
        self._diagnostics_group = group
        return group

    def _wrap_layout(self, layout: QHBoxLayout) -> QWidget:
        wrapper = QWidget()
        wrapper.setLayout(layout)
        return wrapper

    def _browse_conda_executable(self) -> None:
        current = self.conda_executable_edit.text().strip() or str(resolve_user_path("~"))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Conda Executable",
            current,
        )
        if path:
            self.conda_executable_edit.setText(path)

    def _browse_tool_path(self, tool_name: str) -> None:
        current = self._tool_path_edits[tool_name].text().strip() or str(resolve_user_path("~"))
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select executable for {tool_name}",
            current,
        )
        if path:
            self._tool_path_edits[tool_name].setText(path)

    # [P0060b-r5b-4a-rev] begin
    def _browse_rna_executable_dir(self, logical_tool_id: str) -> None:
        current = self._rna_executable_dir_edits[logical_tool_id].text().strip() or str(resolve_user_path("~"))
        path = QFileDialog.getExistingDirectory(
            self,
            f"Select executable directory for {logical_tool_id}",
            current,
        )
        if path:
            self._rna_executable_dir_edits[logical_tool_id].setText(path)
            self._apply_rna_auto_resolution(logical_tool_id)

    def _browse_rna_tool_path(self, logical_tool_id: str, executable_id: str) -> None:
        current = self._rna_path_edits[logical_tool_id][executable_id].text().strip() or str(resolve_user_path("~"))
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select executable for {logical_tool_id}:{executable_id}",
            current,
        )
        if path:
            self._rna_path_edits[logical_tool_id][executable_id].setText(path)

    def _display_mode_text(self, mode: str) -> str:
        if mode == "conda_env":
            return "Conda Environment"
        if mode == "explicit_paths":
            return "External Tool Paths"
        if mode == "external_path":
            return "External Tool Paths"
        return mode

    def _current_rna_mode(self, logical_tool_id: str) -> str:
        combo = self._rna_mode_combos.get(logical_tool_id)
        if combo is not None:
            mode = str(combo.currentData())
            return "external_path" if mode == "explicit_paths" else mode
        spec = self.tool_definitions[logical_tool_id]
        allowed_modes = list(spec.get("allowed_modes") or [])
        mode = str(allowed_modes[0])
        return "external_path" if mode == "explicit_paths" else mode

    def _apply_rna_auto_resolution(self, logical_tool_id: str) -> None:
        if logical_tool_id == "rnastructure":
            executable_dir = self._rna_executable_dir_edits[logical_tool_id].text().strip()
            resolved = resolve_rnastructure_dir_paths(executable_dir)
            for executable_id, edit in self._rna_path_edits[logical_tool_id].items():
                executable_name = str(self.tool_definitions[logical_tool_id]["executables"][executable_id].get("executable_name") or executable_id)
                resolved_path = str(resolved.get(executable_name) or "")
                if resolved_path:
                    edit.setText(resolved_path)

    def _update_rna_tool_ui(self, logical_tool_id: str) -> None:
        mode = self._current_rna_mode(logical_tool_id)
        explicit_enabled = mode == "external_path"

        conda_edit = self._rna_conda_env_edits[logical_tool_id]
        conda_label = self._rna_conda_env_labels[logical_tool_id]
        conda_label.setVisible(False)
        conda_edit.setVisible(False)
        conda_edit.setEnabled(False)
        executable_dir_edit = self._rna_executable_dir_edits[logical_tool_id]
        executable_dir_label = self._rna_executable_dir_labels[logical_tool_id]
        executable_dir_browse = self._rna_executable_dir_browse_buttons[logical_tool_id]
        executable_dir_label.setVisible(True)
        executable_dir_edit.setVisible(True)
        executable_dir_edit.setEnabled(True)
        executable_dir_browse.setVisible(True)
        executable_dir_browse.setEnabled(True)
        self._apply_rna_auto_resolution(logical_tool_id)

        ok_count = 0
        total = len(self._rna_path_edits[logical_tool_id])
        for executable_id in self._rna_path_edits[logical_tool_id]:
            edit = self._rna_path_edits[logical_tool_id][executable_id]
            browse = self._rna_browse_buttons[logical_tool_id][executable_id]
            edit.setEnabled(explicit_enabled)
            browse.setEnabled(explicit_enabled)
            result = self._rna_last_results.get(logical_tool_id, {}).get(executable_id, {})
            if str(result.get("status") or "") == "success":
                ok_count += 1

        summary_label = self._rna_mode_summary_labels[logical_tool_id]
        executable_dir = executable_dir_edit.text().strip() or "(directory not set)"
        summary_label.setText(
            f"{self.tool_definitions[logical_tool_id]['display_name']}: External path mode. Dir: {executable_dir}. "
            f"Valid executables: {ok_count}/{total}."
        )
    # [P0060b-r5b-4a-rev] end

    @staticmethod
    def _concise_version(raw_version: str) -> str:
        text = str(raw_version or "").strip()
        if not text:
            return "—"
        match = re.search(r"\d+(?:\.\d+){1,3}(?:\+)?", text)
        return match.group(0) if match else "Detected"

    @staticmethod
    def _concise_status(raw_status: str) -> str:
        status = str(raw_status or "").strip().lower()
        if status in {"success", "ok"}:
            return "Ready"
        if status == "detected":
            return "Detected"
        if status == "detecting":
            return "Detecting"
        if status in {"missing", "not configured"}:
            return "Not configured"
        if status in {"", "not tested", "untested"}:
            return "Not tested"
        return "Failed"

    @staticmethod
    def _validation_command(message: str) -> str:
        text = str(message or "").strip()
        marker = "probe="
        if marker in text:
            command = text.split(marker, 1)[1].split(" ; rc=", 1)[0].strip()
            return command or "<not recorded>"
        return "<not recorded>"

    def _diagnostic_payload(self) -> dict[str, str]:
        if not hasattr(self, "_diagnostic_selector"):
            return {}
        data = self._diagnostic_selector.currentData()
        # PyQt may round-trip compound userData through QVariant as a list.
        if not isinstance(data, (tuple, list)) or not data:
            return {}
        if data[0] == "generic" and len(data) == 2:
            tool_name = str(data[1])
            result = dict(self._tool_last_results.get(tool_name) or {})
            path = str(result.get("resolved_path") or "").strip()
            if not path and tool_name in self._tool_path_edits:
                path = self._tool_path_edits[tool_name].text().strip()
            return {
                "tool": tool_name,
                "path": path or "<not configured>",
                "version": str(result.get("version") or "") or "<not recorded>",
                "status": str(result.get("status") or "not tested"),
                "command": self._validation_command(str(result.get("message") or "")),
                "result": str(result.get("message") or "") or "<not tested>",
            }
        if data[0] == "rna" and len(data) == 3:
            logical_tool_id = str(data[1])
            executable_id = str(data[2])
            result = dict(self._rna_last_results.get(logical_tool_id, {}).get(executable_id) or {})
            edit = self._rna_path_edits.get(logical_tool_id, {}).get(executable_id)
            path = edit.text().strip() if edit is not None else ""
            return {
                "tool": f"{logical_tool_id}:{executable_id}",
                "path": path or "<not configured>",
                "version": str(result.get("version") or "") or "<not recorded>",
                "status": str(result.get("status") or "not tested"),
                "command": self._validation_command(str(result.get("message") or "")),
                "result": str(result.get("message") or "") or "<not tested>",
            }
        return {}

    def _refresh_diagnostics(self) -> None:
        if not hasattr(self, "_diagnostic_text"):
            return
        payload = self._diagnostic_payload()
        lines = [
            f"Tool: {payload.get('tool', '<none>')}",
            f"Full executable path: {payload.get('path', '<not configured>')}",
            f"Full version string: {payload.get('version', '<not recorded>')}",
            f"Validation status: {payload.get('status', 'not tested')}",
            f"Validation command: {payload.get('command', '<not recorded>')}",
            f"Validation result: {payload.get('result', '<not tested>')}",
        ]
        self._diagnostic_text.setPlainText("\n".join(lines))

    def _copy_diagnostics(self) -> None:
        self._refresh_diagnostics()
        QApplication.clipboard().setText(self._diagnostic_text.toPlainText())

    def _set_label_state(self, label: QLabel, status: str, primary_text: str, *, is_path: bool = False) -> None:
        display = primary_text.strip() if primary_text.strip() else "N/A"
        label.setText(display)
        if is_path:
            label.setToolTip(display)
        else:
            label.setToolTip(primary_text.strip())

        normalized = status.strip().lower()
        if normalized in {"success", "ok"}:
            color = "#1b7f3b"
        elif normalized in {"warning", "detected", "detecting"}:
            color = "#8a6d1d"
        elif normalized in {"not tested", "", "untested"}:
            color = "#666666"
        else:
            color = "#aa2e25"
        label.setStyleSheet(f"color: {color};")

    def _update_tool_result_widgets(
        self,
        tool_name: str,
        *,
        status: str,
        version: str,
        message: str,
        resolved_path: str,
    ) -> None:
        self._set_label_state(
            self._tool_version_labels[tool_name],
            status,
            self._concise_version(version),
        )
        self._tool_version_labels[tool_name].setToolTip(version.strip())
        status_text = self._concise_status(status)
        self._set_label_state(
            self._tool_status_labels[tool_name],
            status,
            status_text,
        )
        self._tool_status_labels[tool_name].setToolTip(message.strip() or status.strip())
        self._set_label_state(
            self._conda_version_labels[tool_name],
            status,
            self._concise_version(version),
        )
        self._conda_version_labels[tool_name].setToolTip(version.strip())
        conda_status_text = self._concise_status(status)
        self._set_label_state(
            self._conda_status_labels[tool_name],
            status,
            conda_status_text,
        )
        self._conda_status_labels[tool_name].setToolTip(message.strip() or status.strip())
        self._set_label_state(
            self._conda_resolved_path_labels[tool_name],
            status,
            resolved_path,
            is_path=True,
        )
        self._refresh_diagnostics()

    # [P0060b-r5b-4a-rev] begin
    def _update_rna_result_widgets(
        self,
        logical_tool_id: str,
        executable_id: str,
        *,
        status: str,
        version: str,
        message: str,
    ) -> None:
        status_text = self._concise_status(status)
        self._set_label_state(
            self._rna_version_labels[logical_tool_id][executable_id],
            status,
            self._concise_version(version),
        )
        self._rna_version_labels[logical_tool_id][executable_id].setToolTip(version.strip())
        self._set_label_state(
            self._rna_status_labels[logical_tool_id][executable_id],
            status,
            status_text,
        )
        self._rna_status_labels[logical_tool_id][executable_id].setToolTip(
            message.strip() or status.strip()
        )
        self._refresh_diagnostics()
    # [P0060b-r5b-4a-rev] end

    def _get_viennarna_tool_config(self) -> dict:
        return dict(get_external_tool_configs(self._resolve_asset_db_path()).get("viennarna") or {})

    def _get_viennarna_config_from_forms(self, environment: dict | None = None) -> dict:
        environment = dict(environment or self._collect_environment_form())
        return {
            "tool_id": "viennarna",
            "install_mode": self.current_resolution_mode(),
            "conda_env_name": environment.get("conda_env_name", ""),
            "executable_paths": {
                executable_id: self._tool_path_edits[executable_id].text().strip()
                for executable_id in VIENNA_EXECUTABLE_IDS
            },
        }

    def _reload_viennarna_into_tool_rows(
        self,
        *,
        tool_configs: dict[str, dict],
        resolution_mode: str,
    ) -> None:
        config = dict(tool_configs.get("viennarna") or {})
        executable_map = dict(config.get("executables") or {})
        for executable_id in VIENNA_EXECUTABLE_IDS:
            executable_info = dict(executable_map.get(executable_id) or {})
            explicit_path = str(executable_info.get("executable_path", "") or "")
            status_text = str(executable_info.get("last_test_status", "") or "not tested")
            version_text = str(executable_info.get("detected_version", "") or "")
            message_text = str(executable_info.get("last_test_message", "") or "")
            resolved_path = explicit_path if resolution_mode == "external_path" else ""
            self._tool_path_edits[executable_id].setText(explicit_path)
            self._tool_last_results[executable_id] = {
                "status": status_text,
                "version": version_text,
                "message": message_text,
                "resolved_path": resolved_path,
            }
            self._update_tool_result_widgets(
                executable_id,
                status=status_text,
                version=version_text,
                message=message_text,
                resolved_path=resolved_path,
            )

    def _persist_viennarna_config(
        self,
        db_path: Path,
        environment: dict,
        selected_results: dict[str, dict] | None = None,
    ) -> None:
        source_results = self._tool_last_results if selected_results is None else selected_results
        results = {
            executable_id: dict(source_results.get(executable_id) or {})
            for executable_id in VIENNA_EXECUTABLE_IDS
        }
        set_rna_tool_config(
            db_path,
            tool_id="viennarna",
            install_mode=self.current_resolution_mode(),
            conda_env_name=str(environment.get("conda_env_name", "") or ""),
            executable_paths={
                executable_id: self._tool_path_edits[executable_id].text().strip()
                for executable_id in VIENNA_EXECUTABLE_IDS
            },
            detected_versions={
                executable_id: str(results[executable_id].get("version", "") or "")
                for executable_id in VIENNA_EXECUTABLE_IDS
            },
            last_test_statuses={
                executable_id: str(results[executable_id].get("status", "") or "")
                for executable_id in VIENNA_EXECUTABLE_IDS
            },
            last_test_messages={
                executable_id: str(results[executable_id].get("message", "") or "")
                for executable_id in VIENNA_EXECUTABLE_IDS
            },
        )

    def _update_mode_ui(self) -> None:
        resolution_mode = self.current_resolution_mode()
        explicit_enabled = resolution_mode == "external_path"

        self.mode_stack.setCurrentIndex(1 if explicit_enabled else 0)
        for widget in self._external_grid_widgets:
            widget.setVisible(explicit_enabled)
        current_page = self.mode_stack.currentWidget()
        if explicit_enabled:
            # Explicit-path rows live in the shared executable grid.  Collapse
            # the intentionally empty stack page instead of reserving the
            # hidden Conda table's size hint above that grid.
            self.mode_stack.setMinimumHeight(0)
            self.mode_stack.setMaximumHeight(0)
        elif current_page is not None:
            self.mode_stack.setMinimumHeight(max(0, current_page.minimumSizeHint().height()))
            self.mode_stack.setMaximumHeight(16777215)
        self.conda_executable_edit.setEnabled(not explicit_enabled)
        self.conda_browse_button.setEnabled(not explicit_enabled)
        self.conda_env_name_edit.setEnabled(not explicit_enabled)
        self.env_python_path_edit.setEnabled(not explicit_enabled)
        self.auto_detect_button.setEnabled(not self._detection_busy)

        results_match_mode = self._tool_results_mode == resolution_mode
        ok_count = 0
        for tool_name in TOOL_NAMES:
            result = self._tool_last_results.get(tool_name, {})
            if results_match_mode and str(result.get("status", "")) in {"ok", "success"}:
                ok_count += 1
            if results_match_mode:
                self._update_tool_result_widgets(
                    tool_name,
                    status=str(result.get("status", "") or "not tested"),
                    version=str(result.get("version", "") or ""),
                    message=str(result.get("message", "") or ""),
                    resolved_path=str(result.get("resolved_path", "") or ""),
                )
            elif explicit_enabled:
                self._set_label_state(self._tool_version_labels[tool_name], "not tested", "N/A")
                self._set_label_state(
                    self._tool_status_labels[tool_name], "not tested", "not tested for this mode"
                )
            else:
                self._set_label_state(self._conda_resolved_path_labels[tool_name], "not tested", "N/A", is_path=True)
                self._set_label_state(self._conda_version_labels[tool_name], "not tested", "N/A")
                self._set_label_state(
                    self._conda_status_labels[tool_name], "not tested", "not tested for this mode"
                )

        evidence_note = "" if results_match_mode else " Not tested for this mode."

        if explicit_enabled:
            self.mode_summary_label.setText(
                f"External tool path mode. Valid tools: {ok_count}/{len(TOOL_NAMES)}.{evidence_note} "
                "Edit executable paths directly, then run Test All."
            )
            self.status_label.setText(
                "External tool path mode selected. Configure tool paths, then run Test All."
            )
        else:
            env_name = self.conda_env_name_edit.text().strip() or "(env name not set)"
            self.mode_summary_label.setText(
                f"Conda mode. Env: {env_name}. Valid tools: {ok_count}/{len(TOOL_NAMES)}.{evidence_note} "
                "Resolved paths below are read-only outputs from the selected environment."
            )
            self.status_label.setText(
                "Conda environment mode selected. Configure Conda path and env name, then run Auto Detect or Test All."
            )

        for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
            self._update_rna_tool_ui(logical_tool_id)

    def _wire_profile_state_signals(self) -> None:
        self.resolution_mode_combo.currentIndexChanged.connect(self._on_form_modified)
        for edit in self.findChildren(QLineEdit):
            edit.textChanged.connect(self._on_form_modified)
        for combo in self._rna_mode_combos.values():
            combo.currentIndexChanged.connect(self._on_form_modified)

    def _on_form_modified(self, *_args) -> None:
        if self._loading_profile or not hasattr(self, "_saved_form_snapshot"):
            return
        current = self._current_form_snapshot()
        if current == self._saved_form_snapshot:
            self._profile_state = "SAVED"
        else:
            self._profile_state = "MODIFIED"
        current_fingerprint = configuration_fingerprint(*current)
        verified_fingerprint = str(
            (self._loaded_profile or {}).get("verified_fingerprint")
            or ((self._loaded_profile or {}).get("validation") or {}).get("verified_fingerprint")
            or ""
        )
        if self._detection_busy:
            self._refresh_profile_state_labels()
            return
        if getattr(self, "_results_fingerprint", "") == current_fingerprint:
            if self._results_origin == "test":
                ready = bool(self._tool_last_results) and all(
                    str(result.get("status") or "") in {"success", "ok"}
                    for result in self._tool_last_results.values()
                )
                self._validation_state = "VERIFIED_CURRENT" if ready else "FAILED"
            else:
                self._validation_state = self._detection_state
        elif verified_fingerprint and verified_fingerprint == current_fingerprint:
            self._validation_state = "LAST_VERIFIED"
        elif verified_fingerprint:
            self._validation_state = "STALE"
        else:
            self._validation_state = "STALE"
        self._refresh_profile_state_labels()

    def _refresh_profile_state_labels(self) -> None:
        self.profile_state_label.setText(f"Configuration: {self._profile_state}")
        self.validation_state_label.setText(f"Validation: {self._validation_state}")
        verified = str(
            (self._loaded_profile or {}).get("last_verified_at")
            or ((self._loaded_profile or {}).get("validation") or {}).get("last_verified_at")
            or ""
        )
        self.last_verified_label.setText(f"Last verified: {verified or 'never'}")

    def current_resolution_mode(self) -> str:
        return str(self.resolution_mode_combo.currentData())

    def _resolve_asset_db_path(self) -> Path:
        top_level = self.window()
        runtime_context = getattr(top_level, "runtime_context", None)
        if runtime_context is not None:
            asset_db_path = getattr(runtime_context, "asset_db_path", None)
            if asset_db_path:
                return Path(asset_db_path).expanduser().resolve()

        return default_asset_store_dir() / "app_assets.sqlite3"

    def _collect_environment_form(self) -> dict:
        return {
            "config_name": "default",
            "resolution_mode": self.current_resolution_mode(),
            "conda_executable_path": self.conda_executable_edit.text().strip(),
            "conda_env_name": self.conda_env_name_edit.text().strip(),
            "env_python_path": self.env_python_path_edit.text().strip(),
            # Retained only for legacy schema compatibility. It is never acted on.
            "auto_detect_on_startup": 0,
        }

    def _collect_tool_forms(self) -> dict:
        result = {}
        for tool_name in TOOL_NAMES:
            result[tool_name] = {
                "tool_name": tool_name,
                "executable_path": self._tool_path_edits[tool_name].text().strip(),
                "resolution_mode": self.current_resolution_mode(),
                "is_enabled": 1,
            }
        return result

    # [P0060b-r5b-4a-rev] begin
    def _collect_rna_tool_forms(self) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
            executable_paths = {
                executable_id: edit.text().strip()
                for executable_id, edit in self._rna_path_edits[logical_tool_id].items()
            }
            if logical_tool_id == "rnastructure":
                executable_paths["__executable_dir__"] = self._rna_executable_dir_edits[logical_tool_id].text().strip()
            result[logical_tool_id] = {
                "tool_id": logical_tool_id,
                "install_mode": self._current_rna_mode(logical_tool_id),
                "conda_env_name": self._rna_conda_env_edits[logical_tool_id].text().strip(),
                "executable_paths": executable_paths,
            }
        return result
    # [P0060b-r5b-4a-rev] end

    def reload_from_db(self) -> None:
        if self._detection_busy:
            self.cancel_active_operation()
        self._loading_profile = True
        db_path = self._resolve_asset_db_path()
        environment = get_environment_config(db_path)
        tool_configs = get_external_tool_configs(db_path)
        profile = get_external_tool_profile(db_path)
        self._loaded_profile = profile
        profile_configuration = dict((profile or {}).get("configuration") or {})
        if profile_configuration:
            for key in (
                "resolution_mode",
                "conda_executable_path",
                "conda_env_name",
                "env_python_path",
            ):
                environment[key] = profile_configuration.get(key, environment.get(key, ""))
        profile_tool_forms = dict(profile_configuration.get("tools") or {})
        profile_rna_forms = dict(profile_configuration.get("rna_tools") or {})
        persisted_results = dict((profile or {}).get("resolved_tools") or {})
        persisted_rna_results = dict((profile or {}).get("resolved_rna_tools") or {})
        self._environment_prefix = str((profile or {}).get("environment_prefix") or "")

        resolution_mode = str(environment.get("resolution_mode", "conda_env"))
        combo_index = self.resolution_mode_combo.findData(resolution_mode)
        if combo_index >= 0:
            self.resolution_mode_combo.setCurrentIndex(combo_index)

        self.conda_executable_edit.setText(str(environment.get("conda_executable_path", "") or ""))
        self.conda_env_name_edit.setText(str(environment.get("conda_env_name", "") or ""))
        self.env_python_path_edit.setText(str(environment.get("env_python_path", "") or ""))

        self._tool_last_results.clear()
        for tool_name in TOOL_NAMES:
            if tool_name in VIENNA_EXECUTABLE_IDS:
                continue
            config = tool_configs.get(tool_name, {})
            executable_map = dict(config.get("executables") or {})
            executable_info = executable_map.get(tool_name, {})
            explicit_path = str(
                (profile_tool_forms.get(tool_name) or {}).get("executable_path")
                or executable_info.get("executable_path", "")
                or ""
            )
            saved_result = dict(persisted_results.get(tool_name) or {})
            status_text = str(saved_result.get("status") or executable_info.get("last_test_status") or "not tested")
            version_text = str(saved_result.get("version") or executable_info.get("detected_version") or "")
            message_text = str(saved_result.get("message") or executable_info.get("last_test_message") or "")
            resolved_path = str(saved_result.get("resolved_path") or (explicit_path if resolution_mode == "external_path" else ""))
            self._tool_path_edits[tool_name].setText(explicit_path)
            restored_result = dict(saved_result)
            restored_result.update({
                "status": status_text,
                "version": version_text,
                "message": message_text,
                "resolved_path": resolved_path,
            })
            self._tool_last_results[tool_name] = restored_result
            self._update_tool_result_widgets(
                tool_name,
                status=status_text,
                version=version_text,
                message=message_text,
                resolved_path=resolved_path,
            )

        self._reload_viennarna_into_tool_rows(
            tool_configs=tool_configs,
            resolution_mode=resolution_mode,
        )
        for executable_id in VIENNA_EXECUTABLE_IDS:
            profile_path = str(
                (profile_tool_forms.get(executable_id) or {}).get("executable_path") or ""
            )
            if profile_path:
                self._tool_path_edits[executable_id].setText(profile_path)
            saved_result = dict(persisted_results.get(executable_id) or {})
            if saved_result:
                self._tool_last_results[executable_id] = saved_result
                self._update_tool_result_widgets(
                    executable_id,
                    status=str(saved_result.get("status") or "not tested"),
                    version=str(saved_result.get("version") or ""),
                    message=str(saved_result.get("message") or ""),
                    resolved_path=str(saved_result.get("resolved_path") or ""),
                )
        self._tool_results_mode = resolution_mode

        self._rna_last_results.clear()
        for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
            config = tool_configs.get(logical_tool_id, {})
            profile_rna = dict(profile_rna_forms.get(logical_tool_id) or {})
            mode = str(profile_rna.get("install_mode") or config.get("install_mode") or "")
            combo = self._rna_mode_combos.get(logical_tool_id)
            if combo is not None:
                combo_index = combo.findData(mode)
                if combo_index >= 0:
                    combo.setCurrentIndex(combo_index)
            self._rna_conda_env_edits[logical_tool_id].setText(
                str(profile_rna.get("conda_env_name") or config.get("conda_env_name") or "")
            )
            if logical_tool_id in self._rna_executable_dir_edits:
                profile_paths = dict(profile_rna.get("executable_paths") or {})
                self._rna_executable_dir_edits[logical_tool_id].setText(
                    str(profile_paths.get("__executable_dir__") or config.get("executable_dir") or "")
                )
            self._rna_last_results[logical_tool_id] = {}
            for executable_id, executable_info in dict(config.get("executables") or {}).items():
                profile_paths = dict(profile_rna.get("executable_paths") or {})
                explicit_path = str(profile_paths.get(executable_id) or executable_info.get("executable_path") or "")
                saved_result = dict((persisted_rna_results.get(logical_tool_id) or {}).get(executable_id) or {})
                status_text = str(saved_result.get("status") or executable_info.get("last_test_status") or "not tested")
                version_text = str(saved_result.get("version") or executable_info.get("detected_version") or "")
                message_text = str(saved_result.get("message") or executable_info.get("last_test_message") or "")
                self._rna_path_edits[logical_tool_id][executable_id].setText(explicit_path)
                restored_result = dict(saved_result)
                restored_result.update({
                    "status": status_text,
                    "version": version_text,
                    "message": message_text,
                    "resolved_path": str(saved_result.get("resolved_path") or explicit_path),
                })
                self._rna_last_results[logical_tool_id][executable_id] = restored_result
                self._update_rna_result_widgets(
                    logical_tool_id,
                    executable_id,
                    status=status_text,
                    version=version_text,
                    message=message_text,
                )

        self._update_mode_ui()
        # Bind saved test evidence to the exact form that was loaded/tested.
        self._saved_form_snapshot = (
            self._collect_environment_form(), self._collect_tool_forms(), self._collect_rna_tool_forms()
        )
        self._results_form_snapshot = self._saved_form_snapshot
        self._results_origin = "persisted"
        self._detection_state = "NOT_TESTED"
        self._profile_state = "SAVED"
        verified_fingerprint = str((profile or {}).get("verified_fingerprint") or "")
        current_fingerprint = configuration_fingerprint(*self._saved_form_snapshot)
        self._validation_state = (
            "LAST_VERIFIED" if verified_fingerprint == current_fingerprint else "STALE"
        )
        self._loading_profile = False
        self._refresh_profile_state_labels()
        if profile:
            self.status_label.setText(
                f"Loaded saved external-tool profile without running Conda or version checks: {db_path}"
            )
        else:
            self.status_label.setText(
                f"Loaded compatible legacy settings without migration or startup detection: {db_path}"
            )

    def save_to_db(self) -> None:
        db_path = self._resolve_asset_db_path()
        environment = self._collect_environment_form()
        tool_forms = self._collect_tool_forms()
        rna_forms = self._collect_rna_tool_forms()
        form_snapshot = (environment, tool_forms, rna_forms)
        fingerprint = configuration_fingerprint(*form_snapshot)
        results_match = getattr(self, "_results_fingerprint", "") == fingerprint
        loaded_validation = dict((self._loaded_profile or {}).get("validation") or {})
        loaded_fingerprint = str((self._loaded_profile or {}).get("configuration_fingerprint") or "")
        loaded_profile_is_verified = (
            loaded_fingerprint == fingerprint
            and str(loaded_validation.get("verified_fingerprint") or "") == fingerprint
        )
        current_results_are_verified = (
            results_match
            and self._results_origin == "test"
            and self._validation_state == "VERIFIED_CURRENT"
        )
        validation = loaded_validation if loaded_profile_is_verified else {}
        if current_results_are_verified:
            validation = dict(getattr(self, "_pending_validation", {}) or {})

        # Detection and failed validation are deliberately memory-only evidence.
        # Saving an unchanged form must never replace a previously verified path
        # set while retaining its verified fingerprint.
        if current_results_are_verified:
            generic_results = dict(self._tool_last_results)
            rna_results = dict(self._rna_last_results)
        elif loaded_profile_is_verified:
            generic_results = dict((self._loaded_profile or {}).get("resolved_tools") or {})
            rna_results = dict((self._loaded_profile or {}).get("resolved_rna_tools") or {})
        else:
            generic_results = dict(self._tool_last_results) if results_match else {}
            rna_results = dict(self._rna_last_results) if results_match else {}
            validation = {}

        all_generic_ready = bool(generic_results) and all(
            str(result.get("status") or "") in {"success", "ok"}
            for result in generic_results.values()
        )
        last_status = "success" if validation.get("verified_fingerprint") == fingerprint and all_generic_ready else ""
        generic_passed = sum(
            1 for result in generic_results.values()
            if str(result.get("status") or "") in {"success", "ok"}
        )
        flat_rna_results = [
            result for logical_results in rna_results.values() for result in logical_results.values()
        ]
        rna_passed = sum(
            1 for result in flat_rna_results
            if str(result.get("status") or "") in {"success", "ok"}
        )
        last_message = (
            f"External tools: {generic_passed}/{len(generic_results)} passed. | "
            f"RNAstructure: {rna_passed}/{len(flat_rna_results)} passed; "
            f"{len(flat_rna_results) - rna_passed} failed. | "
            + (
                "Saved profile has current successful bounded validation evidence."
                if last_status == "success"
                else "Saved profile requires validation for the current configuration fingerprint."
            )
        )
        flat_results = dict(generic_results)
        for logical_name, logical_results in rna_results.items():
            for executable_name, result in logical_results.items():
                flat_results[f"{logical_name}:{executable_name}"] = result

        set_environment_config(
            db_path,
            config_name="default",
            resolution_mode=environment["resolution_mode"],
            conda_executable_path=environment["conda_executable_path"],
            conda_env_name=environment["conda_env_name"],
            env_python_path=environment["env_python_path"],
            auto_detect_on_startup=environment["auto_detect_on_startup"],
            last_test_status=last_status,
            last_test_message=last_message,
            last_detected_tools_json=json.dumps(flat_results, ensure_ascii=False, sort_keys=True),
        )

        for tool_name, tool_form in tool_forms.items():
            if tool_name in VIENNA_EXECUTABLE_IDS:
                continue
            result = generic_results.get(tool_name, {})
            set_external_tool_config(
                db_path,
                tool_name=tool_name,
                executable_path=tool_form["executable_path"],
                resolution_mode=tool_form["resolution_mode"],
                is_enabled=tool_form["is_enabled"],
                detected_version=str(result.get("version", "") or ""),
                last_test_status=str(result.get("status", "") or ""),
                last_test_message=str(result.get("message", "") or ""),
            )

        self._persist_viennarna_config(db_path, environment, generic_results)
        for logical_tool_id, tool_form in rna_forms.items():
            results = rna_results.get(logical_tool_id, {})
            set_rna_tool_config(
                db_path,
                tool_id=logical_tool_id,
                install_mode=tool_form["install_mode"],
                conda_env_name=tool_form["conda_env_name"],
                executable_paths=tool_form["executable_paths"],
                detected_versions={
                    executable_id: str(result.get("version") or "")
                    for executable_id, result in results.items()
                },
                last_test_statuses={
                    executable_id: str(result.get("status") or "")
                    for executable_id, result in results.items()
                },
                last_test_messages={
                    executable_id: str(result.get("message") or "")
                    for executable_id, result in results.items()
                },
            )

        profile = build_profile(
            config_name="default",
            environment=environment,
            tool_forms=tool_forms,
            rna_forms=rna_forms,
            resolved_tools=generic_results,
            resolved_rna_tools=rna_results,
            validation=validation,
            environment_prefix=self._environment_prefix,
        )
        save_external_tool_profile(db_path, profile)

        self.reload_from_db()
        self.status_label.setText(
            "External-tool profile saved explicitly. No detection or validation was run during Save."
        )


    def _flatten_rna_results(self, rna_results: dict[str, dict]) -> dict[str, object]:
        flat: dict[str, object] = {}
        for logical_tool_id, logical_results in rna_results.items():
            for executable_id, result in logical_results.items():
                flat[f"{logical_tool_id}:{executable_id}"] = result
        return flat

    def _summarize_status_block(self, results: dict[str, object], *, label: str) -> str:
        total = len(results)
        passed = sum(1 for result in results.values() if getattr(result, "available", False))
        failed = total - passed
        if total == 0:
            return f"{label}: 0/0 checked."
        if failed == 0:
            return f"{label}: {passed}/{total} passed."
        return f"{label}: {passed}/{total} passed; {failed} failed."

    def _summarize_detection_block(self, results: dict[str, object], *, label: str) -> str:
        total = len(results)
        detected = sum(1 for result in results.values() if getattr(result, "available", False))
        missing = total - detected
        if total == 0:
            return f"{label}: 0/0 checked."
        if missing == 0:
            return f"{label}: {detected}/{total} detected."
        return f"{label}: {detected}/{total} detected; {missing} not detected."

    def _current_form_snapshot(self) -> tuple[dict, dict, dict]:
        return (
            self._collect_environment_form(),
            self._collect_tool_forms(),
            self._collect_rna_tool_forms(),
        )

    @staticmethod
    def _validation_identity(form_snapshot: tuple[dict, dict, dict]) -> tuple[dict, dict, dict]:
        """Return the fields that determine whether prior tool tests remain valid."""
        environment, tool_forms, rna_forms = form_snapshot
        validation_environment = dict(environment)
        validation_environment.pop("auto_detect_on_startup", None)
        return validation_environment, tool_forms, rna_forms

    def _set_detection_busy(self, busy: bool) -> None:
        self._detection_busy = bool(busy)
        self.auto_detect_button.setEnabled(not busy)
        self.test_all_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        self.reload_button.setEnabled(not busy)
        self.resolution_mode_combo.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if busy:
            self._detection_state = "DETECTING"
        self._refresh_profile_state_labels()

    @staticmethod
    def _state_for_results(results: dict[str, object]) -> str:
        total = len(results)
        available = sum(1 for result in results.values() if getattr(result, "available", False))
        if total and available == total:
            return "READY"
        if available:
            return "PARTIAL"
        return "FAILED"

    def _apply_generic_results(self, results: dict[str, object], *, mode: str) -> None:
        self._tool_last_results.clear()
        self._tool_results_mode = mode
        for tool_name in TOOL_NAMES:
            result = results[tool_name]
            self._tool_last_results[tool_name] = {
                "status": result.status,
                "version": result.version,
                "message": result.message,
                "resolved_path": result.resolved_path,
            }
            self._update_tool_result_widgets(
                tool_name,
                status=result.status,
                version=result.version,
                message=result.message,
                resolved_path=result.resolved_path,
            )

    def _apply_rna_results(self, rna_results: dict[str, dict]) -> None:
        self._rna_last_results.clear()
        for logical_tool_id, logical_results in rna_results.items():
            self._rna_last_results[logical_tool_id] = {}
            for executable_id, result in logical_results.items():
                self._rna_last_results[logical_tool_id][executable_id] = {
                    "status": result.status,
                    "version": result.version,
                    "message": result.message,
                    "resolved_path": result.resolved_path,
                }
                self._update_rna_result_widgets(
                    logical_tool_id,
                    executable_id,
                    status=result.status,
                    version=result.version,
                    message=result.message,
                )
            # The mode summary derives its validated count from
            # ``_rna_last_results``. Refresh it after the complete result set
            # has been applied so the native UI cannot show Ready rows beside
            # a stale 0/N aggregate.
            self._update_rna_tool_ui(logical_tool_id)

    @staticmethod
    def _result_from_payload(payload: dict) -> ToolTestResult:
        return ToolTestResult(
            tool_name=str(payload.get("tool_name") or ""),
            available=bool(payload.get("available")),
            resolved_path=str(payload.get("resolved_path") or ""),
            version=str(payload.get("version") or ""),
            status=str(payload.get("status") or "failed"),
            message=str(payload.get("message") or ""),
        )

    def _start_async_operation(self, operation_type: str) -> None:
        if self._detection_busy or self._closing:
            return
        if "rnastructure" in RNA_LOGICAL_TOOL_NAMES:
            self._apply_rna_auto_resolution("rnastructure")
            self._update_rna_tool_ui("rnastructure")
        snapshot = self._current_form_snapshot()
        fingerprint = configuration_fingerprint(*snapshot)
        request_id = uuid.uuid4().hex
        started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        snapshot_json = json.dumps(
            {
                "environment": snapshot[0],
                "tool_forms": snapshot[1],
                "rna_forms": snapshot[2],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        request = {
            "request_id": request_id,
            "session_id": self._session_id,
            "operation_type": operation_type,
            "configuration_fingerprint": fingerprint,
            "started_at": started_at,
            "snapshot": snapshot,
        }
        thread = QThread(self)
        worker = ExternalToolWorker(
            request_id=request_id,
            session_id=self._session_id,
            operation_type=operation_type,
            fingerprint=fingerprint,
            started_at=started_at,
            snapshot_json=snapshot_json,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        worker.completed.connect(self._on_worker_completed)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_worker_thread_finished)
        self._active_request = request
        self._worker = worker
        self._worker_thread = thread
        self._validation_state = (
            "DETECTION_RUNNING" if operation_type == "detect" else "VALIDATION_RUNNING"
        )
        self._set_detection_busy(True)
        self.status_label.setText(
            f"{self._validation_state}: request {request_id[:8]} started for the current unsaved form."
        )
        thread.start()

    def auto_detect_tools(self, _checked: bool = False, **_ignored) -> None:
        self._start_async_operation("detect")

    def auto_detect_conda_executable(self) -> None:
        self.auto_detect_tools()

    def test_all_tools(self, _checked: bool = False) -> None:
        self._start_async_operation("validate")

    def _on_worker_progress(self, message: str) -> None:
        if not self._closing and self._active_request is not None:
            self.status_label.setText(str(message))

    def _request_is_current(self, result: dict) -> bool:
        request = self._active_request
        if request is None:
            return False
        if any(
            str(result.get(key) or "") != str(request.get(key) or "")
            for key in ("request_id", "session_id", "operation_type", "configuration_fingerprint")
        ):
            return False
        current_fingerprint = configuration_fingerprint(*self._current_form_snapshot())
        return current_fingerprint == str(result.get("configuration_fingerprint") or "")

    def _record_stale_result(self, result: dict) -> None:
        event = (
            f"Discarded stale {result.get('operation_type')} result "
            f"request={result.get('request_id')} fingerprint={result.get('configuration_fingerprint')}"
        )
        self._diagnostic_events.append(event)
        self.status_label.setText(event + ". Current GUI state was preserved.")

    def _on_worker_completed(self, result: dict) -> None:
        if self._closing:
            return
        if not self._request_is_current(result):
            self._record_stale_result(result)
            return
        generic = {
            name: self._result_from_payload(payload)
            for name, payload in dict(result.get("generic_results") or {}).items()
        }
        rna = {
            logical_name: {
                name: self._result_from_payload(payload)
                for name, payload in dict(logical_results).items()
            }
            for logical_name, logical_results in dict(result.get("rna_results") or {}).items()
        }
        request = dict(self._active_request or {})
        snapshot = request.get("snapshot") or self._current_form_snapshot()
        operation_type = str(result.get("operation_type") or "")
        if generic:
            self._apply_generic_results(generic, mode=str(snapshot[0]["resolution_mode"]))
        if rna:
            self._apply_rna_results(rna)
        if operation_type == "validate":
            # Detection and validation are deliberately separate: detected
            # candidates do not count as valid.  Once Test All has applied its
            # complete result sets, refresh both aggregate summaries so the
            # native UI reflects the newly verified rows.
            self._update_mode_ui()
        self._results_origin = "test" if operation_type == "validate" else "detect"
        self._results_form_snapshot = snapshot
        self._results_fingerprint = str(result.get("configuration_fingerprint") or "")
        self._environment_prefix = str(result.get("environment_prefix") or "")
        recorded_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        provenance = {
            "configuration_fingerprint": self._results_fingerprint,
            "recorded_at": recorded_at,
            "validation_method": (
                "bounded_supported_probe" if operation_type == "validate" else "bounded_path_discovery"
            ),
            "operation_type": operation_type,
            "environment_prefix": self._environment_prefix,
        }
        for saved_result in self._tool_last_results.values():
            saved_result.update(provenance)
        for logical_results in self._rna_last_results.values():
            for saved_result in logical_results.values():
                saved_result.update(provenance)
        self._detection_state = self._state_for_results(generic)
        flat_rna = self._flatten_rna_results(rna)
        generic_error = str(result.get("generic_error") or "")
        rna_error = str(result.get("rna_error") or "")
        if operation_type == "validate":
            generic_ready = bool(generic) and all(item.available for item in generic.values())
            self._validation_state = "VERIFIED_CURRENT" if generic_ready else "FAILED"
            if generic_ready:
                verified_at = recorded_at
                self._pending_validation = {
                    "verified_fingerprint": self._results_fingerprint,
                    "last_verified_at": verified_at,
                    "validation_method": "bounded_supported_probe",
                    "operation_type": "validate",
                }
            summary = self._summarize_status_block(generic, label="External tools")
            rna_summary = self._summarize_status_block(flat_rna, label="RNAstructure")
        else:
            self._validation_state = self._state_for_results(generic)
            summary = self._summarize_detection_block(generic, label="External tools")
            rna_summary = self._summarize_detection_block(flat_rna, label="RNAstructure")
        parts = [f"{operation_type.title()}: {self._validation_state}", summary, rna_summary]
        for detail in (result.get("conda_message"), generic_error, rna_error):
            if detail:
                parts.append(str(detail))
        parts.append("Results are in memory only. Click Save to persist this profile explicitly.")
        self.status_label.setText(" | ".join(parts))
        self._on_form_modified()
        self._refresh_profile_state_labels()

    def _on_worker_cancelled(self, result: dict) -> None:
        if self._closing:
            return
        if self._request_is_current(result):
            self._validation_state = "FAILED"
            self.status_label.setText("External-tool operation cancelled; no result was applied or saved.")
            self._refresh_profile_state_labels()
        else:
            self._record_stale_result(result)

    def _on_worker_failed(self, result: dict) -> None:
        if self._closing:
            return
        if self._request_is_current(result):
            self._validation_state = "FAILED"
            self.status_label.setText(
                f"External-tool worker failed: {result.get('message')}. No result was saved."
            )
            self._refresh_profile_state_labels()
        else:
            self._record_stale_result(result)

    def _on_worker_thread_finished(self) -> None:
        self._worker = None
        self._worker_thread = None
        self._active_request = None
        if not self._closing:
            self._set_detection_busy(False)

    def cancel_active_operation(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self.status_label.setText("Cancelling external-tool operation and owned subprocesses…")
        worker.request_cancel()

    def shutdown_workers(self) -> None:
        self._closing = True
        worker = self._worker
        thread = self._worker_thread
        if worker is not None:
            worker.request_cancel()
        if thread is not None and thread.isRunning():
            thread.quit()
            thread.wait(5000)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.shutdown_workers()
        super().closeEvent(event)
# [P0010] end
