from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QSizePolicy,
)
from PyQt5.QtCore import Qt

from split_probe_designer.ui.dialogs.run_design_parameters_model import (
    SECTION_NAMES,
    apply_run_design_parameters_to_current_setup,
    can_apply_run_design_parameters,
)


class RunDesignParametersViewerDialog(QDialog):
    def __init__(
        self,
        parent=None,
        *,
        snapshot: dict[str, Any],
        asset_db_path: str | Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._snapshot = dict(snapshot or {})
        self._asset_db_path = Path(asset_db_path).expanduser().resolve() if asset_db_path else None
        self._applied = False
        self.setWindowTitle("Design Parameters")
        self.resize(860, 680)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        root.addWidget(self._build_summary_group())

        tabs = QTabWidget(self)
        sections = dict(self._snapshot.get("sections") or {})
        for name in SECTION_NAMES:
            tabs.addTab(self._section_widget(dict(sections.get(name) or {})), name)
        tabs.addTab(self._raw_widget(), "Raw")
        root.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        self.apply_button = QPushButton("Apply to current setup", self)
        can_apply = self._asset_db_path is not None and can_apply_run_design_parameters(self._snapshot)
        self.apply_button.setEnabled(can_apply)
        if can_apply:
            self.apply_button.setToolTip("Apply saved snapshot values to the current working design parameters.")
        elif self._asset_db_path is None:
            self.apply_button.setToolTip("Current asset DB path is unavailable.")
        else:
            self.apply_button.setToolTip("This run does not contain editable design parameter snapshot values.")
        self.apply_button.clicked.connect(self._apply_to_current_setup)
        buttons.addButton(self.apply_button, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Close).clicked.connect(self.close)
        root.addWidget(buttons)

    def _build_summary_group(self) -> QGroupBox:
        group = QGroupBox("Run Snapshot", self)
        form = QFormLayout(group)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)

        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.addRow("Run ID", self._summary_value_label(self._snapshot.get("run_id")))
        form.addRow("Target", self._summary_value_label(self._snapshot.get("target_display")))
        form.addRow("Adapter", QLabel(str(self._snapshot.get("adapter_display") or ""), self))
        form.addRow("Preset ID", QLabel(str(self._snapshot.get("preset_id") or ""), self))
        form.addRow("Full-probe QC", QLabel(str(self._snapshot.get("full_probe_qc_engine") or "none"), self))
        form.addRow(
            "Annotation snapshots",
            QLabel(str(self._snapshot.get("annotation_snapshot_count") or 0), self),
        )
        return group

    def _summary_value_label(self, value: Any) -> QLabel:
        text = str(value or "")
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label.setMinimumWidth(0)
        label.setToolTip(text)
        return label

    def _section_widget(self, values: dict[str, Any]) -> QWidget:
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        if values:
            form = QFormLayout()
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            form.setSpacing(8)
            for key in sorted(values):
                value = values.get(key)
                if isinstance(value, (dict, list, tuple)):
                    text = QTextEdit(widget)
                    text.setReadOnly(True)
                    text.setPlainText(self._structured_text(value))
                    text.setMaximumHeight(132)
                    text.setMinimumWidth(0)
                    form.addRow(str(key), text)
                else:
                    label = QLabel(str(value), widget)
                    label.setWordWrap(True)
                    label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                    label.setMinimumWidth(0)
                    form.addRow(str(key), label)
            layout.addLayout(form)
        else:
            label = QLabel("No values were saved for this section.", widget)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addStretch(1)
        return widget

    @classmethod
    def _structured_text(cls, value: Any) -> str:
        def normalize(item: Any) -> Any:
            if isinstance(item, dict):
                return {str(key): normalize(child) for key, child in item.items()}
            if isinstance(item, (list, tuple)):
                return [normalize(child) for child in item]
            if item is None or isinstance(item, (str, int, float, bool)):
                return item
            return repr(item)

        return json.dumps(normalize(value), ensure_ascii=False, indent=2, sort_keys=True)

    def _raw_widget(self) -> QWidget:
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        text = QTextEdit(widget)
        text.setReadOnly(True)
        text.setPlainText(self._structured_text(self._snapshot))
        layout.addWidget(text)
        return widget

    def _apply_to_current_setup(self) -> None:
        if self._asset_db_path is None:
            QMessageBox.warning(self, "Design Parameters", "asset_db_path is not available.")
            return
        reply = QMessageBox.question(
            self,
            "Apply Design Parameters",
            "Apply this run's design parameter snapshot to the current setup?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            result = apply_run_design_parameters_to_current_setup(
                asset_db_path=self._asset_db_path,
                snapshot=self._snapshot,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Design Parameters",
                f"Could not apply design parameters.\n\n{type(exc).__name__}: {exc}",
            )
            return
        self._applied = True
        suffix = ""
        if not result.get("preset_available") and self._snapshot.get("preset_id"):
            suffix = "\n\nThe original preset ID is not available in the current DB; working values were applied."
        QMessageBox.information(
            self,
            "Design Parameters",
            "Design parameters were applied to the current setup." + suffix,
        )
        self.accept()

    def was_applied(self) -> bool:
        return self._applied
