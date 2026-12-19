from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTextEdit,
    QVBoxLayout,
)


# [P0023] begin
class PreviewSetupDialog(QDialog):
    """Read-only preview dialog for the current Run Setup skeleton state."""

    def __init__(self, *, preview_text: str, parent=None) -> None:
        super().__init__(parent)
        self._preview_text = str(preview_text)
        self._build_ui()

    def _build_ui(self) -> None:
        self.setWindowTitle("Preview Setup")
        self.resize(860, 620)

        root_layout = QVBoxLayout(self)

        description = QLabel(
            "This dialog shows the current Run Setup skeleton state before execution. "
            "It is read-only and does not start any design job."
        )
        description.setWordWrap(True)
        root_layout.addWidget(description)

        self.preview_text_edit = QTextEdit()
        self.preview_text_edit.setReadOnly(True)
        self.preview_text_edit.setPlainText(self._preview_text)
        root_layout.addWidget(self.preview_text_edit, 1)

        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        button_box.rejected.connect(self.reject)
        button_box.accepted.connect(self.accept)
        button_box.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        root_layout.addWidget(button_box)
# [P0023] end
