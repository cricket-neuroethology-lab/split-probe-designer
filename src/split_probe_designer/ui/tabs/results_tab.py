from __future__ import annotations
import logging
from PyQt5.QtSvg import QSvgGenerator
from PyQt5.QtCore import QSize
from PyQt5.QtGui import QPainter, QBrush, QColor
from PyQt5.QtCore import QRect



import csv
import hashlib
import json
import sqlite3
from contextlib import closing
from split_probe_designer.provenance import ProvenanceError, begin_finalization, file_identity, finalize_run, record_export, verify_run
from pathlib import Path
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QMessageBox,
    QFileDialog,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.ui.dialogs.export_dialog import ExportDialog
from split_probe_designer.ui.dialogs.run_design_parameters_model import (
    resolve_run_design_parameters,
)
from split_probe_designer.ui.dialogs.run_design_parameters_viewer_dialog import (
    RunDesignParametersViewerDialog,
)
from split_probe_designer.ui.tabs.saved_runs_selection import (
    resolve_append_target_run_ids,
    resolve_set_run_id,
)
from split_probe_designer.ui.tabs.table_sorting import (
    SORT_DATETIME,
    SORT_NUMBER,
    SORT_TEXT,
    compare_table_sort_keys,
    table_sort_key,
)
from split_probe_designer.ui.widgets.results_base_viewer_widget import ResultsBaseViewerWidget
from split_probe_designer.ui.widgets.results_minimap_widget import ResultsMinimapWidget

from split_probe_designer.db.history_db import (
    delete_run_history_records,
    get_latest_run_record,
    get_run_output_dir,
    list_run_target_annotations,
    list_full_probe_single_structure_qc,
    list_recent_runs,
)
from split_probe_designer.paths import default_run_history_store_dir


_SORT_KEY_ROLE = int(Qt.UserRole) + 100
_ROW_RECORD_ROLE = int(Qt.UserRole) + 101


class SortableTableWidgetItem(QTableWidgetItem):
    def __lt__(self, other) -> bool:
        if not isinstance(other, QTableWidgetItem):
            return super().__lt__(other)
        result = compare_table_sort_keys(
            self.data(_SORT_KEY_ROLE),
            other.data(_SORT_KEY_ROLE),
        )
        if result == 0:
            return self.text().casefold() < other.text().casefold()
        return result < 0


