from __future__ import annotations

# [P0010] begin
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QThread, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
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
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.external.async_tool_worker import ExternalToolWorker

from split_probe_designer.db.asset_db import (
    get_environment_config,
    get_external_tool_configs,
    get_external_tool_definitions,
    set_environment_config,
    set_external_tool_config,
    set_rna_tool_config,
)
from split_probe_designer.external.tool_resolver import (
    RNA_LOGICAL_TOOL_NAMES,
    TOOL_NAMES,
    find_conda_executable,
    results_to_json,
    summarize_test_results,
    resolve_rnastructure_dir_paths,
    resolve_viennarna_conda_paths,
    test_rna_tools,
    test_tools_conda_env,
    test_tools_explicit_paths,
)
from split_probe_designer.paths import default_asset_store_dir, resolve_user_path


VIENNA_EXECUTABLE_IDS = ("RNAfold", "RNAduplex")
PERSISTED_GENERIC_TOOL_NAMES = tuple(name for name in TOOL_NAMES if name not in VIENNA_EXECUTABLE_IDS)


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
        self._conda_resolved_path_labels: dict[str, QLabel] = {}
        self._conda_status_labels: dict[str, QLabel] = {}
        self._conda_version_labels: dict[str, QLabel] = {}
        self._tool_last_results: dict[str, dict] = {}

        self._rna_mode_combos: dict[str, QComboBox] = {}
        self._rna_fixed_mode_labels: dict[str, QLabel] = {}
        self._rna_conda_env_edits: dict[str, QLineEdit] = {}
        self._rna_executable_dir_edits: dict[str, QLineEdit] = {}
        self._rna_executable_dir_browse_buttons: dict[str, QPushButton] = {}
        self._rna_path_edits: dict[str, dict[str, QLineEdit]] = {}
        self._rna_browse_buttons: dict[str, dict[str, QPushButton]] = {}
        self._rna_status_labels: dict[str, dict[str, QLabel]] = {}
        self._rna_version_labels: dict[str, dict[str, QLabel]] = {}
        self._rna_mode_summary_labels: dict[str, QLabel] = {}
        self._rna_last_results: dict[str, dict[str, dict]] = {}
        self._session_id = uuid.uuid4().hex
        self._active_request: dict | None = None
        self._worker: ExternalToolWorker | None = None
        self._worker_thread: QThread | None = None
        self._detection_busy = False
        self._closing = False

        self._build_ui()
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
        root_layout.addWidget(self._build_rna_tools_group())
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
        self.auto_detect_checkbox = QCheckBox("Auto detect on startup")
        self.auto_detect_checkbox.setChecked(True)
        self.mode_summary_label = QLabel("Mode summary will appear here.")
        self.mode_summary_label.setWordWrap(True)

        layout.addWidget(QLabel("Resolution Mode"), 0, 0)
        layout.addWidget(self.resolution_mode_combo, 0, 1)
        layout.addWidget(QLabel("Conda Executable"), 1, 0)
        layout.addWidget(self._wrap_layout(conda_row), 1, 1)
        layout.addWidget(QLabel("Conda Environment Name"), 2, 0)
        layout.addWidget(self.conda_env_name_edit, 2, 1)
        layout.addWidget(QLabel("Env Python Path (optional)"), 3, 0)
        layout.addWidget(self.env_python_path_edit, 3, 1)
        layout.addWidget(self.auto_detect_checkbox, 4, 1)
        layout.addWidget(self.mode_summary_label, 5, 0, 1, 2)

        self._resolution_group = group
        return group

    def _build_mode_stack(self) -> QStackedWidget:
        self.mode_stack = QStackedWidget()

        conda_page = QWidget()
        conda_layout = QVBoxLayout(conda_page)
        conda_layout.setContentsMargins(0, 0, 0, 0)
        conda_layout.setSpacing(0)
        conda_layout.addWidget(self._build_conda_mode_group(), 0, Qt.AlignmentFlag.AlignTop)

        explicit_page = QWidget()
        explicit_layout = QVBoxLayout(explicit_page)
        explicit_layout.setContentsMargins(0, 0, 0, 0)
        explicit_layout.setSpacing(0)
        explicit_layout.addWidget(self._build_explicit_mode_group(), 0, Qt.AlignmentFlag.AlignTop)

        self.mode_stack.addWidget(conda_page)
        self.mode_stack.addWidget(explicit_page)
        return self.mode_stack

    def _build_conda_mode_group(self) -> QGroupBox:
        group = QGroupBox("Conda Environment Tool Resolution")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        table = QTableWidget(len(TOOL_NAMES), 4)
        table.setHorizontalHeaderLabels(["Tool", "Resolved Path", "Version", "Status"])
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        table.setAlternatingRowColors(True)

        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        self._conda_resolved_path_labels.clear()
        self._conda_version_labels.clear()
        self._conda_status_labels.clear()

        for row, tool_name in enumerate(TOOL_NAMES):
            label_item = QTableWidgetItem(tool_name)
            label_item.setFlags(label_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 0, label_item)

            path_label = QLabel("N/A")
            path_label.setWordWrap(False)
            version_label = QLabel("N/A")
            status_label = QLabel("not tested")
            status_label.setWordWrap(True)

            table.setCellWidget(row, 1, path_label)
            table.setCellWidget(row, 2, version_label)
            table.setCellWidget(row, 3, status_label)

            self._conda_resolved_path_labels[tool_name] = path_label
            self._conda_version_labels[tool_name] = version_label
            self._conda_status_labels[tool_name] = status_label

        table.verticalHeader().setVisible(False)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        row_height = max(22, table.verticalHeader().defaultSectionSize())
        header_height = max(24, table.horizontalHeader().sizeHint().height())
        visible_rows = min(7, max(1, table.rowCount()))
        table_height = header_height + row_height * visible_rows + 8
        table.setMinimumHeight(table_height)
        table.setMaximumHeight(table_height)

        self.conda_results_table = table
        layout.addWidget(table, 0)
        return group

    def _build_explicit_mode_group(self) -> QGroupBox:
        group = QGroupBox("External Tool Paths")
        layout = QGridLayout(group)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(4)

        layout.addWidget(QLabel("Tool"), 0, 0)
        layout.addWidget(QLabel("Executable Path"), 0, 1)
        layout.addWidget(QLabel("Version"), 0, 2)
        layout.addWidget(QLabel("Status"), 0, 3)

        self._tool_path_edits.clear()
        self._tool_browse_buttons.clear()
        self._tool_version_labels.clear()
        self._tool_status_labels.clear()

        for row, tool_name in enumerate(TOOL_NAMES, start=1):
            spec = dict(self.tool_definitions.get(tool_name) or {})
            display_name = str(spec.get("display_name") or tool_name)

            tool_label = QLabel(display_name)
            path_edit = QLineEdit()
            browse_button = QPushButton("Browse...")
            browse_button.clicked.connect(
                lambda _checked=False, name=tool_name: self._browse_tool_path(name)
            )
            version_label = QLabel("N/A")
            status_label = QLabel("not tested")
            status_label.setWordWrap(True)

            path_row = QHBoxLayout()
            path_row.setContentsMargins(0, 0, 0, 0)
            path_row.setSpacing(6)
            path_row.addWidget(path_edit, 1)
            path_row.addWidget(browse_button, 0)

            layout.addWidget(tool_label, row, 0)
            layout.addWidget(self._wrap_layout(path_row), row, 1)
            layout.addWidget(version_label, row, 2)
            layout.addWidget(status_label, row, 3)

            self._tool_path_edits[tool_name] = path_edit
            self._tool_browse_buttons[tool_name] = browse_button
            self._tool_version_labels[tool_name] = version_label
            self._tool_status_labels[tool_name] = status_label

        return group

    def _build_rna_tools_group(self) -> QGroupBox:
        group = QGroupBox("RNAstructure")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        summary = QLabel(
            "RNAstructure is managed as an external executable directory. "
            "Set the exe directory and the widget will auto-fill Fold, efn2, and bifold."
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        layout.addWidget(self._build_rna_tool_box("rnastructure"))
        return group

    def _build_rna_tool_box(self, logical_tool_id: str) -> QGroupBox:
        spec = self.tool_definitions[logical_tool_id]
        allowed_modes = list(spec.get("allowed_modes") or [])
        executables = dict(spec.get("executables") or {})

        box = QGroupBox(str(spec.get("display_name") or logical_tool_id))
        layout = QGridLayout(box)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(6)

        mode_row = 0
        if len(allowed_modes) > 1:
            combo = QComboBox()
            for mode in allowed_modes:
                combo.addItem(self._display_mode_text(mode), mode)
            combo.currentIndexChanged.connect(
                lambda _index, tool_id=logical_tool_id: self._update_rna_tool_ui(tool_id)
            )
            layout.addWidget(QLabel("Install Mode"), mode_row, 0)
            layout.addWidget(combo, mode_row, 1)
            self._rna_mode_combos[logical_tool_id] = combo
        else:
            fixed_label = QLabel(self._display_mode_text(allowed_modes[0]))
            layout.addWidget(QLabel("Install Mode"), mode_row, 0)
            layout.addWidget(fixed_label, mode_row, 1)
            self._rna_fixed_mode_labels[logical_tool_id] = fixed_label

        conda_row = mode_row + 1
        conda_edit = QLineEdit()
        conda_edit.setPlaceholderText("Use legacy Conda env when blank")
        layout.addWidget(QLabel("Conda Environment Name"), conda_row, 0)
        layout.addWidget(conda_edit, conda_row, 1, 1, 3)
        self._rna_conda_env_edits[logical_tool_id] = conda_edit

        executable_dir_row = conda_row + 1
        executable_dir_edit = QLineEdit()
        executable_dir_browse = QPushButton("Browse...")
        executable_dir_browse.clicked.connect(
            lambda _checked=False, tool_id=logical_tool_id: self._browse_rna_executable_dir(tool_id)
        )
        executable_dir_layout = QHBoxLayout()
        executable_dir_layout.setContentsMargins(0, 0, 0, 0)
        executable_dir_layout.setSpacing(6)
        executable_dir_layout.addWidget(executable_dir_edit, 1)
        executable_dir_layout.addWidget(executable_dir_browse, 0)
        layout.addWidget(QLabel("Executable Directory"), executable_dir_row, 0)
        layout.addWidget(self._wrap_layout(executable_dir_layout), executable_dir_row, 1, 1, 3)
        self._rna_executable_dir_edits[logical_tool_id] = executable_dir_edit
        self._rna_executable_dir_browse_buttons[logical_tool_id] = executable_dir_browse

        header_row = executable_dir_row + 1
        layout.addWidget(QLabel("Executable"), header_row, 0)
        layout.addWidget(QLabel("Executable Path"), header_row, 1)
        layout.addWidget(QLabel("Version"), header_row, 2)
        layout.addWidget(QLabel("Status"), header_row, 3)

        self._rna_path_edits[logical_tool_id] = {}
        self._rna_browse_buttons[logical_tool_id] = {}
        self._rna_status_labels[logical_tool_id] = {}
        self._rna_version_labels[logical_tool_id] = {}

        for offset, (executable_id, executable_spec) in enumerate(executables.items(), start=1):
            row = header_row + offset
            label = QLabel(str(executable_spec.get("label") or executable_id))
            edit = QLineEdit()
            browse_button = QPushButton("Browse...")
            browse_button.clicked.connect(
                lambda _checked=False, tool_id=logical_tool_id, exe_id=executable_id: self._browse_rna_tool_path(tool_id, exe_id)
            )
            version_label = QLabel("N/A")
            status_label = QLabel("not tested")
            status_label.setWordWrap(True)

            path_row = QHBoxLayout()
            path_row.setContentsMargins(0, 0, 0, 0)
            path_row.setSpacing(6)
            path_row.addWidget(edit, 1)
            path_row.addWidget(browse_button, 0)

            layout.addWidget(label, row, 0)
            layout.addWidget(self._wrap_layout(path_row), row, 1)
            layout.addWidget(version_label, row, 2)
            layout.addWidget(status_label, row, 3)

            self._rna_path_edits[logical_tool_id][executable_id] = edit
            self._rna_browse_buttons[logical_tool_id][executable_id] = browse_button
            self._rna_status_labels[logical_tool_id][executable_id] = status_label
            self._rna_version_labels[logical_tool_id][executable_id] = version_label

        summary_row = header_row + len(executables) + 1
        summary_label = QLabel("Tool summary will appear here.")
        summary_label.setWordWrap(True)
        layout.addWidget(summary_label, summary_row, 0, 1, 4)
        self._rna_mode_summary_labels[logical_tool_id] = summary_label
        return box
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
        self.auto_detect_button.clicked.connect(self.auto_detect_conda_executable)

        self.test_all_button = QPushButton("Test All")
        self.test_all_button.clicked.connect(self.test_all_tools)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_active_operation)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self.save_to_db)

        layout.addWidget(self.status_label, 1)
        layout.addWidget(self.reload_button, 0)
        layout.addWidget(self.auto_detect_button, 0)
        layout.addWidget(self.test_all_button, 0)
        layout.addWidget(self.cancel_button, 0)
        layout.addWidget(self.save_button, 0)
        return container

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
        conda_edit.setVisible(False)
        conda_edit.setEnabled(False)
        executable_dir_edit = self._rna_executable_dir_edits[logical_tool_id]
        executable_dir_browse = self._rna_executable_dir_browse_buttons[logical_tool_id]
        executable_dir_edit.setVisible(True)
        executable_dir_edit.setEnabled(True)
        executable_dir_browse.setVisible(True)
        executable_dir_browse.setEnabled(True)
        parent_layout = conda_edit.parentWidget().layout() if conda_edit.parentWidget() is not None else None
        if parent_layout is not None:
            label_item = parent_layout.itemAtPosition(1, 0)
            if label_item is not None and label_item.widget() is not None:
                label_item.widget().setVisible(False)
            dir_label_item = parent_layout.itemAtPosition(2, 0)
            if dir_label_item is not None and dir_label_item.widget() is not None:
                dir_label_item.widget().setVisible(True)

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

    def _set_label_state(self, label: QLabel, status: str, primary_text: str, *, is_path: bool = False) -> None:
        display = primary_text.strip() if primary_text.strip() else "N/A"
        label.setText(display)
        if is_path:
            label.setToolTip(display)
        else:
            label.setToolTip(primary_text.strip())

        normalized = status.strip().lower()
        if normalized in {"success", "ok"}:
            role = "success"
        elif normalized in {"warning"}:
            role = "warning"
        elif normalized in {"not tested", "", "untested"}:
            role = ""
        else:
            role = "error"
        label.setProperty("statusRole", role)
        label.style().unpolish(label)
        label.style().polish(label)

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
            version,
        )
        status_text = message.strip() if message.strip() else (status.strip() or "not tested")
        self._set_label_state(
            self._tool_status_labels[tool_name],
            status,
            status_text,
        )
        self._set_label_state(
            self._conda_version_labels[tool_name],
            status,
            version,
        )
        conda_status_text = message.strip() if message.strip() else (status.strip() or "not tested")
        self._set_label_state(
            self._conda_status_labels[tool_name],
            status,
            conda_status_text,
        )
        self._set_label_state(
            self._conda_resolved_path_labels[tool_name],
            status,
            resolved_path,
            is_path=True,
        )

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
        status_text = message.strip() if message.strip() else (status.strip() or "not tested")
        self._set_label_state(
            self._rna_version_labels[logical_tool_id][executable_id],
            status,
            version,
        )
        self._set_label_state(
            self._rna_status_labels[logical_tool_id][executable_id],
            status,
            status_text,
        )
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

    def _persist_viennarna_config(self, db_path: Path, environment: dict) -> None:
        results = {
            executable_id: dict(self._tool_last_results.get(executable_id) or {})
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
        current_page = self.mode_stack.currentWidget()
        if current_page is not None:
            target_height = max(0, current_page.sizeHint().height())
            self.mode_stack.setMinimumHeight(target_height)
            self.mode_stack.setMaximumHeight(target_height)
        self.conda_executable_edit.setEnabled(not explicit_enabled)
        self.conda_browse_button.setEnabled(not explicit_enabled)
        self.conda_env_name_edit.setEnabled(not explicit_enabled)
        self.env_python_path_edit.setEnabled(not explicit_enabled)
        self.auto_detect_checkbox.setEnabled(not explicit_enabled)
        self.auto_detect_button.setEnabled(not explicit_enabled)

        ok_count = 0
        for tool_name in TOOL_NAMES:
            result = self._tool_last_results.get(tool_name, {})
            if str(result.get("status", "")) in {"ok", "success"}:
                ok_count += 1

        if explicit_enabled:
            self.mode_summary_label.setText(
                f"External tool path mode. Valid tools: {ok_count}/{len(TOOL_NAMES)}. "
                "Edit executable paths directly, then run Test All."
            )
            self.status_label.setText(
                "External tool path mode selected. Configure tool paths, then run Test All."
            )
        else:
            env_name = self.conda_env_name_edit.text().strip() or "(env name not set)"
            self.mode_summary_label.setText(
                f"Conda mode. Env: {env_name}. Valid tools: {ok_count}/{len(TOOL_NAMES)}. "
                "Resolved paths below are read-only outputs from the selected environment."
            )
            self.status_label.setText(
                "Conda environment mode selected. Configure Conda path and env name, then run Auto Detect or Test All."
            )

        for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
            self._update_rna_tool_ui(logical_tool_id)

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
            "auto_detect_on_startup": 1 if self.auto_detect_checkbox.isChecked() else 0,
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
        db_path = self._resolve_asset_db_path()
        environment = get_environment_config(db_path)
        tool_configs = get_external_tool_configs(db_path)

        resolution_mode = str(environment.get("resolution_mode", "conda_env"))
        combo_index = self.resolution_mode_combo.findData(resolution_mode)
        if combo_index >= 0:
            self.resolution_mode_combo.setCurrentIndex(combo_index)

        self.conda_executable_edit.setText(str(environment.get("conda_executable_path", "") or ""))
        self.conda_env_name_edit.setText(str(environment.get("conda_env_name", "") or ""))
        self.env_python_path_edit.setText(str(environment.get("env_python_path", "") or ""))
        self.auto_detect_checkbox.setChecked(bool(int(environment.get("auto_detect_on_startup", 1) or 0)))

        self._tool_last_results.clear()
        for tool_name in TOOL_NAMES:
            if tool_name in VIENNA_EXECUTABLE_IDS:
                continue
            config = tool_configs.get(tool_name, {})
            executable_map = dict(config.get("executables") or {})
            executable_info = executable_map.get(tool_name, {})
            explicit_path = str(executable_info.get("executable_path", "") or "")
            status_text = str(executable_info.get("last_test_status", "") or "not tested")
            version_text = str(executable_info.get("detected_version", "") or "")
            message_text = str(executable_info.get("last_test_message", "") or "")
            resolved_path = explicit_path if resolution_mode == "external_path" else ""
            self._tool_path_edits[tool_name].setText(explicit_path)
            self._tool_last_results[tool_name] = {
                "status": status_text,
                "version": version_text,
                "message": message_text,
                "resolved_path": resolved_path,
            }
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

        self._rna_last_results.clear()
        for logical_tool_id in RNA_LOGICAL_TOOL_NAMES:
            config = tool_configs.get(logical_tool_id, {})
            mode = str(config.get("install_mode") or "")
            combo = self._rna_mode_combos.get(logical_tool_id)
            if combo is not None:
                combo_index = combo.findData(mode)
                if combo_index >= 0:
                    combo.setCurrentIndex(combo_index)
            self._rna_conda_env_edits[logical_tool_id].setText(str(config.get("conda_env_name") or ""))
            if logical_tool_id in self._rna_executable_dir_edits:
                self._rna_executable_dir_edits[logical_tool_id].setText(str(config.get("executable_dir") or ""))
            self._rna_last_results[logical_tool_id] = {}
            for executable_id, executable_info in dict(config.get("executables") or {}).items():
                explicit_path = str(executable_info.get("executable_path") or "")
                status_text = str(executable_info.get("last_test_status") or "not tested")
                version_text = str(executable_info.get("detected_version") or "")
                message_text = str(executable_info.get("last_test_message") or "")
                self._rna_path_edits[logical_tool_id][executable_id].setText(explicit_path)
                self._rna_last_results[logical_tool_id][executable_id] = {
                    "status": status_text,
                    "version": version_text,
                    "message": message_text,
                }
                self._update_rna_result_widgets(
                    logical_tool_id,
                    executable_id,
                    status=status_text,
                    version=version_text,
                    message=message_text,
                )

        self._update_mode_ui()
        self.status_label.setText(f"Loaded external tool settings from: {db_path}")

    def save_to_db(self) -> None:
        db_path = self._resolve_asset_db_path()
        environment = self._collect_environment_form()
        tool_forms = self._collect_tool_forms()
        rna_forms = self._collect_rna_tool_forms()

        set_environment_config(
            db_path,
            config_name="default",
            resolution_mode=environment["resolution_mode"],
            conda_executable_path=environment["conda_executable_path"],
            conda_env_name=environment["conda_env_name"],
            env_python_path=environment["env_python_path"],
            auto_detect_on_startup=environment["auto_detect_on_startup"],
            last_test_status=str(environment.get("last_test_status", "") or ""),
            last_test_message=str(environment.get("last_test_message", "") or ""),
            last_detected_tools_json=str(environment.get("last_detected_tools_json", "") or ""),
        )

        for tool_name, tool_form in tool_forms.items():
            if tool_name in VIENNA_EXECUTABLE_IDS:
                continue
            result = self._tool_last_results.get(tool_name, {})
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

        self._persist_viennarna_config(db_path, environment)

        for logical_tool_id, tool_form in rna_forms.items():
            results = self._rna_last_results.get(logical_tool_id, {})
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

        self.status_label.setText("External tools settings saved.")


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

    def auto_detect_conda_executable(self) -> None:
        if self.current_resolution_mode() != "conda_env":
            self.status_label.setText("Auto Detect is available only in Conda Environment mode.")
            return

        detected_path, message = find_conda_executable()
        if detected_path:
            self.conda_executable_edit.setText(detected_path)
            if "rnastructure" in RNA_LOGICAL_TOOL_NAMES:
                self._apply_rna_auto_resolution("rnastructure")
                self._update_rna_tool_ui("rnastructure")
            self.status_label.setText(
                f"Auto-detected Conda executable: {detected_path} | {message} | RNAstructure paths refreshed."
            )
        else:
            QMessageBox.warning(
                self,
                "Conda Auto Detect Failed",
                message,
            )
            self.status_label.setText(message)

    def test_all_tools(self) -> None:
        db_path = self._resolve_asset_db_path()
        environment = self._collect_environment_form()
        if "rnastructure" in RNA_LOGICAL_TOOL_NAMES:
            self._apply_rna_auto_resolution("rnastructure")
            self._update_rna_tool_ui("rnastructure")
        tool_forms = self._collect_tool_forms()
        rna_forms = self._collect_rna_tool_forms()

        try:
            if environment["resolution_mode"] == "conda_env":
                results = test_tools_conda_env(environment)
            else:
                results = test_tools_explicit_paths(environment, tool_forms)
            rna_results = test_rna_tools(environment, rna_forms)
            if "rnastructure" in RNA_LOGICAL_TOOL_NAMES and "rnastructure" not in rna_results:
                rna_results["rnastructure"] = test_rna_tools(
                    environment,
                    {"rnastructure": rna_forms.get("rnastructure", {})},
                ).get("rnastructure", {})
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "External Tools Test Failed",
                f"Unexpected error while testing tools:\n\n{exc}",
            )
            return

        flat_rna_results = self._flatten_rna_results(rna_results)
        overall_results = dict(results)
        overall_results.update(flat_rna_results)

        overall_status, _overall_message = summarize_test_results(overall_results)
        generic_summary = self._summarize_status_block(results, label="External tools")
        rna_summary = self._summarize_status_block(flat_rna_results, label="RNAstructure")
        overall_message = f"{generic_summary} | {rna_summary}"
        self._tool_last_results.clear()

        for tool_name, result in results.items():
            resolved_path = result.resolved_path if environment["resolution_mode"] == "conda_env" else tool_forms[tool_name]["executable_path"]
            self._tool_last_results[tool_name] = {
                "status": result.status,
                "version": result.version,
                "message": result.message,
                "resolved_path": resolved_path,
            }
            self._update_tool_result_widgets(
                tool_name,
                status=result.status,
                version=result.version,
                message=result.message,
                resolved_path=resolved_path,
            )

        self._rna_last_results.clear()
        for logical_tool_id, logical_results in rna_results.items():
            self._rna_last_results[logical_tool_id] = {}
            for executable_id, result in logical_results.items():
                self._rna_last_results[logical_tool_id][executable_id] = {
                    "status": result.status,
                    "version": result.version,
                    "message": result.message,
                }
                self._update_rna_result_widgets(
                    logical_tool_id,
                    executable_id,
                    status=result.status,
                    version=result.version,
                    message=result.message,
                )

        set_environment_config(
            db_path,
            config_name="default",
            resolution_mode=environment["resolution_mode"],
            conda_executable_path=environment["conda_executable_path"],
            conda_env_name=environment["conda_env_name"],
            env_python_path=environment["env_python_path"],
            auto_detect_on_startup=environment["auto_detect_on_startup"],
            last_test_status=overall_status,
            last_test_message=overall_message,
            last_detected_tools_json=results_to_json(overall_results),
        )

        for tool_name, tool_form in tool_forms.items():
            if tool_name in VIENNA_EXECUTABLE_IDS:
                continue
            result = results[tool_name]
            set_external_tool_config(
                db_path,
                tool_name=tool_name,
                executable_path=tool_form["executable_path"],
                resolution_mode=tool_form["resolution_mode"],
                is_enabled=tool_form["is_enabled"],
                detected_version=result.version,
                last_test_status=result.status,
                last_test_message=result.message,
            )

        self._persist_viennarna_config(db_path, environment)

        for logical_tool_id, tool_form in rna_forms.items():
            logical_results = rna_results.get(logical_tool_id, {})
            set_rna_tool_config(
                db_path,
                tool_id=logical_tool_id,
                install_mode=tool_form["install_mode"],
                conda_env_name=tool_form["conda_env_name"],
                executable_paths=tool_form["executable_paths"],
                detected_versions={
                    executable_id: result.version
                    for executable_id, result in logical_results.items()
                },
                last_test_statuses={
                    executable_id: result.status
                    for executable_id, result in logical_results.items()
                },
                last_test_messages={
                    executable_id: result.message
                    for executable_id, result in logical_results.items()
                },
            )

        self._update_mode_ui()
        self.status_label.setText(overall_message)

    def _current_worker_snapshot(self) -> tuple[dict, dict, dict]:
        return (
            self._collect_environment_form(),
            self._collect_tool_forms(),
            self._collect_rna_tool_forms(),
        )

    @staticmethod
    def _snapshot_fingerprint(snapshot: tuple[dict, dict, dict]) -> str:
        payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _set_worker_busy(self, busy: bool) -> None:
        self._detection_busy = bool(busy)
        for control in (
            self.auto_detect_button,
            self.test_all_button,
            self.save_button,
            self.reload_button,
            self.resolution_mode_combo,
        ):
            control.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def _start_async_operation(self, operation_type: str) -> None:
        if self._detection_busy or self._closing:
            return
        if "rnastructure" in RNA_LOGICAL_TOOL_NAMES:
            self._apply_rna_auto_resolution("rnastructure")
            self._update_rna_tool_ui("rnastructure")
        snapshot = self._current_worker_snapshot()
        fingerprint = self._snapshot_fingerprint(snapshot)
        request_id = uuid.uuid4().hex
        started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        worker = ExternalToolWorker(
            request_id=request_id,
            session_id=self._session_id,
            operation_type=operation_type,
            fingerprint=fingerprint,
            started_at=started_at,
            snapshot_json=json.dumps(
                {
                    "environment": snapshot[0],
                    "tool_forms": snapshot[1],
                    "rna_forms": snapshot[2],
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
        )
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        worker.completed.connect(self._on_worker_completed)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_worker_thread_finished)
        self._active_request = {
            "request_id": request_id,
            "session_id": self._session_id,
            "operation_type": operation_type,
            "configuration_fingerprint": fingerprint,
            "snapshot": snapshot,
        }
        self._worker = worker
        self._worker_thread = thread
        self._set_worker_busy(True)
        self.status_label.setText(f"{operation_type.title()} started for the current settings.")
        thread.start()

    def auto_detect_conda_executable(self, _checked: bool = False) -> None:
        if self.current_resolution_mode() == "conda_env":
            detected_path, message = find_conda_executable()
            if detected_path:
                self.conda_executable_edit.setText(detected_path)
            elif not self.conda_executable_edit.text().strip():
                self.status_label.setText(message)
                return
        self._start_async_operation("detect")

    def test_all_tools(self, _checked: bool = False) -> None:
        self._start_async_operation("validate")

    def _on_worker_progress(self, message: str) -> None:
        if not self._closing and self._active_request is not None:
            self.status_label.setText(str(message))

    def _request_is_current(self, result: dict) -> bool:
        request = self._active_request
        if request is None:
            return False
        for key in ("request_id", "session_id", "operation_type", "configuration_fingerprint"):
            if str(result.get(key) or "") != str(request.get(key) or ""):
                return False
        return self._snapshot_fingerprint(self._current_worker_snapshot()) == str(
            result.get("configuration_fingerprint") or ""
        )

    def _apply_worker_payload(self, result: dict) -> tuple[dict, dict]:
        generic = dict(result.get("generic_results") or {})
        rna = dict(result.get("rna_results") or {})
        self._tool_last_results.clear()
        for tool_name, payload in generic.items():
            item = dict(payload)
            self._tool_last_results[tool_name] = item
            self._update_tool_result_widgets(
                tool_name,
                status=str(item.get("status") or "failed"),
                version=str(item.get("version") or ""),
                message=str(item.get("message") or ""),
                resolved_path=str(item.get("resolved_path") or ""),
            )
        self._rna_last_results.clear()
        for logical_name, logical_payload in rna.items():
            self._rna_last_results[logical_name] = {}
            for executable_id, payload in dict(logical_payload).items():
                item = dict(payload)
                self._rna_last_results[logical_name][executable_id] = item
                self._update_rna_result_widgets(
                    logical_name,
                    executable_id,
                    status=str(item.get("status") or "failed"),
                    version=str(item.get("version") or ""),
                    message=str(item.get("message") or ""),
                )
            self._update_rna_tool_ui(logical_name)
        self._update_mode_ui()
        return generic, rna

    @staticmethod
    def _payload_summary(results: dict, label: str, operation_type: str) -> str:
        total = len(results)
        available = sum(bool(dict(item).get("available")) for item in results.values())
        verb = "validated" if operation_type == "validate" else "detected"
        return f"{label}: {available}/{total} {verb}."

    def _on_worker_completed(self, result: dict) -> None:
        if self._closing:
            return
        if not self._request_is_current(result):
            self.status_label.setText("Discarded a stale external-tool result; current settings were preserved.")
            return
        generic, rna = self._apply_worker_payload(result)
        operation_type = str(result.get("operation_type") or "")
        flat_rna = {
            f"{logical_name}:{name}": payload
            for logical_name, logical_payload in rna.items()
            for name, payload in dict(logical_payload).items()
        }
        summary = " | ".join(
            (
                self._payload_summary(generic, "External tools", operation_type),
                self._payload_summary(flat_rna, "RNAstructure", operation_type),
            )
        )
        details = [
            str(value)
            for value in (
                result.get("conda_message"),
                result.get("generic_error"),
                result.get("rna_error"),
            )
            if value
        ]
        if operation_type == "validate":
            self.save_to_db()
            environment = self._collect_environment_form()
            status = "success" if generic and all(bool(dict(item).get("available")) for item in generic.values()) else "failed"
            set_environment_config(
                self._resolve_asset_db_path(),
                config_name="default",
                resolution_mode=environment["resolution_mode"],
                conda_executable_path=environment["conda_executable_path"],
                conda_env_name=environment["conda_env_name"],
                env_python_path=environment["env_python_path"],
                auto_detect_on_startup=environment["auto_detect_on_startup"],
                last_test_status=status,
                last_test_message=summary,
                last_detected_tools_json=json.dumps(
                    {"generic": generic, "rna": rna}, ensure_ascii=False, sort_keys=True
                ),
            )
            details.append("Validated results were saved.")
        else:
            details.append("Detected paths remain in memory until Save is selected.")
        self.status_label.setText(" | ".join([summary, *details]))

    def _on_worker_cancelled(self, result: dict) -> None:
        if not self._closing and self._request_is_current(result):
            self.status_label.setText("External-tool operation cancelled; no partial result was applied.")

    def _on_worker_failed(self, result: dict) -> None:
        if not self._closing and self._request_is_current(result):
            self.status_label.setText(
                f"External-tool worker failed: {result.get('message')}. No partial result was applied."
            )

    def _on_worker_thread_finished(self) -> None:
        self._worker = None
        self._worker_thread = None
        self._active_request = None
        if not self._closing:
            self._set_worker_busy(False)

    def cancel_active_operation(self) -> None:
        if self._worker is None:
            return
        self.status_label.setText("Cancelling external-tool operation…")
        self._worker.request_cancel()

    def shutdown_workers(self) -> None:
        self._closing = True
        worker = self._worker
        thread = self._worker_thread
        if worker is not None:
            worker.request_cancel()
        if thread is not None and thread.isRunning():
            thread.quit()
            if not thread.wait(5000):
                logging.getLogger(__name__).error("External-tool worker did not stop during shutdown")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.shutdown_workers()
        super().closeEvent(event)
# [P0010] end
