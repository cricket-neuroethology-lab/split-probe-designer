from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from split_probe_designer.db.history_db import (
    list_preview_snapshots,
    read_preview_snapshot,
)


# [P0025] begin
class PreviewSnapshotBrowserDialog(QDialog):
    """Read-only browser for preview snapshots stored in run_history."""

    def __init__(self, *, history_db_path: str | Path, parent=None) -> None:
        super().__init__(parent)
        self._history_db_path = Path(history_db_path).expanduser().resolve()
        self._snapshot_rows: list[dict[str, str]] = []
        self._selected_snapshot: dict[str, object] | None = None
        self._build_ui()
        self.reload_snapshots()

    def _build_ui(self) -> None:
        self.setWindowTitle("Preview Snapshot Browser")
        self.resize(980, 680)

        root_layout = QVBoxLayout(self)

        description = QLabel(
            "Browse preview snapshots saved in run_history. "
            "This dialog can return the selected snapshot so the working UI can reapply it."
        )
        description.setWordWrap(True)
        root_layout.addWidget(description)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.reload_button = QPushButton("Reload Snapshots")
        self.reload_button.clicked.connect(self.reload_snapshots)

        self.apply_selected_button = QPushButton("Apply Selected")
        self.apply_selected_button.clicked.connect(self._apply_selected_snapshot)

        self.status_label = QLabel("No snapshots loaded yet.")
        self.status_label.setWordWrap(True)

        top_row.addWidget(self.reload_button)
        top_row.addWidget(self.apply_selected_button)
        top_row.addWidget(self.status_label, 1)
        root_layout.addLayout(top_row)

        content_row = QHBoxLayout()
        content_row.setContentsMargins(0, 0, 0, 0)
        content_row.setSpacing(12)

        self.snapshot_list = QListWidget()
        self.snapshot_list.currentRowChanged.connect(self._load_selected_snapshot)
        content_row.addWidget(self.snapshot_list, 1)

        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)

        self.meta_label = QLabel("No snapshot selected.")
        self.meta_label.setWordWrap(True)
        right_col.addWidget(self.meta_label)

        self.preview_text_edit = QTextEdit()
        self.preview_text_edit.setReadOnly(True)
        right_col.addWidget(self.preview_text_edit, 1)

        content_row.addLayout(right_col, 2)
        root_layout.addLayout(content_row, 1)

        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        button_box.rejected.connect(self.reject)
        button_box.accepted.connect(self.accept)
        button_box.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        root_layout.addWidget(button_box)

    def selected_snapshot(self) -> dict[str, object] | None:
        return self._selected_snapshot

    def reload_snapshots(self) -> None:
        try:
            self._snapshot_rows = list_preview_snapshots(self._history_db_path, limit=100)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Preview Snapshot Reload Failed",
                f"Could not read preview snapshots:\n\n{exc}",
            )
            return

        self._selected_snapshot = None
        self.snapshot_list.clear()
        for row in self._snapshot_rows:
            title = row["display_name"] or row["run_id"]
            created_at = row["created_at"] or "<no timestamp>"
            item = QListWidgetItem(f"{title} | {created_at}")
            item.setData(256, row["run_id"])
            self.snapshot_list.addItem(item)

        self.status_label.setText(
            f"Loaded {len(self._snapshot_rows)} preview snapshot(s) from {self._history_db_path}"
        )

        if self._snapshot_rows:
            self.snapshot_list.setCurrentRow(0)
        else:
            self.meta_label.setText("No preview snapshots found.")
            self.preview_text_edit.setPlainText("")

    def _load_selected_snapshot(self, row_index: int) -> None:
        if row_index < 0 or row_index >= len(self._snapshot_rows):
            self._selected_snapshot = None
            self.meta_label.setText("No snapshot selected.")
            self.preview_text_edit.setPlainText("")
            return

        run_id = str(self._snapshot_rows[row_index]["run_id"])
        try:
            snapshot = read_preview_snapshot(self._history_db_path, run_id=run_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Preview Snapshot Read Failed",
                f"Could not read selected preview snapshot:\n\n{exc}",
            )
            return

        self._selected_snapshot = snapshot
        targets = snapshot.get("targets", [])
        self.meta_label.setText(
            " | ".join(
                [
                    f"run_id={snapshot.get('run_id', '')}",
                    f"display_name={snapshot.get('display_name', '')}",
                    f"genome_id={snapshot.get('genome_id', '')}",
                    f"adapter_library_id={snapshot.get('adapter_library_id', '')}",
                    f"score_profile_id={snapshot.get('score_profile_id', '')}",
                    f"primer3_profile_id={snapshot.get('primer3_profile_id', '')}",
                    f"annotation_mode={snapshot.get('annotation_mode', '')}",
                    f"targets={len(targets)}",
                    f"created_at={snapshot.get('created_at', '')}",
                ]
            )
        )
        self.preview_text_edit.setPlainText(str(snapshot.get("preview_text", "")))

    def _apply_selected_snapshot(self) -> None:
        if self._selected_snapshot is None:
            QMessageBox.warning(
                self,
                "No Snapshot Selected",
                "Select a preview snapshot before applying it.",
            )
            return
        self.accept()
# [P0025] end