class SavedRunsDialog(QDialog):
    _SORT_COLUMN_KINDS = {
        1: SORT_TEXT,
        2: SORT_TEXT,
        3: SORT_TEXT,
        4: SORT_DATETIME,
        5: SORT_DATETIME,
        6: SORT_TEXT,
        7: SORT_TEXT,
        8: SORT_TEXT,
        9: SORT_NUMBER,
        10: SORT_TEXT,
    }

    def __init__(
        self,
        parent: QWidget | None,
        *,
        history_db_path: str,
        initial_batch_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._run_context: dict[str, object] = {}
        self.setWindowTitle("Saved Results")
        self.resize(980, 520)
        self._history_db_path = str(history_db_path or "").strip()
        # [P319E] Optional: highlight (select + scroll to) an already-known
        # batch's rows after loading, without adding new filter UI or
        # touching the existing search/sort/checked-row/Append-Targets/
        # Set-Run-ID contracts. Empty string (the default) preserves
        # existing behavior exactly for every pre-P319 caller.
        self._initial_batch_id = str(initial_batch_id or "").strip()
        self._selected_run_id = ""
        self._selected_run_ids: list[str] = []
        self._selected_action = "set_run_id"
        self._selected_output_dir = ""
        self._last_sort_column = -1
        self._last_sort_order = Qt.AscendingOrder

        layout = QVBoxLayout(self)

        self._summary = QLabel("Select a saved run to load its results.", self)
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)

        controls = QHBoxLayout()
        controls.setSpacing(8)

        controls.addWidget(QLabel("Target search:", self))
        self._search_edit = QLineEdit(self)
        self._search_edit.setPlaceholderText("Filter by target / gene name")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.setMinimumWidth(260)
        self._search_edit.setMaximumWidth(340)
        self._search_edit.textChanged.connect(self._apply_search_filter)
        controls.addWidget(self._search_edit)

        self._check_all_button = QPushButton("Check all", self)
        self._check_all_button.clicked.connect(self._check_all)
        controls.addWidget(self._check_all_button)

        self._clear_checks_button = QPushButton("Clear checks", self)
        self._clear_checks_button.clicked.connect(self._clear_checks)
        controls.addWidget(self._clear_checks_button)

        self._delete_checked_button = QPushButton("Delete checked", self)
        self._delete_checked_button.clicked.connect(self._delete_checked)
        controls.addWidget(self._delete_checked_button)

        self._design_parameters_button = QPushButton("Design Parameters...", self)
        self._design_parameters_button.clicked.connect(self._open_design_parameters_for_current_row)
        controls.addWidget(self._design_parameters_button)

        controls.addStretch(1)
        layout.addLayout(controls)

        self._table = QTableWidget(self)
        self._table.setColumnCount(11)
        self._table.setHorizontalHeaderLabels([
"",
                "Run ID",
                "Target",
                "Status",
                "Created",
                "Finished",
                "Genome",
                "Adapter",
                "Batch",
                "#",
                "Output Dir",
            
            ])
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.itemSelectionChanged.connect(self._capture_selection)
        self._table.itemChanged.connect(self._on_item_changed)
        self._table.itemDoubleClicked.connect(self._accept_current_row)
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._sort_by_column)
        self._table.setColumnWidth(0, 56)
        self._table.setColumnWidth(1, 260)
        self._table.setColumnWidth(2, 180)
        self._table.setColumnWidth(3, 110)
        self._table.setColumnWidth(4, 170)
        self._table.setColumnWidth(5, 170)
        self._table.setColumnWidth(6, 120)
        self._table.setColumnWidth(7, 120)
        self._table.setColumnWidth(8, 170)
        self._table.setColumnWidth(9, 64)
        self._table.setColumnWidth(10, 220)
        layout.addWidget(self._table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        self._set_run_id_button = buttons.addButton("Set Run ID", QDialogButtonBox.AcceptRole)
        self._append_targets_button = buttons.addButton("Append Targets", QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Close).clicked.connect(self.close)
        self._set_run_id_button.clicked.connect(self._accept_set_run_id)
        self._append_targets_button.clicked.connect(self._accept_append_targets)
        layout.addWidget(buttons)

        self._reload()

    def _reload(self) -> None:
        if not self._history_db_path or not Path(self._history_db_path).exists():
            self._summary.setText(f"History DB not found: {self._history_db_path}")
            self._table.setRowCount(0)
            return
        rows = list_recent_runs(self._history_db_path, limit=200)
        self._table.blockSignals(True)
        try:
            self._table.setRowCount(len(rows))
            previous_group_key = None
            use_gray = False
            for row_index, record in enumerate(rows):
                checkbox_item = SortableTableWidgetItem("")
                checkbox_item.setFlags(
                    Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable
                )
                checkbox_item.setCheckState(Qt.Unchecked)
                checkbox_item.setTextAlignment(int(Qt.AlignCenter | Qt.AlignVCenter))

                batch_id = str(record.get("batch_id") or "")
                batch_index = record.get("batch_index")
                batch_total = record.get("batch_total")
                batch_pos = ""
                if batch_index is not None and batch_total is not None:
                    batch_pos = f"{batch_index}/{batch_total}"

                group_key = batch_id if batch_id else f"RUN::{record.get('run_id') or ''}"
                if previous_group_key is None:
                    use_gray = False
                elif group_key != previous_group_key:
                    use_gray = not use_gray
                previous_group_key = group_key

                row_record = dict(record)
                row_record["_saved_results_group_key"] = group_key
                checkbox_item.setData(_ROW_RECORD_ROLE, row_record)
                checkbox_item.setData(_SORT_KEY_ROLE, table_sort_key(row_index, SORT_NUMBER))
                self._table.setItem(row_index, 0, checkbox_item)

                adapter_display = (
                    str(record.get("selected_adaptor_pair_name") or "").strip()
                    or str(record.get("selected_adaptor_pair_id") or "").strip()
                    or str(record.get("adapter_library_id") or "").strip()
                    or "Unknown"
                )
                target_display = (
                    str(record.get("target_name") or "").strip()
                    or str(record.get("target_id") or "").strip()
                    or "Unknown"
                )

                values = [
                    str(record.get("run_id") or ""),
                    target_display,
                    str(record.get("run_status") or ""),
                    str(record.get("created_at") or ""),
                    str(record.get("finished_at") or ""),
                    str(record.get("genome_resource_id") or ""),
                    adapter_display,
                    batch_id,
                    batch_pos,
                    str(record.get("output_dir") or ""),
                ]
                sort_values = list(values)
                sort_values[8] = batch_index
                for col_index, value in enumerate(values, start=1):
                    item = SortableTableWidgetItem(value)
                    item.setTextAlignment(int(Qt.AlignLeft | Qt.AlignVCenter))
                    item.setData(_ROW_RECORD_ROLE, row_record)
                    item.setData(
                        _SORT_KEY_ROLE,
                        table_sort_key(sort_values[col_index - 1], self._SORT_COLUMN_KINDS.get(col_index, SORT_TEXT)),
                    )
                    self._table.setItem(row_index, col_index, item)

                self._apply_group_row_style(row_index, use_gray)
        finally:
            self._table.blockSignals(False)

        self._table.resizeRowsToContents()
        if rows:
            self._table.selectRow(0)
        self._highlight_initial_batch_if_requested()
        self._apply_search_filter()
        self._update_summary()
        self._table.horizontalScrollBar().setValue(0)

    def _highlight_initial_batch_if_requested(self) -> None:
        # [P319E] Select + scroll to this batch's most recent row, reusing
        # the existing row/selection machinery -- no new filter, no change
        # to search/sort/checked-row semantics.
        if not self._initial_batch_id:
            return
        for row_index in range(self._table.rowCount()):
            record = self._row_record(row_index)
            if str(record.get("batch_id") or "") == self._initial_batch_id:
                self._table.selectRow(row_index)
                self._table.scrollToItem(self._table.item(row_index, 1))
                break

    def _row_matches_search(self, record: dict[str, Any], query: str) -> bool:
        if not query:
            return True
        target_name = str(record.get("target_name") or "").strip()
        haystack = target_name or str(record.get("target_id") or "").strip()
        return query.casefold() in haystack.casefold()

    def _apply_search_filter(self) -> None:
        if not hasattr(self, "_search_edit"):
            return
        query = self._search_edit.text().strip()
        for row in range(self._table.rowCount()):
            record = self._row_record(row)
            self._table.setRowHidden(row, not self._row_matches_search(record, query))

    def _sort_by_column(self, column: int) -> None:
        if column == 0:
            return
        if column == self._last_sort_column and self._last_sort_order == Qt.AscendingOrder:
            order = Qt.DescendingOrder
        else:
            order = Qt.AscendingOrder
        self._last_sort_column = column
        self._last_sort_order = order
        self._table.sortItems(column, order)
        self._restyle_rows_for_visible_order()
        self._apply_search_filter()
        self._capture_selection()

    def _row_record(self, row: int) -> dict[str, Any]:
        item = self._table.item(row, 0)
        record = item.data(_ROW_RECORD_ROLE) if item is not None else None
        return dict(record or {}) if isinstance(record, dict) else {}

    def _restyle_rows_for_visible_order(self) -> None:
        previous_group_key = None
        use_gray = False
        for row_index in range(self._table.rowCount()):
            record = self._row_record(row_index)
            group_key = str(record.get("_saved_results_group_key") or "")
            if row_index == 0:
                use_gray = False
            elif group_key != previous_group_key:
                use_gray = not use_gray
            previous_group_key = group_key
            self._apply_group_row_style(row_index, use_gray)

    def _apply_group_row_style(self, row_index: int, use_gray: bool) -> None:
        brush = QBrush(QColor(245, 245, 245)) if use_gray else QBrush(Qt.white)
        for col in range(self._table.columnCount()):
            item = self._table.item(row_index, col)
            if item is not None:
                item.setBackground(brush)

    def _capture_selection(self) -> None:
        selected_ranges = self._table.selectedRanges()
        if not selected_ranges:
            self._selected_run_id = ""
            self._selected_output_dir = ""
            return
        row = selected_ranges[0].topRow()
        run_item = self._table.item(row, 1)
        out_item = self._table.item(row, 10)
        self._selected_run_id = str(run_item.text() if run_item is not None else "")
        self._selected_output_dir = str(out_item.text() if out_item is not None else "")

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item is None or item.column() != 0:
            return
        self._update_summary()

    def _checked_run_ids(self) -> list[str]:
        run_ids: list[str] = []
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item is None or item.checkState() != Qt.Checked:
                continue
            run_item = self._table.item(row, 1)
            run_id = str(run_item.text() if run_item is not None else "").strip()
            if run_id:
                run_ids.append(run_id)
        return resolve_append_target_run_ids(run_ids)

    def _update_summary(self) -> None:
        total = self._table.rowCount()
        checked = len(self._checked_run_ids())
        text = f"Loaded {total} saved runs. Checked: {checked}."
        if self._initial_batch_id:
            text += f" Highlighted: batch {self._initial_batch_id}."
        self._summary.setText(text)

    def _check_all(self) -> None:
        self._table.blockSignals(True)
        try:
            for row in range(self._table.rowCount()):
                item = self._table.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.Checked)
        finally:
            self._table.blockSignals(False)
        self._update_summary()

    def _clear_checks(self) -> None:
        self._table.blockSignals(True)
        try:
            for row in range(self._table.rowCount()):
                item = self._table.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.Unchecked)
        finally:
            self._table.blockSignals(False)
        self._update_summary()

    def _delete_checked(self) -> None:
        checked_run_ids = self._checked_run_ids()
        if not checked_run_ids:
            QMessageBox.information(self, "Delete saved runs", "No saved runs are checked.")
            return

        reply = QMessageBox.question(
            self,
            "Delete saved runs",
            f"Delete {len(checked_run_ids)} checked saved runs from history?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            deleted = delete_run_history_records(
                self._history_db_path,
                run_ids=checked_run_ids,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Delete saved runs", f"Failed to delete saved runs: {exc}")
            return

        self._selected_run_id = ""
        self._selected_output_dir = ""
        self._reload()
        QMessageBox.information(
            self,
            "Delete saved runs",
            f"Deleted {deleted} saved run(s).",
        )


    def _accept_set_run_id(self) -> None:
        self._capture_selection()
        self._selected_run_id = resolve_set_run_id(self._selected_run_id)
        if not self._selected_run_id:
            return
        self._selected_run_ids = []
        self._selected_action = "set_run_id"
        self.accept()

    def _accept_append_targets(self) -> None:
        self._capture_selection()
        checked_run_ids = resolve_append_target_run_ids(
            self._checked_run_ids(),
            current_run_id=self._selected_run_id,
        )
        if not checked_run_ids:
            QMessageBox.information(
                self,
                "Append Targets",
                "Check one or more saved runs before using Append Targets.",
            )
            return
        self._selected_run_ids = checked_run_ids
        self._selected_run_id = checked_run_ids[0]
        self._selected_action = "append_targets"
        self.accept()

    def _parent_with_attr(self, attr_name: str):
        widget = self
        while widget is not None:
            if getattr(widget, attr_name, None) is not None:
                return widget
            widget = widget.parent()
        window = self.window()
        if getattr(window, attr_name, None) is not None:
            return window
        return None

    def _asset_db_path_from_window(self) -> Path | None:
        owner = self._parent_with_attr("runtime_context")
        runtime_context = getattr(owner, "runtime_context", None)
        asset_db_path = getattr(runtime_context, "asset_db_path", None)
        if asset_db_path:
            return Path(asset_db_path).expanduser().resolve()
        return None

    def _open_design_parameters_for_current_row(self) -> None:
        self._capture_selection()
        run_id = resolve_set_run_id(self._selected_run_id)
        if not run_id:
            QMessageBox.information(
                self,
                "Design Parameters",
                "Select a saved run first.",
            )
            return
        try:
            snapshot = resolve_run_design_parameters(self._history_db_path, run_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Design Parameters",
                f"Could not load design parameters for run_id={run_id}.\n\n{type(exc).__name__}: {exc}",
            )
            return
        dialog = RunDesignParametersViewerDialog(
            self,
            snapshot=snapshot,
            asset_db_path=self._asset_db_path_from_window(),
        )
        if dialog.exec_() and dialog.was_applied():
            main_window = self._parent_with_attr("_run_setup_tab")
            run_setup_tab = getattr(main_window, "_run_setup_tab", None)
            refresh = getattr(run_setup_tab, "refresh_validation_summary", None)
            if callable(refresh):
                refresh()

    def _accept_current_row(self, item: QTableWidgetItem) -> None:
        if item is None:
            return
        self._capture_selection()
        if self._selected_run_id:
            self._selected_action = "set_run_id"
            self.accept()

    def selected_action(self) -> str:
        return str(self._selected_action or "set_run_id").strip()

    def selected_run_id(self) -> str:
        return self._selected_run_id

    def selected_run_ids(self) -> list[str]:
        return list(self._selected_run_ids)

    def selected_output_dir(self) -> str:
        return self._selected_output_dir




class ResultDetailDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Result Details")
        self.resize(920, 680)

        layout = QVBoxLayout(self)

        self._summary = QLabel("No result selected.", self)
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)

        self._text = QTextEdit(self)
        self._text.setReadOnly(True)
        self._text.setPlaceholderText("No detail available.")
        layout.addWidget(self._text, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        buttons.button(QDialogButtonBox.Close).clicked.connect(self.close)
        layout.addWidget(buttons)

    def set_result(self, *, summary: str, detail_text: str) -> None:
        self._summary.setText(summary or "No result selected.")
        self._text.setPlainText(detail_text or "")

class ResultsTab(QWidget):
    """Unified Results / Viewer tab."""

    # [P313H] The old independent UI-side top-N (100) was removed: the
    # displayed population is now gated entirely by the backend's
    # display_candidate_subset (see _resolve_subset_candidate_limit in
    # design_run_stub.py, default 50) via subset_index membership in
    # _prepare_unified_rows. Backend and UI can no longer diverge.
    _PRIMER3_ROW_HEIGHT = 40
    _TABLE_COLUMNS = [
        ("select", ""),
        ("final_rank_display", "Rank"),
        ("selection_score_display", "Score"),
        ("target_display", "Target"),
        ("tile_display", "Tile"),
        ("probe_pair_display", "Probe Pair"),
        ("metrics_display", "Metrics"),
        ("structure_qc_display", "Structure QC"),
    ]
    _TABLE_SORT_KINDS = {
        "final_rank_display": SORT_NUMBER,
        "selection_score_display": SORT_NUMBER,
        "target_display": SORT_TEXT,
        "tile_display": SORT_NUMBER,
        "probe_pair_display": SORT_TEXT,
        "metrics_display": SORT_TEXT,
        "structure_qc_display": SORT_TEXT,
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._run_context: dict[str, object] = {}
        self._history_db_path: str = ""
        # [P317-1] When set (non-empty), refresh_results() must not overwrite
        # _history_db_path with the auto-resolved default -- see
        # set_history_context()/_apply_auto_history_db_path().
        self._explicit_history_db_path: str = ""
        self._run_id: str = ""
        self._engine_filter: str = ""
        self._rows: list[dict[str, Any]] = []
        self._annotation_rows_by_target: dict[str, list[dict[str, Any]]] = {}
        self._detail_dialog: ResultDetailDialog | None = None
        self._auto_refreshed_on_first_activation = False
        self._last_sort_column = -1
        self._last_sort_order = Qt.AscendingOrder
        self._build_ui()
        self._apply_auto_context()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(8)

        splitter = QSplitter(Qt.Vertical, self)
        splitter.setChildrenCollapsible(False)
        root_layout.addWidget(splitter, 1)

        top_panel = QWidget(splitter)
        top_layout = QVBoxLayout(top_panel)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(8)

        results_group = QGroupBox("Results", top_panel)
        results_layout = QVBoxLayout(results_group)
        results_layout.setContentsMargins(10, 10, 10, 10)
        results_layout.setSpacing(8)

        controls_layout = QHBoxLayout()
        controls_layout.setSpacing(8)

        self._history_db_path_edit = QLineEdit(results_group)
        self._history_db_path_edit.setReadOnly(True)
        self._history_db_path_edit.setPlaceholderText("History DB path (auto)")
        controls_layout.addWidget(QLabel("History DB:", results_group))
        controls_layout.addWidget(self._history_db_path_edit, 3)

        self._run_id_edit = QLineEdit(results_group)
        self._run_id_edit.setPlaceholderText("Run ID")
        controls_layout.addWidget(QLabel("Run ID:", results_group))
        controls_layout.addWidget(self._run_id_edit, 2)


        self._refresh_button = QPushButton("Refresh", results_group)
        self._refresh_button.clicked.connect(self.refresh_results)
        controls_layout.addWidget(self._refresh_button)

        self._saved_runs_button = QPushButton("Saved Results...", results_group)
        self._saved_runs_button.clicked.connect(self._open_saved_runs_dialog)
        controls_layout.addWidget(self._saved_runs_button)

        self._check_all_button = QPushButton("Check all displayed", results_group)
        self._check_all_button.clicked.connect(self._check_all_displayed)

        self._clear_checks_button = QPushButton("Clear checks", results_group)
        self._clear_checks_button.clicked.connect(self._clear_all_checks)
        self._top_x_spin = QSpinBox(results_group)
        self._top_x_spin.setRange(1, 999999)
        self._top_x_spin.setValue(10)
        self._top_x_spin.setFixedWidth(72)
        self._top_x_spin.setPrefix("")
        self._top_x_spin.setSuffix("")

        self._select_top_x_button = QPushButton("Check top rows", results_group)
        self._export_button = QPushButton("Export...", results_group)
        self._export_button.clicked.connect(self._open_export_dialog)
        self._select_top_x_button.clicked.connect(self._select_top_x_displayed)

        results_layout.addLayout(controls_layout)

        self._summary_label = QLabel(
            "No results loaded. History DB and Run ID are resolved automatically. Click Refresh to reload.",
            results_group,
        )
        self._summary_label.setWordWrap(True)
        results_layout.addWidget(self._summary_label)

        self._checked_summary_label = QLabel("Checked rows: 0", results_group)
        self._checked_summary_label.setWordWrap(True)
        self._checked_summary_row = QHBoxLayout()
        self._checked_summary_row.setSpacing(8)
        self._checked_summary_row.addWidget(self._checked_summary_label, 1)
        self._checked_summary_row.addWidget(self._check_all_button)
        self._checked_summary_row.addWidget(self._clear_checks_button)
        self._checked_summary_row.addWidget(self._top_x_spin)
        self._checked_summary_row.addWidget(self._select_top_x_button)
        results_layout.addLayout(self._checked_summary_row)

        self._table = QTableWidget(results_group)
        self._apply_table_columns()
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.itemSelectionChanged.connect(self._update_viewer_from_selection)
        self._table.itemChanged.connect(self._on_table_item_changed)
        self._table.itemDoubleClicked.connect(self._open_detail_dialog_from_item)
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._sort_results_by_column)
        results_layout.addWidget(self._table, 1)
        self._export_row = QHBoxLayout()
        self._export_row.setContentsMargins(0, 2, 0, 2)
        self._export_row.addStretch(1)
        self._export_row.addWidget(self._export_button)
        results_layout.addLayout(self._export_row)

        top_layout.addWidget(results_group, 1)

        bottom_panel = QWidget(splitter)
        bottom_layout = QVBoxLayout(bottom_panel)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)

        viewer_group = QGroupBox("Graphical Viewer", bottom_panel)
        viewer_layout = QVBoxLayout(viewer_group)
        viewer_layout.setContentsMargins(10, 10, 10, 10)
        viewer_layout.setSpacing(6)

        self._viewer_summary = QLabel(
            "Select a result row to inspect the target minimap and DNA/RNA hybridization view.",
            viewer_group,
        )
        self._viewer_summary.setWordWrap(True)
        viewer_layout.addWidget(self._viewer_summary)

        self._viewer_splitter = QSplitter(Qt.Vertical, viewer_group)
        self._viewer_splitter.setChildrenCollapsible(False)

        self._minimap_widget = ResultsMinimapWidget(self._viewer_splitter)
        self._minimap_widget.candidateClicked.connect(self._select_row_from_minimap_candidate)
        self._base_viewer_widget = ResultsBaseViewerWidget(self._viewer_splitter)

        self._viewer_splitter.addWidget(self._minimap_widget)
        self._viewer_splitter.addWidget(self._base_viewer_widget)
        # [P1B_VIEWER_SPACING] begin: reduce excessive initial height below the legend
        self._viewer_splitter.setSizes([92, 208])
        # [P1B_VIEWER_SPACING] end

        viewer_layout.addWidget(self._viewer_splitter, 1)
        bottom_layout.addWidget(viewer_group, 1)

        splitter.addWidget(top_panel)
        splitter.addWidget(bottom_panel)
        splitter.setSizes([420, 320])


    def _apply_table_columns(self) -> None:
        self._table.setColumnCount(len(self._TABLE_COLUMNS))
        self._table.setHorizontalHeaderLabels([label for _, label in self._TABLE_COLUMNS])

    def _read_primer3_rows(self, history_db_path: str, run_id: str) -> list[dict[str, Any]]:
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return []

        def decorate_probe_pair_sequences(record: dict[str, Any]) -> None:
            left_probe = str(record.get("left_probe_seq") or "")
            right_probe = str(record.get("right_probe_seq") or "")
            left_aug = str(record.get("left_augmented_seq") or "")
            right_aug = str(record.get("right_augmented_seq") or "")

            p1_full = left_aug or left_probe
            p2_full = right_aug or right_probe
            spacer_len = 2

            if left_probe and left_aug.startswith(left_probe):
                suffix = left_aug[len(left_probe):]
                p1_full = left_probe + (suffix[:spacer_len].lower() + suffix[spacer_len:] if len(suffix) >= spacer_len else suffix.lower())

            if right_probe and right_aug.endswith(right_probe):
                prefix = right_aug[: len(right_aug) - len(right_probe)]
                p2_full = ((prefix[:-spacer_len] + prefix[-spacer_len:].lower()) if len(prefix) >= spacer_len else prefix.lower()) + right_probe

            record["p1_display_full"] = p1_full
            record["p2_display_full"] = p2_full
            record["probe_pair_display"] = f"P1: {p1_full}\nP2: {p2_full}"

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if run_db_path.exists():
            connection = sqlite3.connect(str(run_db_path))
            connection.row_factory = sqlite3.Row
            try:
                table_row = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_primer3_eval'"
                ).fetchone()
                if table_row is not None:
                    rows = connection.execute(
                        """
                        SELECT
                            e.candidate_id,
                            e.target_id,
                            t.target_name AS target_name,
                            e.pair_scope,
                            e.primer3_penalty,
                            e.eval_status,
                            e.eval_message,
                            e.screen_pass,
                            e.primer3_profile_id,
                            e.left_probe_seq,
                            e.right_probe_seq,
                            e.left_augmented_seq,
                            e.right_augmented_seq,
                            e.base_left_tm,
                            e.base_right_tm,
                            c.left_start_1based,
                            c.left_end_1based,
                            c.right_start_1based,
                            c.right_end_1based,
                            c.gap_start_1based,
                            c.gap_end_1based,
                            c.left_len_nt,
                            c.right_len_nt,
                            c.left_gc_fraction,
                            c.right_gc_fraction
                        FROM candidate_primer3_eval AS e
                        LEFT JOIN child_candidate AS c
                          ON c.candidate_id = e.candidate_id
                        LEFT JOIN target_input AS t
                          ON t.target_id = e.target_id
                        ORDER BY
                            CAST(COALESCE(e.primer3_penalty, 0) AS REAL) ASC,
                            e.candidate_id ASC
                        """
                    ).fetchall()
                    normalized: list[dict[str, Any]] = []
                    for row in rows:
                        record = dict(row)
                        record["run_id"] = run_id
                        record["source_file"] = str(run_db_path)
                        record["output_dir"] = str(output_dir)
                        decorate_probe_pair_sequences(record)
                        normalized.append(record)
                    return normalized
            finally:
                connection.close()

        return []

    def _read_run_context_payload(self, history_db_path: str, run_id: str) -> dict[str, object]:
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return {}

        run_context_path = Path(output_dir) / "run_context.json"
        if not run_context_path.exists():
            return {}

        try:
            payload = json.loads(run_context_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

        return payload if isinstance(payload, dict) else {}

    def _read_candidate_scores(
        self, history_db_path: str, run_id: str
    ) -> tuple[dict[str, dict[str, Any]], bool]:
        """[P313/P314] Reads the weighted_score_v1 results computed by
        design_run_stub.py's _select_qc_candidate_subset /
        _update_candidate_score_structure_result and persisted to the
        run-specific candidate_score table. This replaces the old
        UI-side-only, never-persisted _compute_final_penalty system.

        Returns (rows_by_candidate_id, table_exists). table_exists
        distinguishes "this is a legacy (pre-P313) run with no
        candidate_score table at all" from "this is a weighted_score_v1 run
        that happens to have zero eligible candidates" -- callers must not
        conflate the two (see P314C: legacy runs must still display their
        candidates via the pre-P313 primer3_penalty ranking path, not be
        shown as having 0 candidates).
        """
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return {}, False

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return {}, False

        connection = sqlite3.connect(str(run_db_path))
        connection.row_factory = sqlite3.Row
        try:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_score'"
            ).fetchone()
            if exists is None:
                return {}, False

            rows = connection.execute(
                """
                SELECT
                    candidate_id,
                    target_id,
                    eligible_for_ranking,
                    selection_score,
                    structure_adjusted_score,
                    structure_status,
                    tm_component_score,
                    primer3_component_score,
                    repeat_component_score,
                    structure_component_score,
                    component_weights_json,
                    normalization_params_json,
                    score_contract_version
                FROM candidate_score
                """
            ).fetchall()
            result: dict[str, dict[str, Any]] = {}
            for row in rows:
                candidate_id = str(row["candidate_id"] or "").strip()
                if not candidate_id:
                    continue
                record = dict(row)
                try:
                    record["component_weights"] = json.loads(record.get("component_weights_json") or "{}")
                except Exception:
                    record["component_weights"] = {}
                result[candidate_id] = record
            return result, True
        finally:
            connection.close()

    def _read_display_subset_index(self, history_db_path: str, run_id: str) -> dict[str, dict[str, Any]]:
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return {}

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return {}

        connection = sqlite3.connect(str(run_db_path))
        connection.row_factory = sqlite3.Row
        try:
            exists = connection.execute(
                """
                SELECT 1
                FROM sqlite_master
                WHERE type='table' AND name='display_candidate_subset'
                """
            ).fetchone()
            if exists is None:
                return {}

            rows = connection.execute(
                """
                SELECT
                    candidate_id,
                    target_id,
                    rank_index,
                    tile_start_1based,
                    tile_end_1based,
                    selection_reason
                FROM display_candidate_subset
                ORDER BY
                    CAST(COALESCE(rank_index, 0) AS INTEGER) ASC,
                    candidate_id ASC
                """
            ).fetchall()
            return {
                str(row["candidate_id"] or "").strip(): dict(row)
                for row in rows
                if str(row["candidate_id"] or "").strip()
            }
        finally:
            connection.close()

    # [P313] _compute_structure_qc_penalty / _compute_final_penalty /
    # _compute_penalty_breakdown were removed: this UI-side-only scoring
    # system (a) added raw values of mismatched units together, (b) assumed
    # an undocumented "GC 50% is ideal" target with no basis in any
    # parameter, (c) had a structure-quality term that was silently always 0
    # (it read detail_json keys the adapters never wrote -- confirmed via
    # real run_history data, see docs/phase1_audit_P313A_P313B.md), and
    # (d) was never persisted anywhere, so it could not be reproduced from a
    # saved run. It is replaced by the weighted_score_v1 contract computed
    # once in design_run_stub.py and read back via _read_candidate_scores.

    def _read_single_structure_map(self, history_db_path: str, run_id: str) -> dict[str, dict[str, dict[str, Any]]]:
        try:
            rows = list_full_probe_single_structure_qc(
                history_db_path,
                run_id=run_id,
                engine=self._engine_filter or None,
            )
        except Exception:
            return {}

        result: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            probe_id = str(row.get("probe_id") or "")
            candidate_id = ""
            side = ""

            if probe_id.endswith("::P1"):
                candidate_id = probe_id[:-4]
                side = "P1"
            elif probe_id.endswith("::P2"):
                candidate_id = probe_id[:-4]
                side = "P2"
            elif probe_id.endswith(":P1"):
                candidate_id = probe_id[:-3]
                side = "P1"
            elif probe_id.endswith(":P2"):
                candidate_id = probe_id[:-3]
                side = "P2"
            else:
                continue

            candidate_id = candidate_id.strip()
            side = side.strip()
            if not candidate_id or side not in {"P1", "P2"}:
                continue
                continue
            result.setdefault(candidate_id, {})[side] = dict(row)
        return result

    def _default_history_db_path(self) -> str:
        return str((default_run_history_store_dir() / "run_history.sqlite3").expanduser().resolve(strict=False))

    def _read_target_sequence_map(self, history_db_path: str, run_id: str) -> dict[str, str]:
        def _history_run_target_sequences() -> dict[str, str]:
            return {
                str(row.get("target_id") or "").strip(): str(row.get("sequence") or "").strip().upper().replace("T", "U")
                for row in self._read_run_targets(history_db_path, run_id)
                if str(row.get("target_id") or "").strip() and str(row.get("sequence") or "").strip()
            }

        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return _history_run_target_sequences()

        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return _history_run_target_sequences()

        connection = sqlite3.connect(str(run_db_path))
        connection.row_factory = sqlite3.Row
        try:
            table_row = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='target_input'"
            ).fetchone()
            if table_row is None:
                return _history_run_target_sequences()

            info_rows = connection.execute("PRAGMA table_info(target_input)").fetchall()
            cols = {str(r[1]) for r in info_rows}
            seq_candidates = [
                "target_sequence",
                "sequence",
                "rna_sequence",
                "target_seq",
                "transcript_sequence",
            ]
            seq_col = next((c for c in seq_candidates if c in cols), "")
            if not seq_col:
                return _history_run_target_sequences()

            rows = connection.execute(
                f"SELECT target_id, {seq_col} AS seq FROM target_input"
            ).fetchall()
            result: dict[str, str] = {}
            for row in rows:
                target_id = str(row["target_id"] or "").strip()
                seq = str(row["seq"] or "").strip().upper()
                if target_id and seq:
                    result[target_id] = seq.replace("T", "U")
            return result or _history_run_target_sequences()
        finally:
            connection.close()


    def _read_run_targets(self, history_db_path: str, run_id: str) -> list[dict[str, str]]:
        run_id = str(run_id or "").strip()
        if not run_id:
            return []

        db_path = Path(history_db_path).expanduser()
        if not db_path.exists():
            return []

        rows: list[dict[str, str]] = []
        with sqlite3.connect(str(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                '''
                SELECT rt.target_id, rt.target_name, rt.sequence
                FROM run_target rt
                JOIN run r ON rt.run_pk = r.run_pk
                WHERE r.run_id = ?
                ORDER BY rt.run_target_pk
                ''',
                (run_id,),
            )
            for rec in cur.fetchall():
                rows.append(
                    {
                        "target_id": str(rec["target_id"] or "").strip(),
                        "target_name": str(rec["target_name"] or "").strip(),
                        "sequence": str(rec["sequence"] or "").strip(),
                    }
                )
        return rows

    def _build_viewer_payload(self, record: dict[str, Any]) -> dict[str, Any]:
        target_id = str(record.get("target_id") or "").strip()
        target_full = str(self._target_sequence_map.get(target_id) or "").upper().replace("T", "U")

        tile_start = self._coerce_int(record.get("tile_start_1based")) or 1
        tile_end = self._coerce_int(record.get("tile_end_1based")) or tile_start

        left_start = self._coerce_int(record.get("left_start_1based")) or tile_start
        left_end = self._coerce_int(record.get("left_end_1based")) or left_start
        right_start = self._coerce_int(record.get("right_start_1based")) or tile_end
        right_end = self._coerce_int(record.get("right_end_1based")) or right_start

        # [P0090] begin: viewer window is centered on probe gap, not tile bounds
        gap_left = left_end + 1
        gap_right = right_start - 1
        if gap_left <= gap_right:
            gap_center = (gap_left + gap_right) // 2
        else:
            # Adjacent / overlapping edge case: use midpoint between arm ends
            gap_center = (left_end + right_start) // 2

        flank_nt = 60

        if target_full:
            window_start = max(1, gap_center - flank_nt)
            window_end = min(len(target_full), gap_center + flank_nt)
            window_seq = target_full[window_start - 1:window_end]
        else:
            window_start = max(1, gap_center - flank_nt)
            window_end = gap_center + flank_nt
            span = max(1, window_end - window_start + 1)
            window_seq = "N" * span
        # [P0090] end

        left_probe = str(record.get("left_probe_seq") or "").upper().replace("U", "T")
        right_probe = str(record.get("right_probe_seq") or "").upper().replace("U", "T")
        left_aug = str(record.get("left_augmented_seq") or "").upper().replace("U", "T")
        right_aug = str(record.get("right_augmented_seq") or "").upper().replace("U", "T")

        # [P0088] begin: payload extraction must match P0086 design assembly
        # P1(left)  = adaptor_5p + left_probe
        # P2(right) = right_probe + adaptor_3p
        p1_prefix = left_aug[:-len(left_probe)] if left_probe and left_aug.endswith(left_probe) else ""
        p2_suffix = right_aug[len(right_probe):] if right_probe and right_aug.startswith(right_probe) else ""

        spacer_len = 2

        # P1 prefix = adaptor + spacer
        p1_adapter = p1_prefix[:-spacer_len] if len(p1_prefix) >= spacer_len else ""
        p1_spacer = p1_prefix[-spacer_len:] if len(p1_prefix) >= spacer_len else p1_prefix

        # P2 suffix = spacer + adaptor
        p2_spacer = p2_suffix[:spacer_len]
        p2_adapter = p2_suffix[spacer_len:]
        # [P0088] end

        payload = {
            # [P1A_TARGET_RANK] begin: carry display-oriented metadata into the base viewer payload
            "candidate_id": str(record.get("candidate_id") or ""),
            "final_rank_display": str(record.get("final_rank_display") or record.get("final_rank") or ""),
            "target_display": str(record.get("target_display") or target_id),
            "target_id": target_id,
            # [P1A_TARGET_RANK] end
            "target_window_seq_rna": window_seq,
            "target_window_start_1based": window_start,
            "target_window_end_1based": window_end,
            "tile_start_1based": tile_start,
            "tile_end_1based": tile_end,
            "p1_full_seq_dna": left_aug or left_probe,
            "p2_full_seq_dna": right_aug or right_probe,
            "p1_arm_seq_dna": left_probe,
            "p2_arm_seq_dna": right_probe,
            "p1_spacer_seq_dna": p1_spacer,
            "p2_spacer_seq_dna": p2_spacer,
            "p1_adapter_seq_dna": p1_adapter,
            "p2_adapter_seq_dna": p2_adapter,
            "selected_adaptor_pair_name": (
                str(self._run_context.get("selected_adaptor_pair_name") or "").strip()
                or (
                    str((self._run_context.get("selected_adaptor_pair") or {}).get("pair_name") or "").strip()
                    if isinstance(self._run_context.get("selected_adaptor_pair"), dict)
                    else ""
                )
            ),
            "selected_adaptor_pair_id": str(self._run_context.get("selected_adaptor_pair_id") or "").strip(),
            "adapter_library_id": str(self._run_context.get("adapter_library_id") or "").strip(),
            "adaptor_5p_asset_id": (
                str((self._run_context.get("selected_adaptor_pair") or {}).get("adaptor_5p_asset_id") or "").strip()
                if isinstance(self._run_context.get("selected_adaptor_pair"), dict)
                else ""
            ),
            "adaptor_3p_asset_id": (
                str((self._run_context.get("selected_adaptor_pair") or {}).get("adaptor_3p_asset_id") or "").strip()
                if isinstance(self._run_context.get("selected_adaptor_pair"), dict)
                else ""
            ),
            "p1_arm_target_start": self._coerce_int(record.get("left_start_1based")) or tile_start,
            "p1_arm_target_end": self._coerce_int(record.get("left_end_1based")) or tile_start,
            "p2_arm_target_start": self._coerce_int(record.get("right_start_1based")) or tile_end,
            "p2_arm_target_end": self._coerce_int(record.get("right_end_1based")) or tile_end,
        }
        return payload

    def _coerce_int(self, value: Any) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except Exception:
            return None

    def _optional_float(self, value: Any) -> float | None:
        try:
            if value is None or value == "":
                return None
            return float(value)
        except Exception:
            return None

    def _fmt_opt(self, value: float | None, digits: int = 1) -> str:
        if value is None:
            return "N/A"
        return f"{value:.{digits}f}"

    def _subset_rank_order_is_valid(
        self,
        ranked_rows: list[dict[str, Any]],
        subset_index: dict[str, dict[str, Any]],
    ) -> bool:
        """Return True only when persisted display subset ranks are a safe
        ordering source for the exact rows being displayed.

        Older runs may lack rank_index, contain duplicate/gapped rank_index
        values, or may have been manually/partially edited. In that case
        Results falls back to the historical deterministic ordering instead of
        inventing or relabeling ranks.
        """
        if not ranked_rows:
            return False

        seen: set[int] = set()
        for row in ranked_rows:
            candidate_id = str(row.get("candidate_id") or "").strip()
            subset_meta = subset_index.get(candidate_id)
            if not subset_meta:
                return False
            rank_index = self._coerce_int(subset_meta.get("rank_index"))
            if rank_index is None or rank_index <= 0 or rank_index in seen:
                return False
            seen.add(rank_index)
        return seen == set(range(1, len(ranked_rows) + 1))

    def _subset_rank_sort_key(
        self,
        row: dict[str, Any],
        subset_index: dict[str, dict[str, Any]],
    ) -> tuple[int, str]:
        candidate_id = str(row.get("candidate_id") or "").strip()
        rank_index = self._coerce_int(subset_index.get(candidate_id, {}).get("rank_index"))
        return (int(rank_index or 0), candidate_id)

    def _prepare_unified_rows(
        self,
        primer3_rows: list[dict[str, Any]],
        subset_index: dict[str, dict[str, Any]],
        qc_map: dict[str, dict[str, dict[str, Any]]],
        candidate_scores: dict[str, dict[str, Any]] | None = None,
        candidate_score_table_exists: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """[P314C] `candidate_score_table_exists=False` means this run
        predates P313 (no weighted_score_v1 data exists for it at all) --
        such runs must still show their candidates, ranked the way they
        always were (ascending primer3_penalty), with the Score column
        marked "Legacy" rather than silently returning zero rows. Past runs
        are never retroactively scored under weighted_score_v1 -- their
        original design_defaults_snapshot.scoring did not necessarily even
        contain the parameters the v1 contract needs.
        """
        candidate_scores = candidate_scores or {}
        completed_rows = [dict(row) for row in primer3_rows if str(row.get("eval_status") or "") == "completed"]

        ranked: list[dict[str, Any]] = []
        for row in completed_rows:
            left_start = self._coerce_int(row.get("left_start_1based"))
            left_end = self._coerce_int(row.get("left_end_1based"))
            right_start = self._coerce_int(row.get("right_start_1based"))
            right_end = self._coerce_int(row.get("right_end_1based"))
            starts = [v for v in (left_start, right_start) if v is not None]
            ends = [v for v in (left_end, right_end) if v is not None]
            tile_start = min(starts) if starts else None
            tile_end = max(ends) if ends else None
            row["tile_start_1based"] = tile_start
            row["tile_end_1based"] = tile_end

            # [P1A_TARGET_RANK] begin: preserve full target display name without token truncation
            target_display = str(row.get("target_name") or row.get("target_id") or "").strip()
            row["target_display"] = target_display or str(row.get("target_id") or "")
            # [P1A_TARGET_RANK] end

            left_tm = self._optional_float(row.get("base_left_tm"))
            right_tm = self._optional_float(row.get("base_right_tm"))
            left_gc = self._optional_float(row.get("left_gc_fraction"))
            right_gc = self._optional_float(row.get("right_gc_fraction"))
            left_len = self._optional_float(row.get("left_len_nt"))
            right_len = self._optional_float(row.get("right_len_nt"))

            dtm = abs(left_tm - right_tm) if left_tm is not None and right_tm is not None else None
            row["tile_display"] = (
                f"{tile_start}-{tile_end}\ndTm: {self._fmt_opt(dtm, 2)}"
                if tile_start is not None and tile_end is not None
                else f"N/A\ndTm: {self._fmt_opt(dtm, 2)}"
            )
            row["metrics_display"] = (
                f"P1: Len: {self._fmt_opt(left_len, 0)} / Tm: {self._fmt_opt(left_tm)} / GC%: {self._fmt_opt(None if left_gc is None else left_gc*100.0, 0)}\n"
                f"P2: Len: {self._fmt_opt(right_len, 0)} / Tm: {self._fmt_opt(right_tm)} / GC%: {self._fmt_opt(None if right_gc is None else right_gc*100.0, 0)}"
            )

            qc_entry = qc_map.get(str(row.get("candidate_id") or ""), {})
            def qc_line(side: str) -> str:
                rec = qc_entry.get(side, {})
                if not rec:
                    return f"{side}: N/A"
                detail = rec.get("detail_json") or {}
                mfe = rec.get("mfe_kcal_mol")
                if mfe is None:
                    mfe = detail.get("energy_kcal_mol")
                paired_fraction = rec.get("paired_fraction")
                structure = str(rec.get("structure_dot_bracket") or detail.get("structure_dot_bracket") or "")
                if paired_fraction is None and structure:
                    paired = sum(1 for ch in structure if ch in "()")
                    paired_fraction = paired / float(len(structure)) if structure else None
                stem = rec.get("max_stem_bp")
                if (stem is None or stem == 0) and structure:
                    current = 0
                    maxstem = 0
                    for ch in structure:
                        if ch in "()":
                            current += 1
                            maxstem = max(maxstem, current)
                        else:
                            current = 0
                    stem = maxstem
                return (
                    f"{side}: MFE {self._fmt_opt(self._optional_float(mfe))} / "
                    f"Paired {self._fmt_opt(None if paired_fraction is None else float(paired_fraction)*100.0, 0)}% / "
                    f"Stem {int(stem or 0)}"
                )

            row["structure_qc_display"] = f"{qc_line('P1')}\n{qc_line('P2')}" if qc_entry else ""

            candidate_id = str(row.get("candidate_id") or "").strip()
            subset_meta = subset_index.get(candidate_id)
            if subset_meta is None:
                continue

            if candidate_score_table_exists:
                # [P313/P314] New run: selection_score (design_run_stub.py's
                # weighted_score_v1, Tm+Primer3+Repeat only) is the sole
                # source of truth for Rank/default order -- it's exactly
                # what determined this candidate's subset membership.
                # structure_adjusted_score (if structure_status=="completed")
                # is supplementary only; it never reorders anything here.
                score_entry = candidate_scores.get(candidate_id)
                if score_entry is None or int(score_entry.get("eligible_for_ranking") or 0) != 1:
                    continue
                selection_score = self._optional_float(score_entry.get("selection_score"))
                if selection_score is None:
                    continue

                row["is_legacy_score"] = False
                row["selection_reason"] = str(subset_meta.get("selection_reason") or "")
                row["tile_start_1based"] = self._coerce_int(subset_meta.get("tile_start_1based")) or row.get("tile_start_1based")
                row["tile_end_1based"] = self._coerce_int(subset_meta.get("tile_end_1based")) or row.get("tile_end_1based")
                row["selection_score"] = round(selection_score, 4)
                row["structure_adjusted_score"] = self._optional_float(score_entry.get("structure_adjusted_score"))
                row["structure_status"] = str(score_entry.get("structure_status") or "not_requested")
                row["score_contract_version"] = str(score_entry.get("score_contract_version") or "")
                row["tm_component_score"] = self._optional_float(score_entry.get("tm_component_score"))
                row["primer3_component_score"] = self._optional_float(score_entry.get("primer3_component_score"))
                row["repeat_component_score"] = self._optional_float(score_entry.get("repeat_component_score"))
                row["structure_component_score"] = self._optional_float(score_entry.get("structure_component_score"))
                row["component_weights"] = dict(score_entry.get("component_weights") or {})
            else:
                # [P314C] Legacy (pre-P313) run: no candidate_score data
                # exists and none is computed retroactively (the original
                # design_defaults_snapshot.scoring for this run may not even
                # contain the parameters weighted_score_v1 needs). Fall back
                # to the pre-P313 ranking population/ordering: gated only by
                # subset_index membership, ordered by raw primer3_penalty.
                row["is_legacy_score"] = True
                row["selection_reason"] = str(subset_meta.get("selection_reason") or "")
                row["tile_start_1based"] = self._coerce_int(subset_meta.get("tile_start_1based")) or row.get("tile_start_1based")
                row["tile_end_1based"] = self._coerce_int(subset_meta.get("tile_end_1based")) or row.get("tile_end_1based")
                row["selection_score"] = None
                row["structure_adjusted_score"] = None
                row["structure_status"] = "legacy_run"
                row["score_contract_version"] = ""

            ranked.append(row)

        rank_order_source = ""
        if self._subset_rank_order_is_valid(ranked, subset_index):
            # C2-FIX: display_candidate_subset.rank_index is the persisted
            # final display/selection rank for both historical and modern
            # runs. Preserve it exactly whenever it is complete, positive,
            # and unique for the displayed row set.
            ranked.sort(key=lambda r: self._subset_rank_sort_key(r, subset_index))
            rank_order_source = "display_candidate_subset.rank_index"
        elif candidate_score_table_exists:
            # [P313/P314] Default sort contract: eligible_for_ranking is
            # already enforced by the `continue` above, so this is
            # selection_score DESC, candidate_id ASC -- identical to the
            # criteria that actually produced the subset in
            # design_run_stub.py's _select_qc_candidate_subset.
            ranked.sort(
                key=lambda r: (
                    -(float(r.get("selection_score") or 0.0)),
                    str(r.get("candidate_id") or ""),
                )
            )
            rank_order_source = "selection_score_desc_fallback"
        else:
            # [P314C] Pre-P313 behavior: ascending primer3_penalty.
            ranked.sort(
                key=lambda r: (
                    float(r.get("primer3_penalty") or 0.0),
                    str(r.get("candidate_id") or ""),
                )
            )
            rank_order_source = "legacy_primer3_penalty_fallback"

        for final_rank, row in enumerate(ranked, start=1):
            row["final_rank"] = final_rank
            row["final_rank_display"] = str(final_rank)
            if row.get("is_legacy_score"):
                row["selection_score_display"] = "Legacy"
            elif row.get("selection_score") is None:
                row["selection_score_display"] = "N/A"
            else:
                row["selection_score_display"] = self._fmt_opt(row.get("selection_score"), 2)

        return ranked, {
            "raw_count_all_statuses": len(primer3_rows),
            "raw_count": len(completed_rows),
            "group_count": len(ranked),
            "display_count": len(ranked),
            "is_legacy_run": not candidate_score_table_exists,
            "rank_order_source": rank_order_source,
        }

    def _resolve_run_setup_tab(self):
        candidate = self.parent()
        while candidate is not None:
            tab = getattr(candidate, "_run_setup_tab", None)
            if tab is not None:
                return tab
            candidate = candidate.parent()
        return None

    def _resolve_auto_run_id(self) -> str:
        run_setup_tab = self._resolve_run_setup_tab()
        if run_setup_tab is not None:
            for attr_name in ("_active_design_run_id", "_last_design_run_id", "_last_saved_run_id"):
                value = str(getattr(run_setup_tab, attr_name, "") or "").strip()
                if value:
                    return value

        latest_record = get_latest_run_record(self._history_db_path, preferred_statuses=("completed",))
        value = str(latest_record.get("run_id") or "").strip()
        if value:
            return value
        return self._run_id


    def _apply_auto_history_db_path(self) -> None:
        # [P317-1] Explicit callback (Saved Runs / Restore Targets) for
        # "give me the default history DB regardless of any prior explicit
        # context" -- clears the explicit override so refresh_results()
        # doesn't fight it.
        self._explicit_history_db_path = ""
        self._history_db_path = self._default_history_db_path()
        self._history_db_path_edit.setText(self._history_db_path)

    def _apply_auto_context(self) -> None:
        self._explicit_history_db_path = ""
        self._history_db_path = self._default_history_db_path()
        self._history_db_path_edit.setText(self._history_db_path)
        auto_run_id = self._resolve_auto_run_id()
        if auto_run_id:
            self._run_id = auto_run_id
            self._run_id_edit.setText(self._run_id)


    def on_tab_activated(self) -> None:
        if self._auto_refreshed_on_first_activation:
            return
        self._auto_refreshed_on_first_activation = True
        self.refresh_results()

    def load_run_id_for_display(self, run_id: str, *, refresh_now: bool = True) -> None:
        run_id = str(run_id or "").strip()
        if run_id:
            self._run_id = run_id
            self._run_id_edit.setText(run_id)
        if refresh_now:
            self.refresh_results()


    def _restore_targets_from_saved_run(self) -> None:
        self._apply_auto_history_db_path()
        dialog = SavedRunsDialog(self, history_db_path=self._history_db_path)
        if not dialog.exec_():
            return

        run_id = str(dialog.selected_run_id() or "").strip()
        if not run_id:
            return

        target_rows = self._read_run_targets(self._history_db_path, run_id)
        if not target_rows:
            QMessageBox.information(
                self,
                "Restore Targets",
                f"No target rows were found for run_id={run_id}.",
            )
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Restore Targets")
        box.setText(
            f"Append {len(target_rows)} target(s) from run_id={run_id} to the current target list?"
        )
        append_button = box.addButton("Append to current targets", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec_()

        if box.clickedButton() is not append_button:
            return

        main_window = self.window()
        restore_method = getattr(main_window, "restore_targets_from_run", None)
        if callable(restore_method):
            restore_method(target_rows, mode="append")

    def _open_saved_runs_dialog(self) -> None:
        self._apply_auto_history_db_path()
        dialog = SavedRunsDialog(self, history_db_path=self._history_db_path)
        if not dialog.exec_():
            return

        action = str(dialog.selected_action() or "set_run_id").strip().lower()

        if action == "append_targets":
            run_ids = dialog.selected_run_ids()
            if not run_ids:
                return

            target_rows: list[dict[str, str]] = []
            empty_run_ids: list[str] = []
            for run_id in run_ids:
                rows = self._read_run_targets(self._history_db_path, run_id)
                if rows:
                    target_rows.extend(rows)
                else:
                    empty_run_ids.append(run_id)
            if not target_rows:
                QMessageBox.information(
                    self,
                    "Append Targets",
                    "No target rows were found for the checked run(s).",
                )
                return

            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("Append Targets")
            message = (
                f"Append {len(target_rows)} target(s) from "
                f"{len(run_ids)} checked run(s) to the current target list?"
            )
            if empty_run_ids:
                message += "\n\nNo target rows were found for: " + ", ".join(empty_run_ids)
            box.setText(message)
            append_button = box.addButton("Append Targets", QMessageBox.AcceptRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.exec_()

            if box.clickedButton() is not append_button:
                return

            main_window = self.window()
            restore_method = getattr(main_window, "restore_targets_from_run", None)
            if callable(restore_method):
                restore_method(target_rows, mode="append")
            return

        run_id = str(dialog.selected_run_id() or "").strip()
        if not run_id:
            return
        self._run_id = run_id
        self._run_id_edit.setText(run_id)

    def set_history_context(self, *, history_db_path: str, run_id: str, engine: str = "") -> None:
        self._history_db_path = str(history_db_path or "").strip()
        # [P317-1] A non-empty explicit path must survive refresh_results();
        # an empty string means "no explicit path", so refresh_results()
        # falls back to the auto-resolved default as before.
        self._explicit_history_db_path = self._history_db_path
        self._run_id = str(run_id or "").strip()
        self._engine_filter = str(engine or "").strip()
        self._history_db_path_edit.setText(self._history_db_path)
        self._run_id_edit.setText(self._run_id)
        self.refresh_results()

    def _run_status_notice(self, history_db_path: str, run_id: str) -> str:
        statuses = []
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if output_dir:
            for filename, key in (("worker_status.json", "status"),
                                  ("run_identity.json", "run_status"),
                                  ("result_stub.json", "status")):
                path = Path(output_dir) / filename
                if not path.is_file():
                    continue
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(payload, dict) and payload.get("run_id", run_id) == run_id:
                    statuses.append(str(payload.get(key) or "").lower())
        try:
            with closing(sqlite3.connect(Path(history_db_path).expanduser().resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                record = conn.execute("SELECT run_status FROM run WHERE run_id=?", (run_id,)).fetchone()
                if record:
                    statuses.append(str(record[0] or "").lower())
        except sqlite3.Error:
            pass
        # Failed evidence takes precedence over stale intermediate 'completed' metadata.
        if "failed" in statuses:
            return "FAILED / incomplete run: retained rows are diagnostic evidence, not a finalized successful probe set. "
        if "completed" in statuses:
            return ""
        return "Run status is not confirmed completed. "

    @staticmethod
    def _format_result_outcome_notice(payload: dict[str, Any]) -> str:
        if payload.get("result_outcome") == "no_suitable_probes":
            notice = "Completed run: no suitable probes met all configured selection requirements. "
        else:
            notice = ""
        structure_outcome = payload.get("structure_qc_outcome")
        if structure_outcome == "not_requested":
            notice += "Structure QC was not requested. "
        elif structure_outcome == "not_run" and payload.get("structure_qc_outcome_reason") == "no_selected_candidates":
            notice += "Structure QC was not run because no probes were selected. "
        elif structure_outcome == "not_completed":
            notice += "Requested Structure QC did not complete. "
        return notice

    def _result_outcome_notice(self, history_db_path: str, run_id: str) -> str:
        output_dir = get_run_output_dir(history_db_path, run_id=run_id)
        if not output_dir:
            return ""
        result_path = Path(output_dir) / "result_stub.json"
        if not result_path.is_file():
            return ""
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        return self._format_result_outcome_notice(payload) if isinstance(payload, dict) else ""

    @staticmethod
    def _result_order_description(stats: dict[str, Any]) -> str:
        if stats.get("is_legacy_run"):
            if stats.get("rank_order_source") == "display_candidate_subset.rank_index":
                return "displaying saved historical rank order"
            return "displaying legacy Primer3-penalty order"
        return "displaying score-ranked weighted-interval subset"

    def refresh_results(self) -> None:
        # [P317-1] Only auto-resolve the default history DB path when no
        # explicit path is currently active (set via set_history_context());
        # this preserves the existing default-path behavior for every real
        # caller today (on_tab_activated, the Saved Runs dialog, etc.),
        # which never sets an explicit path.
        if self._explicit_history_db_path:
            self._history_db_path = self._explicit_history_db_path
            self._history_db_path_edit.setText(self._history_db_path)
        else:
            self._apply_auto_history_db_path()
        self._history_db_path = self._history_db_path_edit.text().strip()
        requested_run_id = self._run_id_edit.text().strip()
        self._run_id = requested_run_id

        self._rows = []
        self._annotation_rows_by_target = {}
        self._apply_table_columns()
        self._table.setRowCount(0)
        self._update_checked_summary()
        self._update_viewer_from_selection()

        if not self._history_db_path:
            self._summary_label.setText("Resolved History DB path is empty.")
            return
        if not Path(self._history_db_path).expanduser().exists():
            self._summary_label.setText(f"Resolved History DB file not found: {self._history_db_path}")
            return

        def _try_load(run_id: str):
            run_id = str(run_id or "").strip()
            if not run_id:
                return None
            primer3_rows = self._read_primer3_rows(self._history_db_path, run_id)
            subset_index = self._read_display_subset_index(self._history_db_path, run_id)
            qc_map = self._read_single_structure_map(self._history_db_path, run_id)
            target_sequence_map = self._read_target_sequence_map(self._history_db_path, run_id)
            # [P313/P314C]
            candidate_scores, candidate_score_table_exists = self._read_candidate_scores(
                self._history_db_path, run_id
            )
            run_context = self._read_run_context_payload(self._history_db_path, run_id)
            annotation_rows = list_run_target_annotations(self._history_db_path, run_id=run_id)
            annotation_rows_by_target: dict[str, list[dict[str, Any]]] = {}
            for annotation_row in annotation_rows:
                target_id = str(annotation_row.get("target_id") or "").strip()
                if not target_id:
                    continue
                annotation_rows_by_target.setdefault(target_id, []).append(dict(annotation_row))
            rows, stats = self._prepare_unified_rows(
                primer3_rows, subset_index, qc_map, candidate_scores, candidate_score_table_exists
            )
            return {
                "run_id": run_id,
                "rows": rows,
                "stats": stats,
                "target_sequence_map": target_sequence_map,
                "run_context": run_context,
                "annotation_rows_by_target": annotation_rows_by_target,
            }

        active_result = None
        fallback_error = None

        if requested_run_id:
            try:
                active_result = _try_load(requested_run_id)
            except Exception as exc:
                fallback_error = exc

        if not requested_run_id and (active_result is None or not active_result.get("rows")):
            auto_run_id = str(self._resolve_auto_run_id() or "").strip()
            if auto_run_id and auto_run_id != requested_run_id:
                try:
                    fallback_result = _try_load(auto_run_id)
                    if fallback_result and fallback_result.get("rows"):
                        active_result = fallback_result
                        self._run_id = auto_run_id
                        self._run_id_edit.setText(auto_run_id)
                except Exception as exc:
                    if fallback_error is None:
                        fallback_error = exc

        if active_result is None:
            if requested_run_id:
                if fallback_error is not None:
                    self._summary_label.setText(f"Failed to load results: {fallback_error}")
                else:
                    self._summary_label.setText(
                        f"No selected candidate rows found for run_id={requested_run_id}."
                    )
            else:
                self._summary_label.setText("No active or recent Run ID could be resolved yet.")
            return

        self._run_id = str(active_result["run_id"] or "").strip()
        self._target_sequence_map = dict(active_result["target_sequence_map"] or {})
        self._run_context = dict(active_result.get("run_context") or {})
        self._annotation_rows_by_target = dict(active_result.get("annotation_rows_by_target") or {})
        self._rows = list(active_result["rows"] or [])
        stats = dict(active_result["stats"] or {})

        self._populate_table()
        status_notice = self._run_status_notice(self._history_db_path, self._run_id)

        if not self._rows:
            self._summary_label.setText(
                status_notice + self._result_outcome_notice(self._history_db_path, self._run_id)
                + f"No selected candidate rows found for run_id={self._run_id}."
            )
            return

        order_description = self._result_order_description(stats)
        self._summary_label.setText(
            status_notice + f"Loaded {stats.get('display_count', len(self._rows))} selected candidate rows "
            f"(all Primer3 rows total={stats.get('raw_count_all_statuses', stats.get('display_count', len(self._rows)))}); "
            f"{order_description} for run_id={self._run_id}."
        )
        self._table.selectRow(0)

    def _max_multiline_text_width(self, values: list[str], floor: int = 0) -> int:
        fm = self._table.fontMetrics()
        width = floor
        for value in values:
            text = str(value or "")
            lines = text.splitlines() or [text]
            for line in lines:
                width = max(width, fm.horizontalAdvance(line))
        return width + 8

    def _apply_table_column_sizing(self) -> None:
        try:
            from PyQt5.QtWidgets import QHeaderView  # type: ignore
        except Exception:
            try:
                from PySide6.QtWidgets import QHeaderView  # type: ignore
            except Exception:
                try:
                    from PyQt6.QtWidgets import QHeaderView  # type: ignore
                except Exception:
                    return

        header = self._table.horizontalHeader()
        if header is None:
            return

        # [P0078l] begin: screenshot-based variable minimum widths
        min_widths = {
            "select": 24,
            "final_rank_display": 44,
            "selection_score_display": 58,
            "target_display": 92,
            "tile_display": 96,
            "probe_pair_display": 360,
            "metrics_display": 185,
            "structure_qc_display": 185,
        }

        grow_weights = {
            "target_display": 1.0,
            "probe_pair_display": 4.0,
            "metrics_display": 2.0,
            "structure_qc_display": 2.0,
        }

        columns = list(self._TABLE_COLUMNS)
        fixed_fields = {
            "select",
            "final_rank_display",
            "selection_score_display",
            "tile_display",
        }

        for idx, (field, _label) in enumerate(columns):
            if field in fixed_fields:
                header.setSectionResizeMode(idx, QHeaderView.Fixed)
            else:
                header.setSectionResizeMode(idx, QHeaderView.Interactive)
            self._table.setColumnWidth(idx, min_widths.get(field, 100))

        self._table.setWordWrap(False)
        self._table.setTextElideMode(Qt.ElideNone)

        viewport_width = max(0, self._table.viewport().width())
        fixed_total = sum(min_widths.get(field, 100) for field, _label in columns if field in fixed_fields)
        grow_fields = [field for field, _label in columns if field in grow_weights]
        grow_base_total = sum(min_widths[field] for field in grow_fields)

        if viewport_width > 0:
            available_for_grow = max(0, viewport_width - fixed_total)
            if available_for_grow > grow_base_total and grow_fields:
                extra = available_for_grow - grow_base_total
                weight_total = sum(grow_weights[field] for field in grow_fields)
                assigned = 0
                for pos, field in enumerate(grow_fields):
                    if pos == len(grow_fields) - 1:
                        add = max(0, extra - assigned)
                    else:
                        add = int(round(extra * grow_weights[field] / weight_total))
                        assigned += add

                    for idx, (col_field, _label) in enumerate(columns):
                        if col_field == field:
                            self._table.setColumnWidth(idx, min_widths[field] + add)
                            break

        fm = self._table.fontMetrics()
        row_height = fm.lineSpacing() * 2 + 6
        for row_index in range(self._table.rowCount()):
            self._table.setRowHeight(row_index, row_height)

        header.setStretchLastSection(False)
        # [P0078l] end

    def _sort_results_by_column(self, column: int) -> None:
        if column == 0:
            return
        if column == self._last_sort_column and self._last_sort_order == Qt.AscendingOrder:
            order = Qt.DescendingOrder
        else:
            order = Qt.AscendingOrder
        self._last_sort_column = column
        self._last_sort_order = order
        self._table.sortItems(column, order)
        self._update_checked_summary()
        self._update_viewer_from_selection()

    def _sort_value_for_field(self, record: dict[str, Any], field: str, display_value: Any) -> Any:
        if field == "final_rank_display":
            return record.get("final_rank")
        if field == "selection_score_display":
            return record.get("selection_score")
        if field == "tile_display":
            return record.get("tile_start_1based")
        return display_value

    def _record_for_table_row(self, row_index: int) -> dict[str, Any]:
        item = self._table.item(row_index, 0)
        record = item.data(_ROW_RECORD_ROLE) if item is not None else None
        if isinstance(record, dict):
            return dict(record)
        if 0 <= row_index < len(self._rows):
            return dict(self._rows[row_index] or {})
        return {}

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_table_column_sizing()

    def _populate_table(self) -> None:
        columns = self._TABLE_COLUMNS
        self._table.setWordWrap(False)
        self._table.setTextElideMode(Qt.ElideNone)
        self._table.setRowCount(len(self._rows))
        right_aligned_fields = {"final_rank_display", "selection_score_display"}

        for row_index, record in enumerate(self._rows):
            check_item = SortableTableWidgetItem("")
            check_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            check_item.setCheckState(Qt.Unchecked)
            check_item.setTextAlignment(int(Qt.AlignCenter | Qt.AlignVCenter))
            check_item.setData(_ROW_RECORD_ROLE, dict(record))
            check_item.setData(_SORT_KEY_ROLE, table_sort_key(row_index, SORT_NUMBER))
            self._table.setItem(row_index, 0, check_item)

            for col_index, (field, _label) in enumerate(columns[1:], start=1):
                value = record.get(field)
                text_value = str(value or "")
                self._set_text_cell(
                    row_index,
                    col_index,
                    text_value,
                    record=record,
                    field=field,
                    align_right=field in right_aligned_fields,
                )

            self._table.setRowHeight(row_index, self._PRIMER3_ROW_HEIGHT)

        self._apply_table_column_sizing()
        try:
            from PyQt5.QtCore import QTimer  # type: ignore
        except Exception:
            try:
                from PySide6.QtCore import QTimer  # type: ignore
            except Exception:
                try:
                    from PyQt6.QtCore import QTimer  # type: ignore
                except Exception:
                    QTimer = None  # type: ignore
        if QTimer is not None:
            QTimer.singleShot(0, self._apply_table_column_sizing)
        self._update_checked_summary()

    def _set_text_cell(
        self,
        row: int,
        column: int,
        text: str,
        *,
        record: dict[str, Any],
        field: str,
        align_right: bool = False,
    ) -> None:
        item = SortableTableWidgetItem(text)
        alignment = Qt.AlignVCenter | (Qt.AlignRight if align_right else Qt.AlignLeft)
        item.setTextAlignment(int(alignment))
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        item.setData(_ROW_RECORD_ROLE, dict(record))
        item.setData(
            _SORT_KEY_ROLE,
            table_sort_key(
                self._sort_value_for_field(record, field, text),
                self._TABLE_SORT_KINDS.get(field, SORT_TEXT),
            ),
        )
        self._table.setItem(row, column, item)

    def _format_numeric(self, value: Any) -> str:
        try:
            return f"{float(value):.3f}"
        except Exception:
            return str(value or "")

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        self._last_bulk_selection_mode = ""
        if item is None:
            return
        if item.column() != 0:
            return
        self._update_checked_summary()
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] begin: checkbox changes must repaint minimap using table-owned state
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] end


    def _sync_top_x_spin_limit(self) -> None:
        if not hasattr(self, "_top_x_spin") or not hasattr(self, "_select_top_x_button"):
            return
        row_count = max(0, self._table.rowCount())
        upper = max(1, row_count)
        self._top_x_spin.setMaximum(upper)
        if row_count <= 0:
            self._top_x_spin.setValue(1)
            self._select_top_x_button.setEnabled(False)
            return
        if self._top_x_spin.value() > row_count:
            self._top_x_spin.setValue(row_count)
        self._select_top_x_button.setEnabled(True)

    def _update_checked_summary(self) -> None:
        self._sync_top_x_spin_limit()
        checked = len(self.get_checked_candidate_ids())
        total = self._table.rowCount()
        suffix = ""
        if getattr(self, "_last_bulk_selection_mode", "") == "top_x" and checked > 0:
            suffix = " (top X selected)"
        self._checked_summary_label.setText(f"Checked: {checked}/{total}{suffix}")

    def _check_all_displayed(self) -> None:
        self._last_bulk_selection_mode = ""
        self._table.blockSignals(True)
        try:
            for row in range(self._table.rowCount()):
                item = self._table.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.Checked)
        finally:
            self._table.blockSignals(False)
        self._update_checked_summary()
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] begin: refresh minimap after bulk-check operation
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] end



    def _select_top_x_displayed(self) -> None:
        row_count = self._table.rowCount()
        self._sync_top_x_spin_limit()

        if row_count <= 0:
            self._last_bulk_selection_mode = ""
            self._update_checked_summary()
            self._update_viewer_from_selection()
            return

        try:
            top_n = int(self._top_x_spin.value())
        except Exception:
            top_n = 1

        top_n = max(1, min(top_n, row_count))
        if self._top_x_spin.value() != top_n:
            self._top_x_spin.setValue(top_n)

        self._table.blockSignals(True)
        try:
            for row_index in range(row_count):
                item = self._table.item(row_index, 0)
                if item is None:
                    continue
                item.setCheckState(Qt.Checked if row_index < top_n else Qt.Unchecked)
        finally:
            self._table.blockSignals(False)

        self._last_bulk_selection_mode = "top_x"
        self._update_checked_summary()
        self._update_viewer_from_selection()

    def _clear_all_checks(self) -> None:
        self._last_bulk_selection_mode = ""
        self._table.blockSignals(True)
        try:
            for row in range(self._table.rowCount()):
                item = self._table.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.Unchecked)
        finally:
            self._table.blockSignals(False)
        self._update_checked_summary()
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] begin: refresh minimap after bulk-check operation
        self._update_viewer_from_selection()
        # [P2_MINIMAP_STATE] end

    def get_checked_rows(self) -> list[dict[str, Any]]:
        checked_rows: list[dict[str, Any]] = []
        for row_index in range(self._table.rowCount()):
            item = self._table.item(row_index, 0)
            if item is None:
                continue
            if item.checkState() == Qt.Checked:
                checked_rows.append(self._record_for_table_row(row_index))
        return checked_rows

    def get_checked_candidate_ids(self) -> list[str]:
        candidate_ids: list[str] = []
        seen: set[str] = set()
        for record in self.get_checked_rows():
            candidate_id = str(record.get("candidate_id") or "").strip()
            if not candidate_id or candidate_id in seen:
                continue
            seen.add(candidate_id)
            candidate_ids.append(candidate_id)
        return candidate_ids

    def _build_detail_payload(self, record: dict[str, Any]) -> tuple[str, str]:
        candidate_id = str(record.get("candidate_id") or "")
        status = str(record.get("eval_status") or "")
        record_selected_pair = record.get("selected_adaptor_pair") or {}
        run_context_selected_pair = self._run_context.get("selected_adaptor_pair") or {}

        adapter_display = (
            str(record.get("selected_adaptor_pair_name") or "").strip()
            or (str(record_selected_pair.get("pair_name") or "").strip() if isinstance(record_selected_pair, dict) else "")
            or str(record.get("selected_adaptor_pair_id") or "").strip()
            or str(record.get("adapter_library_id") or "").strip()
            or str(self._run_context.get("selected_adaptor_pair_name") or "").strip()
            or (str(run_context_selected_pair.get("pair_name") or "").strip() if isinstance(run_context_selected_pair, dict) else "")
            or str(self._run_context.get("selected_adaptor_pair_id") or "").strip()
            or str(self._run_context.get("adapter_library_id") or "").strip()
            or "Unknown"
        )
        summary = (
            f"Selected candidate: {candidate_id or 'N/A'}"
            f" | Adapter: {adapter_display}"
            f" | Eval status: {status or 'N/A'}"
        )

        def _wrap_block(text_value: str, width: int = 72) -> list[str]:
            text_value = str(text_value or "").strip()
            if not text_value:
                return []
            return [text_value[i:i + width] for i in range(0, len(text_value), width)]

        def _append_multiline(lines: list[str], title: str, text_value: str, width: int = 72) -> None:
            wrapped = _wrap_block(text_value, width=width)
            if not wrapped:
                return
            lines.append(f"{title}:")
            for part in wrapped:
                lines.append(f"  {part}")

        lines: list[str] = []

        rank = record.get("final_rank_display") or record.get("final_rank")
        is_legacy_score = bool(record.get("is_legacy_score"))
        selection_score = record.get("selection_score")
        structure_adjusted_score = record.get("structure_adjusted_score")
        structure_status = str(record.get("structure_status") or "")
        target = str(record.get("target_display") or record.get("target_id") or "").strip()
        tile = str(record.get("tile_display") or "").strip()
        metrics = str(record.get("metrics_display") or "").strip()
        structure_qc = str(record.get("structure_qc_display") or "").strip()
        probe_pair = str(record.get("probe_pair_display") or "").strip()
        p1 = str(record.get("p1_display_full") or "")
        p2 = str(record.get("p2_display_full") or "")

        lines.append("Summary")
        lines.append(f"  Candidate ID: {candidate_id or 'N/A'}")
        lines.append(f"  Eval status : {status or 'N/A'}")
        lines.append(f"  Adapter     : {adapter_display}")
        if rank not in (None, ""):
            lines.append(f"  Rank        : {rank}")
        # [P314-3/E] "Rank" is always ordered by selection_score (or, for a
        # legacy run, by the pre-P313 primer3_penalty ordering) -- shown
        # here explicitly rather than under an ambiguous "Final Score"
        # label. structure_adjusted_score is a separate, supplementary
        # value that never affects Rank or subset membership.
        if is_legacy_score:
            lines.append("  Selection Score : Legacy run (weighted_score_v1 not available)")
        elif selection_score not in (None, ""):
            lines.append(f"  Selection Score : {self._fmt_opt(self._optional_float(selection_score), 2)}")
        if not is_legacy_score:
            if structure_status == "completed" and structure_adjusted_score not in (None, ""):
                lines.append(
                    f"  Structure-adjusted Score: {self._fmt_opt(self._optional_float(structure_adjusted_score), 2)} "
                    "(supplementary; does not affect Rank)"
                )
            elif structure_status == "engine_failed":
                lines.append("  Structure-adjusted Score: N/A (structure QC engine failed)")
            elif structure_status == "not_requested":
                lines.append("  Structure-adjusted Score: N/A (structure QC not requested)")
        if target:
            lines.append(f"  Target      : {target}")
        if tile:
            tile_lines = tile.splitlines()
            if tile_lines:
                lines.append(f"  Tile        : {tile_lines[0]}")
                for extra in tile_lines[1:]:
                    lines.append(f"                {extra}")

        # [P313/P314] Only components that were actually computed (weight > 0
        # and not missing) appear here -- GC and off-target are hard filters
        # only in the weighted_score_v1 contract and have no quality
        # component to show (see docs/phase1_audit_P313A_P313B.md).
        if not is_legacy_score:
            component_weights = dict(record.get("component_weights") or {})
            component_rows = [
                ("Tm quality", record.get("tm_component_score"), component_weights.get("tm")),
                ("Primer3 quality", record.get("primer3_component_score"), component_weights.get("primer3")),
                ("Repeat quality", record.get("repeat_component_score"), component_weights.get("repeat")),
                ("Structure quality", record.get("structure_component_score"), component_weights.get("structure")),
            ]
            lines.append("")
            lines.append("Score Breakdown (selection components)")
            for label, quality, weight in component_rows:
                quality_value = self._optional_float(quality)
                if quality_value is None or weight is None:
                    continue
                lines.append(f"  {label:<18}{quality_value:.2f}   weight {float(weight):.2f}")

        if p1 or p2:
            lines.append("")
            lines.append("Sequences")
            _append_multiline(lines, "P1", p1, width=72)
            _append_multiline(lines, "P2", p2, width=72)

        if probe_pair:
            lines.append("")
            lines.append("Probe Pair Display")
            for row_text in probe_pair.splitlines():
                lines.append(f"  {row_text}")

        if metrics:
            lines.append("")
            lines.append("Metrics")
            for row_text in metrics.splitlines():
                lines.append(f"  {row_text}")

        if structure_qc:
            lines.append("")
            lines.append("Structure QC")
            for row_text in structure_qc.splitlines():
                lines.append(f"  {row_text}")

        lines.append("")
        lines.append("Raw Record (JSON)")
        lines.append(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))

        return summary, "\n".join(lines)

    def _ensure_detail_dialog(self) -> ResultDetailDialog:
        if self._detail_dialog is None:
            self._detail_dialog = ResultDetailDialog(self)
        return self._detail_dialog

    def _open_detail_dialog_for_row(self, row_index: int) -> None:
        if row_index < 0 or row_index >= self._table.rowCount():
            return
        record = self._record_for_table_row(row_index)
        if not record:
            return
        summary, detail_text = self._build_detail_payload(record)
        dialog = self._ensure_detail_dialog()
        dialog.set_result(summary=summary, detail_text=detail_text)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_detail_dialog_from_item(self, item: QTableWidgetItem) -> None:
        if item is None:
            return
        self._open_detail_dialog_for_row(item.row())

    def _select_row_from_minimap_candidate(self, candidate_id: str) -> None:
        candidate_id = str(candidate_id or "").strip()
        if not candidate_id:
            return

        for row_index in range(self._table.rowCount()):
            record = self._record_for_table_row(row_index)
            record_candidate_id = str(record.get("candidate_id") or "").strip()
            if record_candidate_id != candidate_id:
                continue

            item = self._table.item(row_index, 0)
            self._table.setCurrentCell(row_index, 0)
            self._table.selectRow(row_index)

            if item is not None:
                self._table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
            else:
                self._update_viewer_from_selection()
            return



    def _open_export_dialog(self) -> None:
        try:
            self._recover_fasta_export_publications()
        except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
            QMessageBox.critical(self, "Export", f"Export recovery failed: {exc}")
            return
        sample_record: dict[str, Any] = {}

        selected_ranges = self._table.selectedRanges()
        if selected_ranges:
            row_index = selected_ranges[0].topRow()
            if 0 <= row_index < self._table.rowCount():
                sample_record = self._record_for_table_row(row_index)
        elif self._rows:
            sample_record = dict(self._rows[0] or {})

        dialog = ExportDialog(
            self,
            sample_record=sample_record,
            displayed_count=len(self._rows),
            checked_count=len(self.get_checked_candidate_ids()),
            adapter_display=self._resolve_adapter_display_value(sample_record),
        )
        if dialog.exec_() != dialog.Accepted:
            return

        settings = dialog.export_settings()
        export_format = str(settings.get("format") or "").upper()

        if export_format == "SVG":
            rows = self._resolve_export_rows(settings)
            if not rows:
                QMessageBox.information(
                    self,
                    "Export",
                    "No rows matched the selected export scope.",
                )
                return

            default_name = self._build_stacked_svg_export_filename(settings, len(rows))
            out_path, _ = QFileDialog.getSaveFileName(
                self,
                "Export SVG",
                default_name,
                "SVG Files (*.svg);;All Files (*)",
            )
            if not out_path:
                return

            self._export_rows_to_stacked_svg(rows, settings, Path(out_path))
            QMessageBox.information(
                self,
                "Export",
                f"SVG exported: {Path(out_path)}",
            )
            return

        rows = self._resolve_export_rows(settings)
        if not rows:
            zero = self._verified_zero_no_export()
            message = ("VERIFIED_ZERO_NO_EXPORT: completed zero-pair run; no native FASTA or IDT order is exported."
                       if zero else "No rows matched the selected export scope.")
            QMessageBox.information(self, "Export", message)
            return

        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export FASTA",
            "",
            "FASTA Files (*.fa *.fasta);;All Files (*)",
        )
        if not out_path:
            return

        fasta_text = self._build_fasta_export_text(rows, settings)
        if not fasta_text.strip():
            QMessageBox.information(
                self,
                "Export",
                "No FASTA records were generated from the selected rows.",
            )
            return

        out_file = Path(out_path)
        try:
            from split_probe_designer.jobs.structure_selection import enabled
            if not enabled(self._run_context):
                with out_file.open("x", encoding="utf-8") as stream:
                    stream.write(fasta_text)
            self._write_fasta_export_provenance(out_file, rows, settings, fasta_text)
        except (OSError, ProvenanceError, sqlite3.Error, RuntimeError) as exc:
            QMessageBox.critical(self, "Export", f"Export provenance failed: {exc}")
            return
        QMessageBox.information(
            self,
            "Export",
            f"FASTA exported: {out_file}",
        )

    def _verified_zero_no_export(self) -> dict[str, Any] | None:
        """A completed scientific zero is not an empty successful export."""
        if not self._history_db_path or not self._run_id:
            return None
        try:
            output = get_run_output_dir(self._history_db_path, run_id=self._run_id)
            if not output:
                return None
            root = Path(output)
            proof = verify_run(root)
            if (proof.get("status") != "VERIFIED"
                    or proof.get("run_id") != self._run_id
                    or proof.get("run_status") != "completed"
                    or proof.get("retained_search_evidence") != "VERIFIED"
                    or proof.get("scientific_database") != "VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1"
                    or proof.get("annotation_integrity_scope") != "FIX2_CAPTURED_TARGET_MAPPING_AND_RECOMPUTED_ANNOTATIONS"):
                return None
            with closing(sqlite3.connect((root / "run_db.sqlite3").as_uri()
                                         + "?mode=ro&immutable=1", uri=True)) as conn:
                if conn.execute("SELECT count(*) FROM display_candidate_subset").fetchone()[0] != 0:
                    return None
            return {"status": "VERIFIED_ZERO_NO_EXPORT", "export_success": False,
                    "run_id": self._run_id, "selected_count": 0}
        except (OSError, ValueError, sqlite3.Error) as exc:
            logging.getLogger(__name__).warning("Zero outcome could not be qualified: %s", exc)
            return None

    def _write_fasta_export_provenance(self, out_file, rows, settings, fasta_text):
        from split_probe_designer.jobs.structure_selection import enabled
        output = get_run_output_dir(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        stored_r5 = False
        actual_context = {}
        if output:
            context_file = Path(output) / "run_context.json"
            if context_file.is_file():
                actual_context = json.loads(context_file.read_text())
            db_file = Path(output) / "run_db.sqlite3"
            if db_file.is_file():
                with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                    stored_r5 = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name LIKE 'r5_%'").fetchone())
        if output and (stored_r5 or enabled(actual_context) or enabled(self._run_context)):
            from split_probe_designer.export._publication import _publish
            return _publish(Path(output), Path(out_file), [r["candidate_id"] for r in rows],
                            settings, fasta_text, self._register_fasta_export_provenance)
        # Historical legacy semantics remain weaker and are not promoted to R5.
        return self._register_fasta_export_provenance(out_file, rows, settings, fasta_text)

    def _recover_fasta_export_publications(self):
        from split_probe_designer.export._publication import _recover
        output = get_run_output_dir(self._history_db_path, run_id=self._run_id)
        return _recover(Path(output), self._register_fasta_export_provenance) if output else []

    def _register_fasta_export_provenance(
        self,
        out_file: Path,
        rows: list[dict[str, Any]],
        settings: dict[str, Any],
        fasta_text: str,
    ) -> Path:
        from split_probe_designer.export._publication import _verification_for_registration, _publication_fields
        output_binding = get_run_output_dir(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        if output_binding and _publication_fields(Path(output_binding)):
            authoritative_context = json.loads((Path(output_binding) / "run_context.json").read_text())
            if authoritative_context != self._run_context or authoritative_context.get("run_id") != self._run_id:
                raise ProvenanceError("Export registration context differs from the owned scientific run")
        identity = file_identity(out_file)
        export_sha256 = identity["sha256"]
        if export_sha256 != hashlib.sha256(fasta_text.encode("utf-8")).hexdigest():
            raise ProvenanceError("Written FASTA differs from the selected export")
        candidate_ids = [
            str(row.get("candidate_id") or "").strip()
            for row in rows
            if str(row.get("candidate_id") or "").strip()
        ]
        unique_candidate_ids = sorted(set(candidate_ids))
        sidecar_path = out_file.with_suffix(out_file.suffix + ".provenance.json")
        payload = {
            "schema_version": "F6_EXPORT_PROVENANCE_V1",
            "export_type": "FASTA",
            "run_id": str(self._run_id or "").strip(),
            "history_db_path": str(self._history_db_path or "").strip(),
            "export_path": str(out_file),
            "export_sha256": export_sha256,
            "export_size_bytes": identity["size_bytes"],
            "source_candidate_ids": unique_candidate_ids,
            "row_count": len(rows),
            "settings": dict(settings or {}),
            "adaptor_identity": {
                "selected_adaptor_pair_id": str(self._run_context.get("selected_adaptor_pair_id") or "").strip(),
                "selected_adaptor_pair_name": str(self._run_context.get("selected_adaptor_pair_name") or "").strip(),
                "adapter_library_id": str(self._run_context.get("adapter_library_id") or "").strip(),
            },
        }
        from split_probe_designer.jobs.structure_selection import enabled
        output = get_run_output_dir(self._history_db_path, run_id=self._run_id) if self._history_db_path and self._run_id else ""
        if output:
            payload.update(_publication_fields(Path(output)))
        if enabled(self._run_context):
            payload["source_candidate_ids_in_export_order"] = candidate_ids
            from split_probe_designer.jobs.annotation_integrity import HEADER_CONTRACT, native_bytes
            payload['header_contract'] = HEADER_CONTRACT
            output_dir = get_run_output_dir(self._history_db_path, run_id=self._run_id)
            if not output_dir:raise ProvenanceError('Missing qualified R5 export root')
            with closing(sqlite3.connect((Path(output_dir)/'run_db.sqlite3').as_uri()+'?mode=ro',uri=True)) as conn:
                conn.row_factory=sqlite3.Row
                _verification_for_registration(Path(output_dir))
                native_bytes(Path(output_dir),conn,out_file.read_bytes(),candidate_ids,settings,HEADER_CONTRACT)
        if enabled(self._run_context):
            self._record_fasta_export_trace(out_file, export_sha256, unique_candidate_ids, payload)
            from split_probe_designer.export._publication import _fault
            _fault("during_sidecar_publication")
            record_export(sidecar_path, payload)
        else:
            record_export(sidecar_path, payload)
            self._record_fasta_export_trace(out_file, export_sha256, unique_candidate_ids, payload)
        return sidecar_path

    def _record_fasta_export_trace(
        self,
        out_file: Path,
        export_sha256: str,
        candidate_ids: list[str],
        payload: dict[str, Any],
    ) -> None:
        from split_probe_designer.export._publication import _verification_for_registration
        if not self._history_db_path or not self._run_id:
            return
        output_dir = get_run_output_dir(self._history_db_path, run_id=self._run_id)
        if not output_dir:
            return
        run_db_path = Path(output_dir) / "run_db.sqlite3"
        if not run_db_path.exists():
            return
        with closing(sqlite3.connect(str(run_db_path))) as conn:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provenance_export_trace'"
            ).fetchone()
            if not table_exists:
                return
            verification = _verification_for_registration(Path(output_dir))
            has_manifest = verification["status"] == "VERIFIED"
            from split_probe_designer.jobs.annotation_integrity import native_bytes
            from split_probe_designer.jobs.structure_selection import enabled
            if enabled(self._run_context):
                conn.row_factory=sqlite3.Row
                native_bytes(Path(output_dir),conn,out_file.read_bytes(),payload['source_candidate_ids_in_export_order'],payload['settings'],payload.get('header_contract'))
            from split_probe_designer.jobs.structure_selection import enabled, archive_native_export
            archive_path=Path(output_dir)/('r5_native_export_'+export_sha256+'.fa')
            archive_existed=archive_path.exists()
            conn.execute('SAVEPOINT r5_export_archive')
            try:
                from split_probe_designer.export._publication import _fault
                _fault("during_db_registration")
                if enabled(self._run_context):
                    archive_native_export(Path(output_dir), conn, out_file, payload)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO provenance_export_trace (
                        run_id,
                        export_id,
                        export_type,
                        export_path,
                        export_sha256,
                        source_candidate_ids_json,
                        transform_contract_version,
                        adaptor_identity_json,
                        plate_manifest_sha256,
                        created_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                    """,
                    (
                        self._run_id,
                        str(out_file),
                        "FASTA",
                        str(out_file),
                        export_sha256,
                        json.dumps(candidate_ids, sort_keys=True),
                        str(payload.get("schema_version") or "F6_EXPORT_PROVENANCE_V1") +
                        ("/R5PUB:" + payload["publication_id"] if payload.get("publication_id") else ""),
                        json.dumps(payload.get("adaptor_identity") or {}, sort_keys=True),
                        "",
                    ),
                )
                conn.execute('RELEASE r5_export_archive')
            except Exception as export_error:
                conn.execute('ROLLBACK TO r5_export_archive')
                conn.execute('RELEASE r5_export_archive')
                conn.rollback()
                conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                if enabled(self._run_context) and not archive_existed:archive_path.unlink(missing_ok=True)
                conn.close()
                # Rollback can change SQLite bytes despite identical logical data.
                # Capture a failed export attempt, then rebind the still-valid run;
                # no export trace, archive or successful sidecar is retained.
                from split_probe_designer.provenance import atomic_json
                atomic_json(Path(output_dir)/('failed_export_'+export_sha256+'.json'),
                    dict(status='FAILED_EXPORT_ROLLED_BACK',run_id=self._run_id,
                         export_sha256=export_sha256,reason=str(export_error)))
                if has_manifest:finalize_run(Path(output_dir),run_id=self._run_id,status=verification['run_status'])
                raise
            conn.commit()
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise RuntimeError("Export provenance checkpoint is busy")
        if has_manifest:
            begin_finalization(Path(output_dir))
            from split_probe_designer.export._publication import _fault
            _fault("during_manifest_publication")
            finalize_run(Path(output_dir), run_id=self._run_id, status=verification["run_status"])





    def _sanitize_export_filename_component(self, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return "item"
        safe_chars = []
        for ch in text:
            if ch.isalnum() or ch in ("-", "_", "."):
                safe_chars.append(ch)
            else:
                safe_chars.append("_")
        sanitized = "".join(safe_chars).strip("_.")
        while "__" in sanitized:
            sanitized = sanitized.replace("__", "_")
        return sanitized or "item"



    def _build_stacked_svg_export_filename(self, settings: dict[str, Any], row_count: int) -> str:
        scope = str(settings.get("scope") or "all").strip().lower()
        prefix = str(settings.get("prefix") or "").strip()
        base = f"{scope}_{row_count}_panels"
        if prefix:
            base = f"{prefix}{base}"
        return self._sanitize_export_filename_component(base) + ".svg"

    def _export_rows_to_stacked_svg(self, rows: list[dict[str, Any]], settings: dict[str, Any], out_path: Path) -> None:
        panel_spacing = 16
        panel_width = max(1, self._base_viewer_widget.width())
        panel_height = max(1, self._base_viewer_widget.height())
        row_count = max(1, len(rows))
        total_height = panel_height * row_count + panel_spacing * max(0, row_count - 1)

        generator = QSvgGenerator()
        generator.setFileName(str(out_path))
        generator.setSize(QSize(panel_width, total_height))
        generator.setViewBox(QRect(0, 0, panel_width, total_height))
        generator.setTitle("Split Probe Designer Export")
        generator.setDescription("Stacked base viewer SVG export")

        original_payload = getattr(self._base_viewer_widget, "_payload", {})
        original_size = self._base_viewer_widget.size()
        original_min_height = self._base_viewer_widget.minimumHeight()

        painter = QPainter(generator)
        try:
            self._base_viewer_widget.resize(panel_width, panel_height)
            self._base_viewer_widget.setMinimumHeight(panel_height)

            for idx, row in enumerate(rows):
                payload = self._build_viewer_payload(dict(row or {}))
                y_offset = idx * (panel_height + panel_spacing)

                painter.save()
                painter.translate(0, y_offset)
                self._base_viewer_widget._payload = dict(payload or {})
                self._base_viewer_widget.paint_to(painter)
                painter.restore()
        finally:
            painter.end()
            self._base_viewer_widget._payload = original_payload
            self._base_viewer_widget.resize(original_size)
            self._base_viewer_widget.setMinimumHeight(original_min_height)

    def _resolve_export_rows(self, settings: dict[str, Any]) -> list[dict[str, Any]]:
        scope = str(settings.get("scope") or "all").strip().lower()
        if scope == "checked":
            return [dict(row or {}) for row in self.get_checked_rows()]
        return [dict(row or {}) for row in self._rows]

    def _export_header_target_name(self, row: dict[str, Any], settings: dict[str, Any]) -> str:
        if bool(settings.get("use_normalized_target_name")):
            normalized = str(settings.get("normalized_target_name") or "").strip()
            if normalized:
                prefix = str(settings.get("prefix") or "").strip()
                return f"{prefix}{normalized}" if prefix else normalized

        target_name = str(
            row.get("target_display")
            or row.get("target_name")
            or row.get("target_id")
            or "target"
        ).strip()
        prefix = str(settings.get("prefix") or "").strip()
        return f"{prefix}{target_name}" if prefix else target_name

    def _resolve_adapter_display_value(self, row: dict[str, Any]) -> str:
        record_selected_pair = (row or {}).get("selected_adaptor_pair") or {}
        run_context_selected_pair = self._run_context.get("selected_adaptor_pair") or {}
        return (
            str((row or {}).get("selected_adaptor_pair_name") or "").strip()
            or (
                str(record_selected_pair.get("pair_name") or "").strip()
                if isinstance(record_selected_pair, dict)
                else ""
            )
            or str((row or {}).get("selected_adaptor_pair_id") or "").strip()
            or str((row or {}).get("adapter_library_id") or "").strip()
            or str(self._run_context.get("selected_adaptor_pair_name") or "").strip()
            or (
                str(run_context_selected_pair.get("pair_name") or "").strip()
                if isinstance(run_context_selected_pair, dict)
                else ""
            )
            or str(self._run_context.get("selected_adaptor_pair_id") or "").strip()
            or str(self._run_context.get("adapter_library_id") or "").strip()
            or "Unknown"
        )

    def _build_export_header(self, row: dict[str, Any], settings: dict[str, Any], arm_suffix: str) -> str:
        parts: list[str] = []
        from split_probe_designer.jobs.structure_selection import enabled
        from split_probe_designer.jobs.annotation_integrity import escape
        encode=escape if enabled(self._run_context) else str

        if bool(settings.get("include_target")):
            target_name = self._export_header_target_name(row, settings)
            if target_name:
                parts.append(encode(target_name))

        if bool(settings.get("include_rank")):
            rank = str(row.get("final_rank_display") or row.get("final_rank") or row.get("rank") or "").strip()
            if rank:
                parts.append(f"rank={rank}")

        if bool(settings.get("include_candidate_id")):
            candidate_id = str(row.get("candidate_id") or "").strip()
            if candidate_id:
                parts.append(f"candidate={encode(candidate_id)}")

        if bool(settings.get("include_tile")):
            start = str(row.get("tile_start_1based") or "").strip()
            end = str(row.get("tile_end_1based") or "").strip()
            if start and end:
                parts.append(f"tile={start}-{end}")

        if bool(settings.get("include_penalty")):
            penalty = str(
                row.get("primer3_penalty")
                or row.get("total_penalty")
                or row.get("base_total_penalty")
                or row.get("penalty")
                or ""
            ).strip()
            if penalty:
                parts.append(f"penalty={penalty}")

        if bool(settings.get("include_adapter")):
            adapter_display = self._resolve_adapter_display_value(row)
            if adapter_display:
                parts.append(f"adapter={encode(adapter_display)}")

        parts.append(arm_suffix)
        return ">" + "|".join([p for p in parts if p])

    def _build_fasta_export_text(self, rows: list[dict[str, Any]], settings: dict[str, Any]) -> str:
        from split_probe_designer.jobs.structure_selection import enabled, validate_export_rows
        history = self.__dict__.get("_history_db_path", "") or str(self._run_context.get("history_db_path", ""))
        run_id = self.__dict__.get("_run_id", "") or str(self._run_context.get("run_id", ""))
        output = get_run_output_dir(history, run_id=run_id) if history and run_id else ""
        stored_r5 = False
        if output and (Path(output) / "run_db.sqlite3").is_file():
            with closing(sqlite3.connect((Path(output) / "run_db.sqlite3").as_uri() + "?mode=ro", uri=True)) as conn:
                stored_r5 = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='r5_selection_contract'").fetchone())
        if stored_r5 or enabled(self._run_context):
            if not output:
                raise ProvenanceError("R5 export requires a qualified persisted run")
            validate_export_rows(Path(output), rows, settings)
        records: list[str] = []

        arm_specs = [
            (
                "P1",
                [
                    "p1_display_full",
                    "left_augmented_seq",
                    "left_probe_seq",
                    "p1_arm_sequence",
                    "left_probe_seq_dna",
                    "probe_left_seq",
                ],
            ),
            (
                "P2",
                [
                    "p2_display_full",
                    "right_augmented_seq",
                    "right_probe_seq",
                    "p2_arm_sequence",
                    "right_probe_seq_dna",
                    "probe_right_seq",
                ],
            ),
        ]

        for row in rows:
            for arm_suffix, candidate_keys in arm_specs:
                seq = ""
                for key in candidate_keys:
                    value = row.get(key)
                    if value is None:
                        continue
                    seq = str(value).strip()
                    if seq:
                        break
                if not seq:
                    continue

                header = self._build_export_header(row, settings, arm_suffix)
                records.append(header)
                records.append(seq)

        return "\n".join(records) + ("\n" if records else "")

    def _update_viewer_from_selection(self) -> None:
        selected_ranges = self._table.selectedRanges()
        if not selected_ranges:
            self._viewer_summary.setText(
                "Select a result row to inspect the target minimap and DNA/RNA hybridization view."
            )
            self._minimap_widget.set_rows(
                self._rows,
                selected_candidate_id="",
                selected_target_id="",
                selected_target_length=0,
                checked_candidate_ids=self.get_checked_candidate_ids(),
                annotations=[],
            )
            self._base_viewer_widget.set_payload({})
            return

        row_index = selected_ranges[0].topRow()
        if row_index < 0 or row_index >= self._table.rowCount():
            self._viewer_summary.setText(
                "Select a result row to inspect the target minimap and DNA/RNA hybridization view."
            )
            self._minimap_widget.set_rows(
                self._rows,
                selected_candidate_id="",
                selected_target_id="",
                selected_target_length=0,
                checked_candidate_ids=self.get_checked_candidate_ids(),
                annotations=[],
            )
            self._base_viewer_widget.set_payload({})
            return

        record = self._record_for_table_row(row_index)
        if not record:
            self._viewer_summary.setText(
                "Select a result row to inspect the target minimap and DNA/RNA hybridization view."
            )
            self._minimap_widget.set_rows(
                self._rows,
                selected_candidate_id="",
                selected_target_id="",
                selected_target_length=0,
                checked_candidate_ids=self.get_checked_candidate_ids(),
                annotations=[],
            )
            self._base_viewer_widget.set_payload({})
            return
        candidate_id = str(record.get("candidate_id") or "")
        target_id = str(record.get("target_id") or "")
        status = str(record.get("eval_status") or "")
        target_display = str(record.get("target_display") or target_id or "").strip()
        rank_display = str(record.get("final_rank_display") or record.get("final_rank") or "").strip()
        record_selected_pair = record.get("selected_adaptor_pair") or {}
        run_context_selected_pair = self._run_context.get("selected_adaptor_pair") or {}

        adapter_display = (
            str(record.get("selected_adaptor_pair_name") or "").strip()
            or (str(record_selected_pair.get("pair_name") or "").strip() if isinstance(record_selected_pair, dict) else "")
            or str(record.get("selected_adaptor_pair_id") or "").strip()
            or str(record.get("adapter_library_id") or "").strip()
            or str(self._run_context.get("selected_adaptor_pair_name") or "").strip()
            or (str(run_context_selected_pair.get("pair_name") or "").strip() if isinstance(run_context_selected_pair, dict) else "")
            or str(self._run_context.get("selected_adaptor_pair_id") or "").strip()
            or str(self._run_context.get("adapter_library_id") or "").strip()
            or "Unknown"
        )

        summary_parts = [f"Selected candidate: {candidate_id or 'N/A'}"]
        if rank_display:
            summary_parts.append(f"Rank: {rank_display}")
        summary_parts.append(f"Target: {target_display or 'N/A'}")
        summary_parts.append(f"Adapter: {adapter_display}")
        summary_parts.append(f"Eval status: {status or 'N/A'}")
        self._viewer_summary.setText(" | ".join(summary_parts))

        selected_target_length = len(str(self._target_sequence_map.get(target_id) or ""))
        annotations = self._annotation_rows_by_target.get(target_id, [])
        self._minimap_widget.set_rows(
            self._rows,
            selected_candidate_id=candidate_id,
            selected_target_id=target_id,
            selected_target_display=target_display,
            selected_target_length=selected_target_length,
            checked_candidate_ids=self.get_checked_candidate_ids(),
            annotations=annotations,
        )
        payload = self._build_viewer_payload(record)
        self._base_viewer_widget.set_payload(payload)
