from __future__ import annotations

from pathlib import Path

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.db.asset_db import (
    create_design_parameter_preset,
    delete_design_parameter_preset,
    ensure_design_parameter_preset_schema,
    get_design_parameter_preset,
    get_run_selector_state,
    list_design_parameter_presets,
    set_run_selector_state,
    update_design_parameter_preset,
)
from split_probe_designer.utils.design_parameters_state import (
    load_design_parameters_working_json,
    save_design_parameters_working_json,
)


# [P0059b-r2b] begin
class DesignParametersDialog(QDialog):
    """Unified design-parameter dialog backed by SQL presets."""

    def __init__(self, parent=None, *, db_path: str | Path, preset_id: str = "") -> None:
        super().__init__(parent)
        self._db_path = str(Path(db_path).expanduser().resolve())
        self._loaded_preset_id = str(preset_id or "").strip()
        self._current_loaded_sections: dict[str, dict[str, object]] = {}
        self.setWindowTitle("Design Parameters")
        self.resize(980, 760)

        ensure_design_parameter_preset_schema(self._db_path)
        self._ensure_builtin_presets()
        state = get_run_selector_state(self._db_path)
        self._loaded_full_probe_qc_engine = str(
            state.get("full_probe_qc_engine", "none") or "none"
        ).strip() or "none"
        if not self._loaded_preset_id:
            self._loaded_preset_id = str(state.get("selected_sweep_preset", "") or "").strip()

        self._build_ui()
        self._reload_preset_combo(preferred_preset_id=self._loaded_preset_id)
        self._load_selected_preset_into_editor()
        self._restore_working_snapshot_if_available()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        root.addWidget(self._build_preset_group(), 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)

        body = QWidget(scroll)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        body_layout.addWidget(self._build_sweep_group(), 0)
        body_layout.addWidget(self._build_search_group(), 0)
        body_layout.addWidget(self._build_primer3_group(), 0)
        body_layout.addWidget(self._build_structure_qc_group(), 0)
        body_layout.addWidget(self._build_scoring_group(), 0)
        body_layout.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # [P0060b-r4e] begin
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel, parent=self)
        apply_button = buttons.button(QDialogButtonBox.Apply)
        apply_button.setText("Apply")
        apply_button.clicked.connect(self._apply_and_close)
        cancel_button = buttons.button(QDialogButtonBox.Cancel)
        cancel_button.clicked.connect(self.reject)
        root.addWidget(buttons, 0)
        # [P0060b-r4e] end

    def _build_preset_group(self) -> QGroupBox:
        group = QGroupBox("Preset")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.preset_combo = QComboBox(self)

        self.load_button = QPushButton("Load", self)
        self.save_as_new_button = QPushButton("Save as New", self)
        self.update_button = QPushButton("Update", self)
        self.delete_button = QPushButton("Delete", self)

        self.load_button.clicked.connect(self._load_selected_preset_into_editor)
        self.save_as_new_button.clicked.connect(self._save_as_new_preset)
        self.update_button.clicked.connect(self._update_current_preset)
        self.delete_button.clicked.connect(self._delete_current_preset)

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(8)
        preset_row.addWidget(QLabel("Preset", self), 0)
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.load_button, 0)
        preset_row.addWidget(self.save_as_new_button, 0)
        preset_row.addWidget(self.update_button, 0)
        preset_row.addWidget(self.delete_button, 0)
        layout.addLayout(preset_row)

        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        return group

    def _build_two_column_group(
        self,
        title: str,
        rows: list[tuple[str, QWidget]],
    ) -> QGroupBox:
        group = QGroupBox(title)
        root = QHBoxLayout(group)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(20)

        left_form = QFormLayout()
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setHorizontalSpacing(12)
        left_form.setVerticalSpacing(8)

        right_form = QFormLayout()
        right_form.setContentsMargins(0, 0, 0, 0)
        right_form.setHorizontalSpacing(12)
        right_form.setVerticalSpacing(8)

        split_index = (len(rows) + 1) // 2
        left_rows = rows[:split_index]
        right_rows = rows[split_index:]

        for label, widget in left_rows:
            left_form.addRow(label, widget)
        for label, widget in right_rows:
            right_form.addRow(label, widget)

        root.addLayout(left_form, 1)
        root.addLayout(right_form, 1)
        return group

    def _ordered_spinbox_guard(
        self,
        lower_spinbox,
        middle_spinbox,
        upper_spinbox,
    ):
        def _guard(_value):
            lower_value = float(lower_spinbox.value())
            middle_value = float(middle_spinbox.value())
            upper_value = float(upper_spinbox.value())

            if lower_value > middle_value:
                middle_spinbox.blockSignals(True)
                middle_spinbox.setValue(lower_value)
                middle_spinbox.blockSignals(False)
                middle_value = float(middle_spinbox.value())

            if middle_value > upper_value:
                upper_spinbox.blockSignals(True)
                upper_spinbox.setValue(middle_value)
                upper_spinbox.blockSignals(False)
                upper_value = float(upper_spinbox.value())

            if lower_value > middle_value:
                middle_spinbox.blockSignals(True)
                middle_spinbox.setValue(lower_value)
                middle_spinbox.blockSignals(False)

        return _guard

    def _build_sweep_group(self) -> QGroupBox:
        self.half_len_min = QSpinBox(self)
        self.half_len_min.setRange(1, 200)

        self.half_len_pref = QSpinBox(self)
        self.half_len_pref.setRange(1, 200)

        self.half_len_max = QSpinBox(self)
        self.half_len_max.setRange(1, 200)

        self.scan_step = QSpinBox(self)
        self.scan_step.setRange(1, 50)

        self.fixed_gap_length_label = QLabel("2 nt", self)
        self.fixed_gap_length_label.setWordWrap(True)

        self.derived_full_len_min_label = QLabel("N/A", self)
        self.derived_full_len_pref_label = QLabel("N/A", self)
        self.derived_full_len_max_label = QLabel("N/A", self)

        self.half_len_min.setKeyboardTracking(False)
        self.half_len_pref.setKeyboardTracking(False)
        self.half_len_max.setKeyboardTracking(False)

        # [P0060b-r4g] begin
        self.half_len_min.editingFinished.connect(
            lambda: self._enforce_int_triplet(
                self.half_len_min,
                self.half_len_pref,
                self.half_len_max,
                changed="min",
            )
        )
        self.half_len_pref.editingFinished.connect(
            lambda: self._enforce_int_triplet(
                self.half_len_min,
                self.half_len_pref,
                self.half_len_max,
                changed="pref",
            )
        )
        self.half_len_max.editingFinished.connect(
            lambda: self._enforce_int_triplet(
                self.half_len_min,
                self.half_len_pref,
                self.half_len_max,
                changed="max",
            )
        )
        # [P0060b-r4g] end

        for widget in (self.half_len_min, self.half_len_pref, self.half_len_max):
            widget.valueChanged.connect(self._update_geometry_summary_labels)
            widget.valueChanged.connect(self._update_summary_label)

        group = self._build_two_column_group(
            "Split-probe Geometry / Sweep",
            [
                ("Target-complementary arm length min (nt per side)", self.half_len_min),
                ("Target-complementary arm length preferred (nt per side)", self.half_len_pref),
                ("Target-complementary arm length max (nt per side)", self.half_len_max),
                ("Gap length (fixed)", self.fixed_gap_length_label),
                ("Full-probe length min (derived)", self.derived_full_len_min_label),
                ("Full-probe length preferred (derived)", self.derived_full_len_pref_label),
                ("Full-probe length max (derived)", self.derived_full_len_max_label),
                ("Sweep step (nt)", self.scan_step),
            ],
        )
        self._update_geometry_summary_labels()
        return group

    def _build_search_group(self) -> QGroupBox:

        self.percent_identity = QDoubleSpinBox(self)
        self.percent_identity.setRange(0.0, 100.0)
        self.percent_identity.setDecimals(1)

        self.query_coverage = QDoubleSpinBox(self)
        self.query_coverage.setRange(0.0, 100.0)
        self.query_coverage.setDecimals(1)

        self.max_hsps = QSpinBox(self)
        self.max_hsps.setRange(1, 100)


        return self._build_two_column_group(
            "Search / Off-target",
            [
                ("Percent identity", self.percent_identity),
                ("Query coverage", self.query_coverage),
                ("Max HSPs", self.max_hsps),
            ],
        )

    def _build_primer3_group(self) -> QGroupBox:
        self.tm_min = QDoubleSpinBox(self)
        self.tm_min.setRange(0.0, 120.0)
        self.tm_min.setDecimals(1)
        self.tm_pref = QDoubleSpinBox(self)
        self.tm_pref.setRange(0.0, 120.0)
        self.tm_pref.setDecimals(1)
        self.tm_max = QDoubleSpinBox(self)
        self.tm_max.setRange(0.0, 120.0)
        self.tm_max.setDecimals(1)

        self.tm_min.valueChanged.connect(
            self._ordered_spinbox_guard(
                self.tm_min,
                self.tm_pref,
                self.tm_max,
            )
        )
        self.tm_pref.valueChanged.connect(
            self._ordered_spinbox_guard(
                self.tm_min,
                self.tm_pref,
                self.tm_max,
            )
        )
        self.tm_max.valueChanged.connect(
            self._ordered_spinbox_guard(
                self.tm_min,
                self.tm_pref,
                self.tm_max,
            )
        )

        self.gc_min = QDoubleSpinBox(self)
        self.gc_min.setRange(0.0, 100.0)
        self.gc_min.setDecimals(1)

        self.gc_max = QDoubleSpinBox(self)
        self.gc_max.setRange(0.0, 100.0)
        self.gc_max.setDecimals(1)


        # [P0060b-r4g] begin
        self.gc_min.valueChanged.connect(
            lambda _value: self._enforce_float_pair(
                self.gc_min,
                self.gc_max,
                changed="min",
            )
        )
        self.gc_max.valueChanged.connect(
            lambda _value: self._enforce_float_pair(
                self.gc_min,
                self.gc_max,
                changed="max",
            )
        )
        # [P0060b-r4g] end

        return self._build_two_column_group(
            "Primer3 / Oligo Quality",
            [
                ("Tm min", self.tm_min),
                ("Tm preferred", self.tm_pref),
                ("Tm max", self.tm_max),
                ("GC min", self.gc_min),
                ("GC max", self.gc_max),
            ],
        )

    def _build_structure_qc_group(self) -> QGroupBox:
        self.full_probe_qc_engine_combo = QComboBox(self)
        self.full_probe_qc_engine_combo.addItem("None", "none")
        self.full_probe_qc_engine_combo.addItem("RNAstructure", "rnastructure")
        self.full_probe_qc_engine_combo.addItem("ViennaRNA", "viennarna")
        engine_index = self.full_probe_qc_engine_combo.findData(self._loaded_full_probe_qc_engine)
        self.full_probe_qc_engine_combo.setCurrentIndex(engine_index if engine_index >= 0 else 0)
        self.full_probe_qc_engine_combo.currentIndexChanged.connect(self._on_engine_changed)

        self.structure_alert_threshold = QDoubleSpinBox(self)
        self.structure_alert_threshold.setRange(0.0, 100000.0)
        self.structure_alert_threshold.setDecimals(2)

        self.structure_reject_threshold = QDoubleSpinBox(self)
        self.structure_reject_threshold.setRange(0.0, 100000.0)
        self.structure_reject_threshold.setDecimals(2)

        self.structure_penalty_weight = QDoubleSpinBox(self)
        self.structure_penalty_weight.setRange(0.0, 100000.0)
        self.structure_penalty_weight.setDecimals(2)

        self.structure_engine_note = QLabel(self)
        self.structure_engine_note.setWordWrap(True)

        for widget in (
            self.structure_alert_threshold,
            self.structure_reject_threshold,
            self.structure_penalty_weight,
        ):
            widget.valueChanged.connect(self._update_summary_label)

        group = self._build_two_column_group(
            "Full-probe Structure QC",
            [
                ("Engine", self.full_probe_qc_engine_combo),
                ("Alert threshold (raw score)", self.structure_alert_threshold),
                ("Reject threshold (raw score)", self.structure_reject_threshold),
                ("Penalty weight", self.structure_penalty_weight),
                ("", self.structure_engine_note),
            ],
        )
        self._structure_qc_group = group
        self._update_structure_qc_visibility()
        return group

    def _build_scoring_group(self) -> QGroupBox:
        # Keep hidden compatibility widgets for existing presets / working JSON.
        self.offtarget_penalty = QDoubleSpinBox(self)
        self.offtarget_penalty.setRange(0.0, 1000.0)
        self.offtarget_penalty.setDecimals(2)
        self.offtarget_penalty.hide()

        self.tm_penalty = QDoubleSpinBox(self)
        self.tm_penalty.setRange(0.0, 1000.0)
        self.tm_penalty.setDecimals(2)

        self.gc_penalty = QDoubleSpinBox(self)
        self.gc_penalty.setRange(0.0, 1000.0)
        self.gc_penalty.setDecimals(2)

        self.repeat_penalty = QDoubleSpinBox(self)
        self.repeat_penalty.setRange(0.0, 1000.0)
        self.repeat_penalty.setDecimals(2)
        self.repeat_penalty.hide()

        self.primer3_penalty_weight = QDoubleSpinBox(self)
        self.primer3_penalty_weight.setRange(0.0, 1000.0)
        self.primer3_penalty_weight.setDecimals(2)
        self.primer3_penalty_weight.setValue(1.0)

        self.tm_balance_penalty_weight = QDoubleSpinBox(self)
        self.tm_balance_penalty_weight.setRange(0.0, 1000.0)
        self.tm_balance_penalty_weight.setDecimals(2)
        self.tm_balance_penalty_weight.setValue(0.8)

        self.gc_balance_penalty_weight = QDoubleSpinBox(self)
        self.gc_balance_penalty_weight.setRange(0.0, 1000.0)
        self.gc_balance_penalty_weight.setDecimals(2)
        self.gc_balance_penalty_weight.setValue(0.4)

        self.structure_qc_penalty_weight = QDoubleSpinBox(self)
        self.structure_qc_penalty_weight.setRange(0.0, 1000.0)
        self.structure_qc_penalty_weight.setDecimals(2)
        self.structure_qc_penalty_weight.setValue(1.2)

        return self._build_two_column_group(
            "Scoring / Ranking",
            [
                ("Tm penalty", self.tm_penalty),
                ("GC penalty", self.gc_penalty),
                ("Primer3 weight", self.primer3_penalty_weight),
                ("Tm balance weight", self.tm_balance_penalty_weight),
                ("GC balance weight", self.gc_balance_penalty_weight),
                ("Structure QC weight", self.structure_qc_penalty_weight),
            ],
        )

    def _on_engine_changed(self) -> None:
        self._update_structure_qc_visibility()
        self._update_summary_label()

    def _update_structure_qc_visibility(self) -> None:
        engine = self._current_full_probe_qc_engine()
        enabled = engine in {"viennarna", "rnastructure"}
        note = (
            "Single-structure QC is disabled. Primer3 results will be used as the deepest available result layer."
            if not enabled
            else f"Single-structure QC is enabled with the {engine} engine. These thresholds control alerting, rejection, and score penalty."
        )
        if hasattr(self, "_structure_qc_group"):
            self._structure_qc_group.setEnabled(enabled)
        self.structure_engine_note.setText(note)

    def _ensure_builtin_presets(self) -> None:
        rows = list_design_parameter_presets(self._db_path, is_enabled=None)
        existing = {str(row.get("preset_id") or "") for row in rows}
        if "default" not in existing:
            create_design_parameter_preset(
                self._db_path,
                preset_id="default",
                preset_name="Default",
            )
        if "stringent_offtarget" not in existing:
            create_design_parameter_preset(
                self._db_path,
                preset_id="stringent_offtarget",
                preset_name="Stringent Off-target",
                search={
                    "percent_identity": 90.0,
                    "query_coverage": 100.0,
                    "max_hsps": 1,
                    "full_length_mode": True,
                },
                scoring={
                    "offtarget_penalty": 150.0,
                    "tm_penalty": 10.0,
                    "gc_penalty": 10.0,
                    "repeat_penalty": 25.0,
                },
            )
        if "relaxed_sweep" not in existing:
            create_design_parameter_preset(
                self._db_path,
                preset_id="relaxed_sweep",
                preset_name="Relaxed Sweep",
                sweep={
                    "probe_len_min": 16,
                    "probe_len_pref": 20,
                    "probe_len_max": 28,
                    "half_len_min": 8,
                    "half_len_pref": 10,
                    "half_len_max": 14,
                    "scan_step": 1,
                },
            )

    def _reload_preset_combo(self, *, preferred_preset_id: str = "") -> None:
        current_id = str(preferred_preset_id or "").strip()
        rows = list_design_parameter_presets(self._db_path, is_enabled=True)

        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        selected_index = 0

        for row_index, row in enumerate(rows):
            preset_id = str(row.get("preset_id") or "").strip()
            preset_name = str(row.get("preset_name") or preset_id).strip()
            self.preset_combo.addItem(f"{preset_name} [{preset_id}]", preset_id)
            if preset_id == current_id:
                selected_index = row_index

        if self.preset_combo.count() > 0:
            self.preset_combo.setCurrentIndex(selected_index)
        self.preset_combo.blockSignals(False)
        self._update_summary_label()

    def _current_preset_id(self) -> str:
        return str(self.preset_combo.currentData() or "").strip()

    def _current_full_probe_qc_engine(self) -> str:
        return str(self.full_probe_qc_engine_combo.currentData() or "none").strip() or "none"

    # [P0060b-r4g] begin
    def _set_widget_value_safely(self, widget, value: int | float) -> None:
        was_blocked = widget.blockSignals(True)
        try:
            widget.setValue(value)
        finally:
            widget.blockSignals(was_blocked)

    def _enforce_int_triplet(
        self,
        min_widget: QSpinBox,
        pref_widget: QSpinBox,
        max_widget: QSpinBox,
        *,
        changed: str,
    ) -> None:
        min_value = int(min_widget.value())
        pref_value = int(pref_widget.value())
        max_value = int(max_widget.value())

        if changed == "min":
            pref_value = max(pref_value, min_value)
            max_value = max(max_value, pref_value)
        elif changed == "pref":
            min_value = min(min_value, pref_value)
            max_value = max(max_value, pref_value)
        elif changed == "max":
            pref_value = min(pref_value, max_value)
            min_value = min(min_value, pref_value)

        self._set_widget_value_safely(min_widget, min_value)
        self._set_widget_value_safely(pref_widget, pref_value)
        self._set_widget_value_safely(max_widget, max_value)

    def _enforce_float_triplet(
        self,
        min_widget: QDoubleSpinBox,
        pref_widget: QDoubleSpinBox,
        max_widget: QDoubleSpinBox,
        *,
        changed: str,
    ) -> None:
        min_value = float(min_widget.value())
        pref_value = float(pref_widget.value())
        max_value = float(max_widget.value())

        if changed == "min":
            pref_value = max(pref_value, min_value)
            max_value = max(max_value, pref_value)
        elif changed == "pref":
            min_value = min(min_value, pref_value)
            max_value = max(max_value, pref_value)
        elif changed == "max":
            pref_value = min(pref_value, max_value)
            min_value = min(min_value, pref_value)

        self._set_widget_value_safely(min_widget, min_value)
        self._set_widget_value_safely(pref_widget, pref_value)
        self._set_widget_value_safely(max_widget, max_value)

    def _enforce_float_pair(
        self,
        min_widget: QDoubleSpinBox,
        max_widget: QDoubleSpinBox,
        *,
        changed: str,
    ) -> None:
        min_value = float(min_widget.value())
        max_value = float(max_widget.value())

        if changed == "min":
            max_value = max(max_value, min_value)
        elif changed == "max":
            min_value = min(min_value, max_value)

        self._set_widget_value_safely(min_widget, min_value)
        self._set_widget_value_safely(max_widget, max_value)
    # [P0060b-r4g] end

    def _fixed_gap_length_nt(self) -> int:
        return 2

    def _derived_full_probe_length(self, arm_length_per_side: int) -> int:
        return int(2 * int(arm_length_per_side) + self._fixed_gap_length_nt())

    def _update_geometry_summary_labels(self) -> None:
        self.derived_full_len_min_label.setText(
            f"{self._derived_full_probe_length(int(self.half_len_min.value()))} nt"
        )
        self.derived_full_len_pref_label.setText(
            f"{self._derived_full_probe_length(int(self.half_len_pref.value()))} nt"
        )
        self.derived_full_len_max_label.setText(
            f"{self._derived_full_probe_length(int(self.half_len_max.value()))} nt"
        )

    def _working_snapshot_payload(self) -> dict[str, object]:
        sections = self._collect_sections()
        return {
            "preset_id": self._current_preset_id(),
            "full_probe_qc_engine": self._current_full_probe_qc_engine(),
            "sweep": dict(sections.get("sweep") or {}),
            "search": dict(sections.get("search") or {}),
            "primer3": dict(sections.get("primer3") or {}),
            "scoring": dict(sections.get("scoring") or {}),
        }

    def _restore_working_snapshot_if_available(self) -> None:
        payload = load_design_parameters_working_json()
        if not payload:
            return

        preset_id = str(payload.get("preset_id", "") or "").strip()
        if preset_id:
            combo_index = self.preset_combo.findData(preset_id)
            if combo_index >= 0:
                self.preset_combo.setCurrentIndex(combo_index)
                self._loaded_preset_id = preset_id

        engine = str(payload.get("full_probe_qc_engine", "none") or "none").strip() or "none"
        engine_index = self.full_probe_qc_engine_combo.findData(engine)
        self.full_probe_qc_engine_combo.setCurrentIndex(engine_index if engine_index >= 0 else 0)

        sections = {
            "sweep": dict(payload.get("sweep") or {}),
            "search": dict(payload.get("search") or {}),
            "primer3": dict(payload.get("primer3") or {}),
            "scoring": dict(payload.get("scoring") or {}),
        }
        if any(sections.values()):
            self._apply_sections(sections)
        self._update_summary_label()

    def _validate_before_apply(self) -> bool:
        half_len_min = int(self.half_len_min.value())
        half_len_pref = int(self.half_len_pref.value())
        half_len_max = int(self.half_len_max.value())

        if not (half_len_min <= half_len_pref <= half_len_max):
            QMessageBox.warning(
                self,
                "Invalid design parameters",
                "Target-complementary arm lengths must satisfy min <= preferred <= max.",
            )
            return False

        tm_min = float(self.tm_min.value())
        tm_pref = float(self.tm_pref.value())
        tm_max = float(self.tm_max.value())

        if not (tm_min <= tm_pref <= tm_max):
            QMessageBox.warning(
                self,
                "Invalid design parameters",
                "Tm values must satisfy min <= preferred <= max.",
            )
            return False

        gc_min = float(self.gc_min.value())
        gc_max = float(self.gc_max.value())

        if gc_min > gc_max:
            QMessageBox.warning(
                self,
                "Invalid design parameters",
                "GC values must satisfy min <= max.",
            )
            return False

        return True

    def _collect_sections(self) -> dict[str, dict[str, object]]:
        return {
            "sweep": {
                "probe_len_min": self._derived_full_probe_length(int(self.half_len_min.value())),
                "probe_len_pref": self._derived_full_probe_length(int(self.half_len_pref.value())),
                "probe_len_max": self._derived_full_probe_length(int(self.half_len_max.value())),
                "half_len_min": int(self.half_len_min.value()),
                "half_len_pref": int(self.half_len_pref.value()),
                "half_len_max": int(self.half_len_max.value()),
                "scan_step": int(self.scan_step.value()),
            },
            "search": {
                "bt2_enabled": True,
                "blast_enabled": True,
                "percent_identity": float(self.percent_identity.value()),
                "query_coverage": float(self.query_coverage.value()),
                "max_hsps": int(self.max_hsps.value()),
                "full_length_mode": True,
            },
            "primer3": {
                "tm_min": float(self.tm_min.value()),
                "tm_pref": float(self.tm_pref.value()),
                "tm_max": float(self.tm_max.value()),
                "gc_min": float(self.gc_min.value()),
                "gc_max": float(self.gc_max.value()),
                "adaptor_aware_quality": False,
            },
            "scoring": {
                "offtarget_penalty": float(self.offtarget_penalty.value()),
                "tm_penalty": float(self.tm_penalty.value()),
                "gc_penalty": float(self.gc_penalty.value()),
                "repeat_penalty": float(self.repeat_penalty.value()),
                "primer3_penalty_weight": float(self.primer3_penalty_weight.value()),
                "tm_balance_penalty_weight": float(self.tm_balance_penalty_weight.value()),
                "gc_balance_penalty_weight": float(self.gc_balance_penalty_weight.value()),
                "structure_qc_penalty_weight": float(self.structure_qc_penalty_weight.value()),
                "self_structure_alert_threshold": float(self.structure_alert_threshold.value()),
                "self_structure_reject_threshold": float(self.structure_reject_threshold.value()),
                "self_structure_penalty_weight": float(self.structure_penalty_weight.value()),
            },
        }

    def _apply_sections(self, sections: dict[str, dict[str, object]]) -> None:
        sweep = dict(sections.get("sweep") or {})
        search = dict(sections.get("search") or {})
        primer3 = dict(sections.get("primer3") or {})
        scoring = dict(sections.get("scoring") or {})

        self.half_len_min.setValue(int(sweep.get("half_len_min", 9)))
        self.half_len_pref.setValue(int(sweep.get("half_len_pref", 10)))
        self.half_len_max.setValue(int(sweep.get("half_len_max", 12)))
        self.scan_step.setValue(int(sweep.get("scan_step", 1)))
        self._update_geometry_summary_labels()

        self.percent_identity.setValue(float(search.get("percent_identity", 85.0)))
        self.query_coverage.setValue(float(search.get("query_coverage", 100.0)))
        self.max_hsps.setValue(int(search.get("max_hsps", 1)))

        self.tm_min.setValue(float(primer3.get("tm_min", 58.0)))
        self.tm_pref.setValue(float(primer3.get("tm_pref", 60.0)))
        self.tm_max.setValue(float(primer3.get("tm_max", 64.0)))
        self.gc_min.setValue(float(primer3.get("gc_min", 35.0)))
        self.gc_max.setValue(float(primer3.get("gc_max", 65.0)))

        self.offtarget_penalty.setValue(float(scoring.get("offtarget_penalty", 100.0)))
        self.tm_penalty.setValue(float(scoring.get("tm_penalty", 10.0)))
        self.gc_penalty.setValue(float(scoring.get("gc_penalty", 10.0)))
        self.repeat_penalty.setValue(float(scoring.get("repeat_penalty", 25.0)))

        self.primer3_penalty_weight.setValue(
            float(scoring.get("primer3_penalty_weight", 1.0))
        )
        self.tm_balance_penalty_weight.setValue(
            float(scoring.get("tm_balance_penalty_weight", 0.8))
        )
        self.gc_balance_penalty_weight.setValue(
            float(scoring.get("gc_balance_penalty_weight", 0.4))
        )
        self.structure_qc_penalty_weight.setValue(
            float(scoring.get("structure_qc_penalty_weight", 1.2))
        )

        self.structure_alert_threshold.setValue(float(scoring.get("self_structure_alert_threshold", 5.0)))
        self.structure_reject_threshold.setValue(float(scoring.get("self_structure_reject_threshold", 10.0)))
        self.structure_penalty_weight.setValue(float(scoring.get("self_structure_penalty_weight", 25.0)))
        self._update_structure_qc_visibility()

    def _load_selected_preset_into_editor(self) -> None:
        preset_id = self._current_preset_id()
        if not preset_id:
            return
        payload = get_design_parameter_preset(self._db_path, preset_id)
        sections = {
            "sweep": dict(payload.get("sweep") or {}),
            "search": dict(payload.get("search") or {}),
            "primer3": dict(payload.get("primer3") or {}),
            "scoring": dict(payload.get("scoring") or {}),
        }
        self._loaded_preset_id = preset_id
        self._current_loaded_sections = sections
        self._apply_sections(sections)
        self._update_summary_label()


    def _save_as_new_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Design Parameters", "Preset name:")
        if not ok:
            return
        preset_name = str(name).strip()
        if not preset_name:
            QMessageBox.warning(self, "Design Parameters", "Preset name is required.")
            return
        sections = self._collect_sections()
        preset_id = create_design_parameter_preset(
            self._db_path,
            preset_name=preset_name,
            sweep=sections["sweep"],
            search=sections["search"],
            primer3=sections["primer3"],
            scoring=sections["scoring"],
        )
        self._loaded_preset_id = preset_id
        self._reload_preset_combo(preferred_preset_id=preset_id)
        self._load_selected_preset_into_editor()

    def _update_current_preset(self) -> None:
        preset_id = self._current_preset_id()
        if not preset_id:
            QMessageBox.warning(self, "Design Parameters", "Select a preset first.")
            return
        sections = self._collect_sections()
        update_design_parameter_preset(
            self._db_path,
            preset_id,
            sweep=sections["sweep"],
            search=sections["search"],
            primer3=sections["primer3"],
            scoring=sections["scoring"],
        )
        self._loaded_preset_id = preset_id
        self._reload_preset_combo(preferred_preset_id=preset_id)
        self._load_selected_preset_into_editor()


    def _delete_current_preset(self) -> None:
        preset_id = self._current_preset_id()
        if not preset_id:
            return
        if preset_id == "default":
            QMessageBox.warning(self, "Design Parameters", "The Default preset cannot be deleted.")
            return
        confirm = QMessageBox.question(
            self,
            "Delete Design Parameters Preset",
            f"Delete preset '{self.preset_combo.currentText()}'?",
        )
        if confirm != QMessageBox.Yes:
            return
        delete_design_parameter_preset(self._db_path, preset_id)
        self._loaded_preset_id = "default"
        self._reload_preset_combo(preferred_preset_id="default")
        self._load_selected_preset_into_editor()

    def _persist_selected_preset_to_selector_state(self, preset_id: str) -> None:
        state = get_run_selector_state(self._db_path)
        set_run_selector_state(
            self._db_path,
            selected_genome_id=str(state.get("selected_genome_id", "") or ""),
            selected_adapter_library_id=str(state.get("selected_adapter_library_id", "") or ""),
            selected_score_profile_id=str(state.get("selected_score_profile_id", "") or ""),
            selected_primer3_profile_id=str(state.get("selected_primer3_profile_id", "") or ""),
            selected_annotation_mode=str(state.get("selected_annotation_mode", "none") or "none"),
            selected_sweep_preset=str(preset_id or ""),
            full_probe_qc_engine=self._current_full_probe_qc_engine(),
        )

    def _apply_and_close(self) -> None:
        if not self._validate_before_apply():
            return
        print("[P0060b-r4e] _apply_and_close called")
        preset_id = self._current_preset_id()
        print(f"[P0060b-r4e] preset_id={preset_id!r} engine={self._current_full_probe_qc_engine()!r}")
        print(f"[ENGINE-AUDIT][dialog] db_path={self._db_path}")
        before_state = get_run_selector_state(self._db_path)
        print(f"[ENGINE-AUDIT][dialog] before_save full_probe_qc_engine={before_state.get('full_probe_qc_engine')!r}")
        if not preset_id:
            QMessageBox.warning(self, "Design Parameters", "Select a preset first.")
            return
        save_design_parameters_working_json(self._working_snapshot_payload())
        self._persist_selected_preset_to_selector_state(preset_id)
        after_state = get_run_selector_state(self._db_path)
        print(f"[ENGINE-AUDIT][dialog] after_save full_probe_qc_engine={after_state.get('full_probe_qc_engine')!r}")
        print("[P0060b-r4e] selector state persisted")
        self.accept()

    def _update_summary_label(self) -> None:
        preset_id = self._current_preset_id()
        if not preset_id:
            self.summary_label.setText("No design-parameter preset is available.")
            return
        engine = self._current_full_probe_qc_engine()
        if engine == "none":
            depth = "Primer3 only"
            qc_summary = "Structure QC thresholds are inactive."
        else:
            depth = f"Primer3 + {engine} single-structure QC"
            qc_summary = (
                f"Alert >= {self.structure_alert_threshold.value():.2f}, "
                f"Reject >= {self.structure_reject_threshold.value():.2f}, "
                f"Penalty weight = {self.structure_penalty_weight.value():.2f}."
            )
        self.summary_label.setText(
            f"Preset '{self.preset_combo.currentText()}' is loaded from the asset DB. "
            f"Execution depth='{depth}'. "
            f"Target-complementary arm length (per side): "
            f"{int(self.half_len_min.value())}/{int(self.half_len_pref.value())}/{int(self.half_len_max.value())} nt. "
            f"Gap length is fixed at {self._fixed_gap_length_nt()} nt. "
            f"Derived full-probe length: "
            f"{self._derived_full_probe_length(int(self.half_len_min.value()))}/"
            f"{self._derived_full_probe_length(int(self.half_len_pref.value()))}/"
            f"{self._derived_full_probe_length(int(self.half_len_max.value()))} nt. "
            f"{qc_summary} "
            "Apply saves the current Design Parameters as the working run snapshot. Run Design uses the applied working snapshot."
        )


__all__ = ["DesignParametersDialog"]
# [P0059b-r2b] end
