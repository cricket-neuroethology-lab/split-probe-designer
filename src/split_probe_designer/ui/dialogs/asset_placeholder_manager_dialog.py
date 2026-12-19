from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from split_probe_designer.db.asset_db import (
    delete_placeholder_asset,
    list_adapter_library_assets,
    list_genome_assets,
    list_primer3_profile_assets,
    list_score_profile_assets,
    register_placeholder_asset,
    set_placeholder_asset_enabled,
)
from split_probe_designer.paths import default_asset_store_dir


# [P0019] begin
class AssetPlaceholderManagerDialog(QDialog):
    """Minimal placeholder-asset registration dialog.

    P0020 adds disable/enable/delete controls for placeholder assets.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.reload_registry_preview()

    def _build_ui(self) -> None:
        self.setWindowTitle("Asset Placeholder Manager")
        self.resize(760, 620)

        root_layout = QVBoxLayout(self)

        description = QLabel(
            "Register, disable, enable, or delete placeholder assets so selector skeletons "
            "have something to read. This is not the final asset import workflow."
        )
        description.setWordWrap(True)
        root_layout.addWidget(description)

        form_layout = QFormLayout()
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(8)

        self.asset_type_combo = QComboBox()
        self.asset_type_combo.addItem("Genome", "genome")
        self.asset_type_combo.addItem("Adapter Library", "adapter_library")
        self.asset_type_combo.addItem("Score Profile", "score_profile")
        self.asset_type_combo.addItem("Primer3 Profile", "primer3_profile")

        self.asset_id_edit = QLineEdit()
        self.asset_id_edit.setPlaceholderText("asset_id")

        self.display_name_edit = QLineEdit()
        self.display_name_edit.setPlaceholderText("display_name")

        form_layout.addRow("Asset Type", self.asset_type_combo)
        form_layout.addRow("Asset ID", self.asset_id_edit)
        form_layout.addRow("Display Name", self.display_name_edit)
        root_layout.addLayout(form_layout)

        register_row = QHBoxLayout()
        register_row.setContentsMargins(0, 0, 0, 0)
        register_row.setSpacing(8)

        self.register_button = QPushButton("Register Placeholder")
        self.register_button.clicked.connect(self._register_placeholder)

        self.reload_button = QPushButton("Reload Preview")
        self.reload_button.clicked.connect(self.reload_registry_preview)

        register_row.addWidget(self.register_button)
        register_row.addWidget(self.reload_button)
        register_row.addStretch(1)
        root_layout.addLayout(register_row)

        manage_label = QLabel(
            "Management actions operate on Asset Type + Asset ID. "
            "Display Name is ignored for disable/enable/delete."
        )
        manage_label.setWordWrap(True)
        root_layout.addWidget(manage_label)

        manage_row = QHBoxLayout()
        manage_row.setContentsMargins(0, 0, 0, 0)
        manage_row.setSpacing(8)

        self.disable_button = QPushButton("Disable")
        self.disable_button.clicked.connect(self._disable_asset)

        self.enable_button = QPushButton("Enable")
        self.enable_button.clicked.connect(self._enable_asset)

        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete_asset)

        manage_row.addWidget(self.disable_button)
        manage_row.addWidget(self.enable_button)
        manage_row.addWidget(self.delete_button)
        manage_row.addStretch(1)
        root_layout.addLayout(manage_row)

        self.status_label = QLabel("No placeholder has been changed in this session.")
        self.status_label.setWordWrap(True)
        root_layout.addWidget(self.status_label)

        self.preview_text = QTextEdit()
        self.preview_text.setReadOnly(True)
        root_layout.addWidget(self.preview_text, 1)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.button_box.rejected.connect(self.reject)
        self.button_box.accepted.connect(self.accept)
        self.button_box.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        root_layout.addWidget(self.button_box)

    def _resolve_asset_db_path(self) -> Path:
        top_level = self.parent()
        if top_level is not None:
            runtime_context = getattr(top_level.window(), "runtime_context", None)
            if runtime_context is not None:
                asset_db_path = getattr(runtime_context, "asset_db_path", None)
                if asset_db_path:
                    return Path(asset_db_path).expanduser().resolve()
        return default_asset_store_dir() / "app_assets.sqlite3"

    def _render_section(self, title: str, items: list[dict[str, str]]) -> str:
        lines = [f"[{title}] count={len(items)}"]
        for item in items:
            enabled_text = "enabled" if str(item["is_enabled"]) == "1" else "disabled"
            lines.append(
                f"- {item['asset_id']} | {item['display_name']} | "
                f"status={item['status']} | {enabled_text}"
            )
        if not items:
            lines.append("- <empty>")
        return "\n".join(lines)

    def reload_registry_preview(self) -> None:
        db_path = self._resolve_asset_db_path()

        sections = [
            self._render_section("Genome", list_genome_assets(db_path, include_disabled=True)),
            self._render_section("Adapter Library", list_adapter_library_assets(db_path, include_disabled=True)),
            self._render_section("Score Profile", list_score_profile_assets(db_path, include_disabled=True)),
            self._render_section("Primer3 Profile", list_primer3_profile_assets(db_path, include_disabled=True)),
        ]
        self.preview_text.setPlainText("\n\n".join(sections))
        self.status_label.setText(f"Loaded placeholder asset registry from: {db_path}")

    def _current_asset_type(self) -> str:
        return str(self.asset_type_combo.currentData())

    def _current_asset_id(self) -> str:
        return self.asset_id_edit.text().strip()

    def _register_placeholder(self) -> None:
        db_path = self._resolve_asset_db_path()
        asset_type = self._current_asset_type()
        asset_id = self._current_asset_id()
        display_name = self.display_name_edit.text().strip()

        try:
            register_placeholder_asset(
                db_path,
                asset_type=asset_type,
                asset_id=asset_id,
                display_name=display_name,
                status="registered",
                is_enabled=1,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Placeholder Registration Failed",
                f"Could not register placeholder asset:\n\n{exc}",
            )
            return

        self.status_label.setText(
            f"Registered placeholder asset: type={asset_type}, asset_id={asset_id}, display_name={display_name}"
        )
        self.display_name_edit.clear()
        self.reload_registry_preview()

    def _disable_asset(self) -> None:
        db_path = self._resolve_asset_db_path()
        asset_type = self._current_asset_type()
        asset_id = self._current_asset_id()
        try:
            set_placeholder_asset_enabled(
                db_path,
                asset_type=asset_type,
                asset_id=asset_id,
                is_enabled=0,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Disable Asset Failed",
                f"Could not disable placeholder asset:\n\n{exc}",
            )
            return
        self.status_label.setText(f"Disabled placeholder asset: type={asset_type}, asset_id={asset_id}")
        self.reload_registry_preview()

    def _enable_asset(self) -> None:
        db_path = self._resolve_asset_db_path()
        asset_type = self._current_asset_type()
        asset_id = self._current_asset_id()
        try:
            set_placeholder_asset_enabled(
                db_path,
                asset_type=asset_type,
                asset_id=asset_id,
                is_enabled=1,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Enable Asset Failed",
                f"Could not enable placeholder asset:\n\n{exc}",
            )
            return
        self.status_label.setText(f"Enabled placeholder asset: type={asset_type}, asset_id={asset_id}")
        self.reload_registry_preview()

    def _delete_asset(self) -> None:
        db_path = self._resolve_asset_db_path()
        asset_type = self._current_asset_type()
        asset_id = self._current_asset_id()

        confirm = QMessageBox.question(
            self,
            "Delete Placeholder Asset",
            f"Delete placeholder asset?\n\nType={asset_type}\nAsset ID={asset_id}",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            delete_placeholder_asset(
                db_path,
                asset_type=asset_type,
                asset_id=asset_id,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Delete Asset Failed",
                f"Could not delete placeholder asset:\n\n{exc}",
            )
            return
        self.status_label.setText(f"Deleted placeholder asset: type={asset_type}, asset_id={asset_id}")
        self.reload_registry_preview()
# [P0019] end
