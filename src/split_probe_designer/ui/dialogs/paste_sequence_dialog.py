from __future__ import annotations

# [P0014] begin
from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
    QSizePolicy,
)

from split_probe_designer.io.fasta_io import TargetRecord, make_target_record


class PasteSequenceDialog(QDialog):
    def __init__(self, parent=None, next_target_index: int = 1) -> None:
        super().__init__(parent)
        self._next_target_index = int(next_target_index)
        self._record: TargetRecord | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        self.setWindowTitle("Paste Sequence")
        self.resize(720, 420)

        root_layout = QVBoxLayout(self)

        description = QLabel(
            "Paste a single target sequence. Ambiguous bases are allowed at input stage. "
            "They will be classified but not rejected here."
        )
        description.setWordWrap(True)
        root_layout.addWidget(description)

        form_layout = QFormLayout()
        form_layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.target_name_edit = QLineEdit()
        self.target_name_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.target_name_edit.setPlaceholderText("target_name")
        form_layout.addRow("Target Name", self.target_name_edit)

        self.sequence_edit = QTextEdit()
        self.sequence_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.sequence_edit.setPlaceholderText("Paste sequence here")
        form_layout.addRow("Sequence", self.sequence_edit)
        root_layout.addLayout(form_layout)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.button_box.accepted.connect(self._accept_dialog)
        self.button_box.rejected.connect(self.reject)
        root_layout.addWidget(self.button_box)

    def _accept_dialog(self) -> None:
        target_name = self.target_name_edit.text().strip() or f"pasted_target_{self._next_target_index}"
        raw_sequence = self.sequence_edit.toPlainText()
        record = make_target_record(
            target_id=f"T{self._next_target_index:03d}",
            target_name=target_name,
            raw_sequence=raw_sequence,
        )

        if record.length == 0:
            QMessageBox.warning(
                self,
                "Empty Sequence",
                "Sequence text is empty after whitespace cleanup.",
            )
            return

        self._record = record
        self.accept()

    def get_record(self) -> TargetRecord | None:
        return self._record
# [P0014] end
