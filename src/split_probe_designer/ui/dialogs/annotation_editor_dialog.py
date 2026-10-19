from __future__ import annotations

from pathlib import Path
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QSizePolicy,
)

from split_probe_designer.db.asset_db import (
    import_target_annotation_csv,
    list_target_annotations,
    replace_target_annotations,
)
from split_probe_designer.ui.dialogs.annotation_editor_model import (
    KNOWN_ANNOTATION_TYPES,
    OTHER_ANNOTATION_TYPE_LABEL,
    normalize_editor_annotation_rows,
)


class AnnotationEditorDialog(QDialog):
    def __init__(
        self,
        parent=None,
        *,
        db_path: str | Path,
        targets: list[Any],
    ) -> None:
        super().__init__(parent)
        self._db_path = str(Path(db_path).expanduser().resolve())
        self._targets = [target for target in targets if str(getattr(target, "target_id", "") or "").strip()]
        self._target_by_id = {
            str(getattr(target, "target_id", "") or "").strip(): target
            for target in self._targets
        }
        self.setWindowTitle("Annotations")
        self.resize(820, 560)
        self._build_ui()
        self._populate_targets()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.target_combo = QComboBox(self)
        self.target_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target_combo.setMinimumContentsLength(24)
        self.target_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.target_combo.currentIndexChanged.connect(self._load_current_target_annotations)
        self.import_csv_button = QPushButton("Import CSV...", self)
        self.import_csv_button.clicked.connect(self._import_csv)
        self.clear_target_button = QPushButton("Clear target annotations", self)
        self.clear_target_button.clicked.connect(self._clear_table)
        self.reload_button = QPushButton("Reload", self)
        self.reload_button.clicked.connect(self._load_current_target_annotations)

        top_row.addWidget(QLabel("Target", self), 0)
        top_row.addWidget(self.target_combo, 1)
        top_row.addWidget(self.import_csv_button, 0)
        top_row.addWidget(self.clear_target_button, 0)
        top_row.addWidget(self.reload_button, 0)
        root.addLayout(top_row)

        example = QLabel(
            "Example: annotation_type=ORF, start_1based=120, end_1based=540, label=main ORF",
            self,
        )
        example.setWordWrap(True)
        root.addWidget(example)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["annotation_type", "start_1based", "end_1based", "label", "Exclude from probe design"]
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.add_row_button = QPushButton("Add Row", self)
        self.add_row_button.clicked.connect(self._add_empty_row)
        self.delete_row_button = QPushButton("Delete Row", self)
        self.delete_row_button.clicked.connect(self._delete_selected_rows)
        action_row.addWidget(self.add_row_button)
        action_row.addWidget(self.delete_row_button)
        action_row.addStretch(1)
        root.addLayout(action_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self._save_current_target)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _populate_targets(self) -> None:
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        for target in self._targets:
            target_id = str(getattr(target, "target_id", "") or "").strip()
            target_name = str(getattr(target, "target_name", "") or "").strip()
            length = int(getattr(target, "length", 0) or 0)
            label = f"{target_name or target_id} [{target_id}] len={length}"
            self.target_combo.addItem(label, target_id)
            self.target_combo.setItemData(self.target_combo.count() - 1, label, Qt.ToolTipRole)
        self.target_combo.blockSignals(False)
        if self.target_combo.count() > 0:
            self.target_combo.setCurrentIndex(0)
            self._load_current_target_annotations()

    def _current_target_id(self) -> str:
        return str(self.target_combo.currentData() or "").strip()

    def _current_target_length(self) -> int:
        target = self._target_by_id.get(self._current_target_id())
        return int(getattr(target, "length", 0) or 0) if target is not None else 0

    def _target_lengths(self) -> dict[str, int]:
        return {
            str(getattr(target, "target_id", "") or "").strip(): int(getattr(target, "length", 0) or 0)
            for target in self._targets
            if str(getattr(target, "target_id", "") or "").strip()
        }

    def _make_type_combo(self, value: str = "") -> QComboBox:
        combo = QComboBox(self.table)
        combo.addItems([*KNOWN_ANNOTATION_TYPES, OTHER_ANNOTATION_TYPE_LABEL])
        combo.setEditable(False)

        normalized = str(value or "").strip()
        if normalized in KNOWN_ANNOTATION_TYPES:
            combo.setCurrentText(normalized)
        elif normalized:
            combo.setEditable(True)
            combo.setCurrentText(normalized)
        else:
            combo.setCurrentText(KNOWN_ANNOTATION_TYPES[0])

        def _on_type_changed(_index: int) -> None:
            if combo.currentText().strip() == OTHER_ANNOTATION_TYPE_LABEL:
                combo.setEditable(True)

        combo.currentIndexChanged.connect(_on_type_changed)
        return combo

    def _append_row(self, row: dict[str, Any] | None = None) -> None:
        payload = dict(row or {})
        row_index = self.table.rowCount()
        self.table.insertRow(row_index)
        self.table.setCellWidget(
            row_index,
            0,
            self._make_type_combo(str(payload.get("annotation_type") or "")),
        )
        self.table.setItem(row_index, 1, QTableWidgetItem(str(payload.get("start_1based") or "")))
        self.table.setItem(row_index, 2, QTableWidgetItem(str(payload.get("end_1based") or "")))
        self.table.setItem(row_index, 3, QTableWidgetItem(str(payload.get("label") or "")))
        exclude_item = QTableWidgetItem()
        exclude_item.setFlags(
            (exclude_item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable
        )
        exclude_item.setCheckState(
            Qt.Checked if bool(payload.get("exclude_design")) else Qt.Unchecked
        )
        self.table.setItem(row_index, 4, exclude_item)

    def _add_empty_row(self) -> None:
        self._append_row({})

    def _delete_selected_rows(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        for row in rows:
            self.table.removeRow(row)

    def _clear_table(self) -> None:
        self.table.setRowCount(0)

    def _load_current_target_annotations(self) -> None:
        target_id = self._current_target_id()
        self.table.setRowCount(0)
        if not target_id:
            return
        for row in list_target_annotations(self._db_path, target_id=target_id):
            self._append_row(dict(row))

    def _table_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row_index in range(self.table.rowCount()):
            type_widget = self.table.cellWidget(row_index, 0)
            annotation_type = (
                type_widget.currentText().strip()
                if isinstance(type_widget, QComboBox)
                else ""
            )
            start_item = self.table.item(row_index, 1)
            end_item = self.table.item(row_index, 2)
            label_item = self.table.item(row_index, 3)
            exclude_item = self.table.item(row_index, 4)
            rows.append(
                {
                    "annotation_type": annotation_type,
                    "start_1based": start_item.text().strip() if start_item is not None else "",
                    "end_1based": end_item.text().strip() if end_item is not None else "",
                    "label": label_item.text().strip() if label_item is not None else "",
                    "exclude_design": (
                        exclude_item is not None and exclude_item.checkState() == Qt.Checked
                    ),
                }
            )
        return rows

    def _save_current_target(self) -> None:
        target_id = self._current_target_id()
        if not target_id:
            QMessageBox.warning(self, "Annotations", "Select a target first.")
            return
        try:
            rows = normalize_editor_annotation_rows(
                self._table_rows(),
                target_id=target_id,
                target_length=self._current_target_length(),
            )
            replace_target_annotations(
                self._db_path,
                rows,
                target_ids={target_id},
                source="annotation_editor",
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self,
                "Annotations",
                f"Could not save annotations.\n\n{type(exc).__name__}: {exc}",
            )
            return
        self._load_current_target_annotations()
        self.accept()

    def _import_csv(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Import Annotation CSV",
            "",
            "CSV files (*.csv);;All files (*)",
        )
        if not path:
            return
        try:
            text = Path(path).expanduser().read_text(encoding="utf-8")
            _rows, warnings = import_target_annotation_csv(
                self._db_path,
                text,
                target_lengths=self._target_lengths(),
                source="csv_import",
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self,
                "Annotations",
                f"Could not import annotation CSV.\n\n{type(exc).__name__}: {exc}",
            )
            return
        self._load_current_target_annotations()
        if warnings:
            QMessageBox.information(
                self,
                "Annotations",
                "Annotation CSV was imported with warning(s):\n\n" + "\n".join(warnings),
            )
