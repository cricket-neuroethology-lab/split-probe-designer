from __future__ import annotations

from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
    QSizePolicy,
)


class ExportDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        sample_record: dict[str, Any] | None = None,
        displayed_count: int = 0,
        checked_count: int = 0,
        adapter_display: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.resize(760, 560)

        self._sample_record = dict(sample_record or {})
        self._displayed_count = max(0, int(displayed_count or 0))
        self._checked_count = max(0, int(checked_count or 0))
        self._adapter_display = str(adapter_display or "").strip() or "Unknown"

        self._build_ui()
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        target_group = QGroupBox("Export Scope", self)
        target_layout = QVBoxLayout(target_group)
        self._scope_all_radio = QRadioButton(f"All displayed ({self._displayed_count})", target_group)
        self._scope_checked_radio = QRadioButton(f"Checked only ({self._checked_count})", target_group)
        if self._checked_count > 0:
            self._scope_checked_radio.setChecked(True)
        else:
            self._scope_all_radio.setChecked(True)
            self._scope_checked_radio.setEnabled(False)
        target_layout.addWidget(self._scope_all_radio)
        target_layout.addWidget(self._scope_checked_radio)
        target_layout.addStretch(1)
        top_row.addWidget(target_group, 1)

        format_group = QGroupBox("Format", self)
        format_layout = QFormLayout(format_group)
        format_layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self._format_combo = QComboBox(format_group)
        self._format_combo.addItems(["FASTA", "SVG"])
        format_layout.addRow("Output format", self._format_combo)
        self._format_note = QLabel(
            "SVG export writes one SVG per row in the selected scope.",
            format_group,
        )
        self._format_note.setWordWrap(True)
        format_layout.addRow(self._format_note)
        top_row.addWidget(format_group, 1)

        root.addLayout(top_row)

        name_group = QGroupBox("Normalized Target Name", self)
        name_form = QFormLayout(name_group)
        name_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self._use_normalized_target_checkbox = QCheckBox("Use normalized target name", name_group)
        self._prefix_edit = QLineEdit(name_group)
        self._normalized_target_edit = QLineEdit(name_group)
        self._prefix_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._normalized_target_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._prefix_edit.setPlaceholderText("Optional prefix")
        self._normalized_target_edit.setPlaceholderText("Normalized target name")

        name_form.addRow(self._use_normalized_target_checkbox)
        name_form.addRow("Prefix", self._prefix_edit)
        name_form.addRow("Target name", self._normalized_target_edit)

        suffix_note = QLabel(
            "Arm suffix is fixed and always appended as P1 / P2.",
            name_group,
        )
        suffix_note.setWordWrap(True)
        name_form.addRow(suffix_note)

        root.addWidget(name_group)

        header_group = QGroupBox("Header Fields", self)
        header_layout = QVBoxLayout(header_group)

        field_row_1 = QHBoxLayout()
        field_row_1.setSpacing(10)
        self._include_rank_checkbox = QCheckBox("rank", header_group)
        self._include_candidate_checkbox = QCheckBox("candidate_id", header_group)
        self._include_target_checkbox = QCheckBox("target", header_group)
        self._include_arm_checkbox = QCheckBox("arm", header_group)
        self._include_arm_checkbox.setChecked(True)
        self._include_arm_checkbox.setEnabled(False)

        self._include_rank_checkbox.setChecked(True)
        self._include_candidate_checkbox.setChecked(True)
        self._include_target_checkbox.setChecked(True)

        field_row_1.addWidget(self._include_rank_checkbox)
        field_row_1.addWidget(self._include_candidate_checkbox)
        field_row_1.addWidget(self._include_target_checkbox)
        field_row_1.addWidget(self._include_arm_checkbox)
        field_row_1.addStretch(1)
        header_layout.addLayout(field_row_1)

        field_row_2 = QHBoxLayout()
        field_row_2.setSpacing(10)
        self._include_tile_checkbox = QCheckBox("tile", header_group)
        self._include_penalty_checkbox = QCheckBox("penalty", header_group)
        self._include_adapter_checkbox = QCheckBox("adapter", header_group)
        self._include_tile_checkbox.setChecked(True)
        self._include_penalty_checkbox.setChecked(True)
        self._include_adapter_checkbox.setChecked(True)
        self._include_adapter_checkbox.setToolTip(
            "Include the selected adapter pair name in FASTA headers"
        )
        field_row_2.addWidget(self._include_tile_checkbox)
        field_row_2.addWidget(self._include_penalty_checkbox)
        field_row_2.addWidget(self._include_adapter_checkbox)
        field_row_2.addStretch(1)
        header_layout.addLayout(field_row_2)

        root.addWidget(header_group)

        preview_group = QGroupBox("Preview", self)
        preview_layout = QVBoxLayout(preview_group)
        self._preview = QPlainTextEdit(preview_group)
        self._preview.setReadOnly(True)
        self._preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        preview_layout.addWidget(self._preview, 1)
        root.addWidget(preview_group, 1)

        button_box = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        self._export_now_button = button_box.addButton("Export", QDialogButtonBox.AcceptRole)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        button_box.button(QDialogButtonBox.Close).clicked.connect(self.reject)
        root.addWidget(button_box)

        widgets = [
            self._scope_all_radio,
            self._scope_checked_radio,
            self._format_combo,
            self._use_normalized_target_checkbox,
            self._prefix_edit,
            self._normalized_target_edit,
            self._include_rank_checkbox,
            self._include_candidate_checkbox,
            self._include_target_checkbox,
            self._include_tile_checkbox,
            self._include_penalty_checkbox,
            self._include_adapter_checkbox,
        ]
        for widget in widgets:
            if hasattr(widget, "toggled"):
                widget.toggled.connect(self._refresh_preview)
            if hasattr(widget, "textChanged"):
                widget.textChanged.connect(self._refresh_preview)
            if hasattr(widget, "currentTextChanged"):
                widget.currentTextChanged.connect(self._refresh_preview)

    def _record_value(self, *keys: str) -> str:
        for key in keys:
            value = self._sample_record.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
        return ""

    def _resolved_target_name(self) -> str:
        if self._use_normalized_target_checkbox.isChecked():
            normalized = self._normalized_target_edit.text().strip()
            if normalized:
                return normalized
        return (
            self._record_value("target_display", "target_name", "target_id")
            or "target"
        )

    def _resolved_penalty(self) -> str:
        return self._record_value(
            "primer3_penalty",
            "total_penalty",
            "base_total_penalty",
            "penalty",
        )

    def _resolved_rank(self) -> str:
        return self._record_value("final_rank_display", "final_rank", "rank")

    def _resolved_tile(self) -> str:
        start = self._record_value("tile_start_1based")
        end = self._record_value("tile_end_1based")
        if start and end:
            return f"{start}-{end}"
        return ""

    def _build_fasta_header(self, arm_suffix: str) -> str:
        parts: list[str] = []
        prefix = self._prefix_edit.text().strip()

        if self._include_target_checkbox.isChecked():
            target_name = self._resolved_target_name()
            if prefix:
                parts.append(f"{prefix}{target_name}")
            else:
                parts.append(target_name)

        if self._include_rank_checkbox.isChecked():
            rank = self._resolved_rank()
            if rank:
                parts.append(f"rank={rank}")

        if self._include_candidate_checkbox.isChecked():
            candidate_id = self._record_value("candidate_id")
            if candidate_id:
                parts.append(f"candidate={candidate_id}")

        if self._include_tile_checkbox.isChecked():
            tile = self._resolved_tile()
            if tile:
                parts.append(f"tile={tile}")

        if self._include_penalty_checkbox.isChecked():
            penalty = self._resolved_penalty()
            if penalty:
                parts.append(f"penalty={penalty}")

        if self._include_adapter_checkbox.isChecked():
            if self._adapter_display:
                parts.append(f"adapter={self._adapter_display}")

        parts.append(arm_suffix)
        return ">" + "|".join([p for p in parts if p])


    def export_settings(self) -> dict[str, Any]:
        return {
            "scope": "checked" if self._scope_checked_radio.isChecked() else "all",
            "format": self._format_combo.currentText().strip().upper(),
            "use_normalized_target_name": self._use_normalized_target_checkbox.isChecked(),
            "prefix": self._prefix_edit.text().strip(),
            "normalized_target_name": self._normalized_target_edit.text().strip(),
            "include_rank": self._include_rank_checkbox.isChecked(),
            "include_candidate_id": self._include_candidate_checkbox.isChecked(),
            "include_target": self._include_target_checkbox.isChecked(),
            "include_tile": self._include_tile_checkbox.isChecked(),
            "include_penalty": self._include_penalty_checkbox.isChecked(),
            "include_adapter": self._include_adapter_checkbox.isChecked(),
        }

    def _refresh_preview(self) -> None:
        fmt = self._format_combo.currentText().strip().upper()
        effective_count = (
            self._checked_count if self._scope_checked_radio.isChecked() else self._displayed_count
        )
        self._export_now_button.setEnabled(effective_count > 0)

        if fmt == "SVG":
            scope = "Checked only" if self._scope_checked_radio.isChecked() else "All displayed"
            target_name = self._resolved_target_name()
            prefix = self._prefix_edit.text().strip()
            if prefix:
                target_name = f"{prefix}{target_name}"
            preview_lines = [
                "[SVG export preview]",
                f"Scope: {scope}",
                "SVG export writes one file per row in the selected scope.",
                f"Name basis: {target_name}",
                "Suffix rule: P1 / P2 suffix is reserved for FASTA headers.",
            ]
            self._preview.setPlainText("\n".join(preview_lines))
            return

        p1 = self._build_fasta_header("P1")
        p2 = self._build_fasta_header("P2")
        p1_sequence = self._record_value("p1_full_seq_dna", "left_aug", "left_probe")
        p2_sequence = self._record_value("p2_full_seq_dna", "right_aug", "right_probe")
        preview_lines = [
            "[FASTA export preview]",
            p1,
            p1_sequence or "[sequence unavailable in preview]",
            p2,
            p2_sequence or "[sequence unavailable in preview]",
        ]
        self._preview.setPlainText("\n".join(preview_lines))
