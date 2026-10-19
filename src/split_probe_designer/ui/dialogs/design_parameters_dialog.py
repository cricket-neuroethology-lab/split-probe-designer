from __future__ import annotations

from pathlib import Path
from copy import deepcopy
import math

from PyQt5.QtCore import Qt, pyqtSignal

from split_probe_designer.scientific_contracts import (
    SCORING_WEIGHTS, SCORING_WEIGHT_MIN, SCORING_WEIGHT_MAX,
    validate_scoring_weight, validate_scoring_weights, PRIMER3_CHEMISTRY,
)

from PyQt5.QtWidgets import (
    QAbstractSpinBox,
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
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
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

from split_probe_designer.application.chemistry_control import (
    CHEMISTRY_FIELDS, ORIGIN_KEY, normalize_gui_chemistry, chemistry_errors, chemistry_summary,
)

PRIMER3_MAX_ARM_LENGTH_NT = 36
_LEGACY_PRESET_SWEEP_KEYS = {"probe_len_min", "probe_len_pref", "probe_len_max", "half_len_pref"}


def _has_preserved_legacy_preset_semantics(payload: dict[str, object]) -> bool:
    sweep = payload.get("sweep") if isinstance(payload.get("sweep"), dict) else {}
    search = payload.get("search") if isinstance(payload.get("search"), dict) else {}
    primer3 = payload.get("primer3") if isinstance(payload.get("primer3"), dict) else {}
    return bool(
        _LEGACY_PRESET_SWEEP_KEYS.intersection(sweep)
        or "max_hsps" in search
        or "adaptor_aware_quality" in primer3
    )


class ScoringWeightSpinBox(QAbstractSpinBox):
    """Round-trip Python floats without QDoubleSpinBox decimal quantization."""

    valueChanged = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._special_text = ''
        # Keep the lossless repr/float editor readable on native macOS.  This
        # is intentionally only a geometry/accessibility change: validation,
        # stepping and serialization remain the existing binary64 contract.
        sample = '100.00000000000000'
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(sample) + 42)
        self.setAccessibleName('Scoring weight')
        self.lineEdit().setAccessibleName('Scoring weight value')
        self.lineEdit().setText('1.0')
        self.lineEdit().textChanged.connect(self._text_changed)

    def _text_changed(self, _text):
        self.valueChanged.emit(self.value())

    def value(self):
        try:
            return float(self.lineEdit().text())
        except ValueError:
            # Preserve unfinished/invalid input; Apply/save reject it explicitly.
            return math.nan

    def setValue(self, value):
        validate_scoring_weight('scoring weight', value)
        text = self._special_text if value == self.minimum() and self._special_text else repr(float(value))
        self.lineEdit().setText(text)

    def minimum(self):
        return SCORING_WEIGHT_MIN

    def maximum(self):
        return SCORING_WEIGHT_MAX

    def setSpecialValueText(self, text):
        self._special_text = text

    def stepEnabled(self):
        value = self.value()
        if not math.isfinite(value) or not self.minimum() <= value <= self.maximum():
            return QAbstractSpinBox.StepNone
        flags = QAbstractSpinBox.StepNone
        if value < self.maximum():
            flags |= QAbstractSpinBox.StepUpEnabled
        if value > self.minimum():
            flags |= QAbstractSpinBox.StepDownEnabled
        return flags

    def stepBy(self, steps):
        if self.stepEnabled() != QAbstractSpinBox.StepNone:
            self.setValue(max(self.minimum(), min(self.maximum(), self.value() + steps)))


class TmValueSpinBox(QAbstractSpinBox):
    """Lossless binary64 Tm editing within the existing scientific 0..120 C range.

    repr/float round-trip unchanged saved values without decimal quantization.
    Invalid/incomplete text remains visible and is rejected on Apply/Update.
    """

    valueChanged = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance('120.12345678912345') + 36)
        self.lineEdit().setText('0.0')
        self.lineEdit().textChanged.connect(self._text_changed)

    def _text_changed(self, _text):
        self.valueChanged.emit(self.value())

    def value(self):
        try:
            return float(self.lineEdit().text())
        except ValueError:
            return math.nan

    def setValue(self, value):
        self.lineEdit().setText(repr(float(value)))

    def minimum(self):
        return 0.0

    def maximum(self):
        return 120.0

    def stepEnabled(self):
        value = self.value()
        if not math.isfinite(value) or not self.minimum() <= value <= self.maximum():
            return QAbstractSpinBox.StepNone
        flags = QAbstractSpinBox.StepNone
        if value < self.maximum():
            flags |= QAbstractSpinBox.StepUpEnabled
        if value > self.minimum():
            flags |= QAbstractSpinBox.StepDownEnabled
        return flags

    def stepBy(self, steps):
        if self.stepEnabled() != QAbstractSpinBox.StepNone:
            self.setValue(max(self.minimum(), min(self.maximum(), self.value() + steps)))


# [P0059b-r2b] begin
class DesignParametersDialog(QDialog):
    """Unified design-parameter dialog backed by SQL presets."""

    def __init__(self, parent=None, *, db_path: str | Path, preset_id: str = "") -> None:
        super().__init__(parent)
        self._db_path = str(Path(db_path).expanduser().resolve())
        self._loaded_preset_id = str(preset_id or "").strip()
        self._current_loaded_sections: dict[str, dict[str, object]] = {}
        self._chemistry_primer = normalize_gui_chemistry(dict(PRIMER3_CHEMISTRY))
        self.setWindowTitle("Design Parameters")
        self.resize(980, 760)

        ensure_design_parameter_preset_schema(self._db_path)
        self._ensure_builtin_presets()
        state = get_run_selector_state(self._db_path)
        self._loaded_full_probe_qc_engine = str(
            state.get("full_probe_qc_engine", "viennarna") or "viennarna"
        ).strip() or "viennarna"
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
        body_layout.addWidget(self._build_chemistry_group(), 0)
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

    def _build_chemistry_group(self) -> QGroupBox:
        self.chemistry_fields = {}
        rows = []
        for key, label, unit in CHEMISTRY_FIELDS:
            field = QLineEdit(self)
            field.setReadOnly(True)
            field.setObjectName("chemistry_" + key)
            field.setAccessibleName(label + " (" + unit + ") — read only")
            field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.chemistry_fields[key] = field
            display_label = {
                "dna_concentration_nM": "DNA concentration (nM)",
                "tm_formula": "Tm formula",
                "salt_corrections": "Salt correction",
            }.get(key, label + " (" + unit + ")")
            rows.append((display_label, field))
        self.chemistry_status_label = QLabel(self)
        self.chemistry_status_label.setWordWrap(True)
        group = self._build_two_column_group(
            "Primer3 chemistry — fixed standard contract",
            rows,
            footer_widget=self.chemistry_status_label,
        )
        self._refresh_chemistry_display()
        return group

    def _refresh_chemistry_display(self) -> None:
        for key, field in self.chemistry_fields.items():
            if key not in self._chemistry_primer:
                display = "<missing>"
            elif key in {"tm_formula", "salt_corrections"} and self._chemistry_primer[key] == 1:
                display = "SantaLucia (1)"
            else:
                display = str(self._chemistry_primer[key])
            field.setText(display)
        self.chemistry_status_label.setText(chemistry_summary(self._chemistry_primer))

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
        *,
        footer_widget: QWidget | None = None,
    ) -> QGroupBox:
        group = QGroupBox(title)
        # [P318] The two-column parameter rows live in their own horizontal
        # sub-layout so an optional full-width footer_widget (explanatory
        # text) can be added below them, spanning the whole group instead of
        # being squeezed into one narrow column. Callers that don't pass
        # footer_widget (sweep/search/primer3 groups) are laid out exactly
        # as before -- this only adds an extra (invisible) layout level.
        outer = QVBoxLayout(group)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        columns_row = QHBoxLayout()
        columns_row.setSpacing(20)

        left_form = QFormLayout()
        left_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        left_form.setRowWrapPolicy(QFormLayout.DontWrapRows)
        left_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        left_form.setContentsMargins(0, 0, 0, 0)
        left_form.setHorizontalSpacing(12)
        left_form.setVerticalSpacing(8)

        right_form = QFormLayout()
        right_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        right_form.setRowWrapPolicy(QFormLayout.DontWrapRows)
        right_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        right_form.setContentsMargins(0, 0, 0, 0)
        right_form.setHorizontalSpacing(12)
        right_form.setVerticalSpacing(8)

        split_index = (len(rows) + 1) // 2
        left_rows = rows[:split_index]
        right_rows = rows[split_index:]

        label_widgets: list[QLabel] = []

        def add_row(form: QFormLayout, label_text: str, widget: QWidget) -> None:
            label_widget = QLabel(label_text, group)
            label_widget.setWordWrap(True)
            label_widget.setMinimumWidth(210)
            label_widget.setMaximumWidth(250)
            label_widget.setToolTip(label_text)
            widget.setSizePolicy(QSizePolicy.Expanding, widget.sizePolicy().verticalPolicy())
            form.addRow(label_widget, widget)
            label_widgets.append(label_widget)

        for label, widget in left_rows:
            add_row(left_form, label, widget)
        for label, widget in right_rows:
            add_row(right_form, label, widget)

        columns_row.addLayout(left_form, 1)
        columns_row.addLayout(right_form, 1)
        columns_row.setStretch(0, 1)
        columns_row.setStretch(1, 1)
        outer.addLayout(columns_row)

        if footer_widget is not None:
            outer.addWidget(footer_widget)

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

            # Do not propagate invalid/incomplete Tm edits into other fields.
            if any(not math.isfinite(value) or not 0.0 <= value <= 120.0
                   for value in (lower_value, middle_value, upper_value)):
                return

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
        self.half_len_min.setRange(1, PRIMER3_MAX_ARM_LENGTH_NT)

        self.half_len_max = QSpinBox(self)
        self.half_len_max.setRange(1, PRIMER3_MAX_ARM_LENGTH_NT)

        self.scan_step = QSpinBox(self)
        self.scan_step.setRange(1, 50)

        # [P310] begin: gap length was a read-only "2 nt" label here while the
        # algorithm's gap_nt was only ever editable via the unreachable
        # DesignSearchSettingsDialog. Now editable directly.
        self.gap_nt = QSpinBox(self)
        self.gap_nt.setRange(1, 8)
        self.gap_nt.setKeyboardTracking(False)

        self.max_homopolymer_nt = QSpinBox(self)
        self.max_homopolymer_nt.setRange(2, 20)

        self.low_complexity_entropy_min = QDoubleSpinBox(self)
        self.low_complexity_entropy_min.setDecimals(2)
        self.low_complexity_entropy_min.setSingleStep(0.05)
        self.low_complexity_entropy_min.setRange(0.00, 4.00)

        self.repeat_motif_2mer = QSpinBox(self)
        self.repeat_motif_2mer.setRange(2, 20)

        self.repeat_motif_3mer = QSpinBox(self)
        self.repeat_motif_3mer.setRange(2, 20)

        self.repeat_motif_4mer = QSpinBox(self)
        self.repeat_motif_4mer.setRange(2, 20)
        # [P310] end

        self.derived_full_len_min_label = QLabel("N/A", self)
        self.derived_full_len_max_label = QLabel("N/A", self)

        self.half_len_min.setKeyboardTracking(False)
        self.half_len_max.setKeyboardTracking(False)

        # [P0060b-r4g] begin
        # [P315-1] half_len_pref_nt was removed from the public UI (it never
        # reached the candidate-generation engine, which sweeps the full
        # min..max range with no preference bias -- see
        # docs/algorithm_audit_v2.md). Only a plain min<=max ordering guard
        # remains.
        self.half_len_min.editingFinished.connect(
            lambda: self._enforce_int_pair(
                self.half_len_min,
                self.half_len_max,
                changed="min",
            )
        )
        self.half_len_max.editingFinished.connect(
            lambda: self._enforce_int_pair(
                self.half_len_min,
                self.half_len_max,
                changed="max",
            )
        )
        # [P0060b-r4g] end

        for widget in (self.half_len_min, self.half_len_max, self.gap_nt):
            widget.valueChanged.connect(self._update_geometry_summary_labels)
            widget.valueChanged.connect(self._update_summary_label)

        group = self._build_two_column_group(
            "Split-probe Geometry / Sweep",
            [
                ("Target-complementary arm length min (nt per side)", self.half_len_min),
                ("Target-complementary arm length max (nt per side)", self.half_len_max),
                ("Gap length (nt)", self.gap_nt),
                ("Full-probe length min (derived)", self.derived_full_len_min_label),
                ("Full-probe length max (derived)", self.derived_full_len_max_label),
                ("Sweep step (nt)", self.scan_step),
                ("Max homopolymer nt", self.max_homopolymer_nt),
                ("Low-complexity entropy min", self.low_complexity_entropy_min),
                ("Repeat motif min repeats (2-mer)", self.repeat_motif_2mer),
                ("Repeat motif min repeats (3-mer)", self.repeat_motif_3mer),
                ("Repeat motif min repeats (4-mer)", self.repeat_motif_4mer),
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

        self.max_qualifying_loci = QSpinBox(self)
        self.max_qualifying_loci.setRange(1, 2147483647)
        self.max_qualifying_loci.setValue(1)
        self.loci_validation_label = QLabel(self)
        self.loci_validation_label.setWordWrap(True)

        # [P310] begin: previously only editable via the unreachable
        # DesignSearchSettingsDialog.
        # [P315-2] "Report all alignments (-a)" was removed from this group:
        # _run_bowtie2() never read it and always used a fixed -k contract
        # (see docs/algorithm_audit_v2.md). Tile screening only needs to
        # distinguish <=1 hit from >=2 hits, which -k already provides; -a
        # would not change screening results and can blow up runtime/output
        # for multi-copy queries.
        self.bowtie2_no_unaligned = QCheckBox("Suppress unaligned records (--no-unal)", self)

        self.bowtie2_alignment_mode = QComboBox(self)
        self.bowtie2_alignment_mode.addItems(["end-to-end", "local"])

        self.bowtie2_sensitivity_preset = QComboBox(self)
        self.bowtie2_sensitivity_preset.addItems(
            ["very-sensitive", "sensitive", "fast", "very-fast"]
        )

        self.blast_dust = QComboBox(self)
        self.blast_dust.addItems(["no", "yes"])

        self.blast_soft_masking = QComboBox(self)
        self.blast_soft_masking.addItems(["false", "true"])
        # [P310] end

        return self._build_two_column_group(
            "Genomic Reference Screening",
            [
                ("BLAST minimum identity (%)", self.percent_identity),
                ("BLAST minimum query coverage (%)", self.query_coverage),
                ("Maximum qualifying genomic loci", self.max_qualifying_loci),
                ("", self.loci_validation_label),
                ("Bowtie2 alignment mode", self.bowtie2_alignment_mode),
                ("Bowtie2 sensitivity preset", self.bowtie2_sensitivity_preset),
                ("", self.bowtie2_no_unaligned),
                ("BLAST dust", self.blast_dust),
                ("BLAST soft masking", self.blast_soft_masking),
            ],
        )

    def _build_primer3_group(self) -> QGroupBox:
        self.tm_min = TmValueSpinBox(self)
        self.tm_pref = TmValueSpinBox(self)
        self.tm_max = TmValueSpinBox(self)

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

        # [P313] alert/reference thresholds are now actually passed through
        # to the RNAstructure/ViennaRNA adapters (single_warn_threshold /
        # single_reject_threshold in design_run_stub.py's full-probe QC call)
        # -- previously these fields existed but the adapters always used
        # their own hardcoded 3.0/8.0 kcal/mol-magnitude defaults regardless
        # of what was entered here. Those hardcoded values are now this
        # field's defaults, so existing behavior is unchanged until adjusted.
        self.structure_alert_threshold = QDoubleSpinBox(self)
        self.structure_alert_threshold.setRange(0.0, 100000.0)
        self.structure_alert_threshold.setDecimals(2)

        # The reference remains the quality-normalization ceiling and is
        # also the R5 structure-aware selection reject boundary.
        self.structure_score_reference = QDoubleSpinBox(self)
        self.structure_score_reference.setRange(0.0, 100000.0)
        self.structure_score_reference.setDecimals(2)

        self.structure_engine_note = QLabel(self)
        self.structure_engine_note.setWordWrap(True)

        for widget in (
            self.structure_alert_threshold,
            self.structure_score_reference,
        ):
            widget.valueChanged.connect(self._update_summary_label)

        # [P318] The explanation label is placed as a full-width footer
        # below the parameter rows (via footer_widget) rather than as a
        # narrow-column form row -- see _build_two_column_group.
        group = self._build_two_column_group(
            "Full-probe Structure QC",
            [
                ("Engine", self.full_probe_qc_engine_combo),
                ("Alert threshold (self-structure |MFE|, kcal/mol)", self.structure_alert_threshold),
                ("Structure score reference (R5 reject/quality, |MFE| kcal/mol)", self.structure_score_reference),
            ],
            footer_widget=self.structure_engine_note,
        )
        self._structure_qc_group = group
        self._update_structure_qc_visibility()
        return group

    def _build_scoring_group(self) -> QGroupBox:
        # [P313] begin -- weighted_score_v1 contract.
        # Replaces the old tm_penalty/gc_penalty/primer3_penalty_weight/
        # tm_balance_penalty_weight/gc_balance_penalty_weight/
        # structure_qc_penalty_weight scheme, which (per
        # docs/phase1_audit_P313A_P313B.md) added raw values of mismatched
        # units together, assumed an undocumented "GC 50% is ideal" target
        # with no basis in any parameter, and had a structure-quality term
        # that was silently always 0 (it read detail_json keys the adapters
        # never actually wrote). Off-target and GC are hard filters only
        # (confirmed: post-filter off-target hits are 0/1-valued only and
        # repeat-motif count is always 0 among survivors -- neither carries
        # continuous information worth scoring; GC has no preferred-value
        # parameter anywhere in this codebase) and are intentionally not
        # weighted-scoring components here.
        #
        # Each quality weight applies to a component already normalized to
        # [0, 1] by design_run_stub.py (see _tm_component_quality /
        # _primer3_component_quality / _repeat_component_quality /
        # _structure_component_quality) -- the weights only control relative
        # importance in the weighted average, not units. Defaults are equal
        # (1.0 each): no component's existing default weight had a
        # documented rationale, so this starts from a neutral baseline the
        # user is expected to tune rather than inheriting arbitrary values.
        self.tm_quality_weight = ScoringWeightSpinBox(self)
        self.primer3_quality_weight = ScoringWeightSpinBox(self)
        self.repeat_quality_weight = ScoringWeightSpinBox(self)
        self.structure_quality_weight = ScoringWeightSpinBox(self)

        # [P318] Static explanation, full width (see footer_widget below) --
        # separate from scoring_weight_total_label, which stays a short,
        # dynamically-updated status line.
        self.scoring_explanation_label = QLabel(
            "Selection score is calculated from Tm, Primer3 structure, and "
            "repeat/complexity quality. Weights do not need to sum to 1 or 100; "
            "the weighted sum is normalized by the sum of active weights. "
            "Structure QC does not modify this base selection score. Structure-based "
            "rejection and R5 reselection may change which probe pairs are ultimately "
            "selected. The structure weight affects only the supplementary "
            "structure_adjusted_score; Engine = None skips Structure QC.",
            self,
        )
        self.scoring_explanation_label.setWordWrap(True)

        self.scoring_weight_total_label = QLabel(self)
        self.scoring_weight_total_label.setWordWrap(True)
        self._invalid_scoring_values: dict[str, object] = {}
        self.scoring_validation_label = QLabel(self)
        self.scoring_validation_label.setWordWrap(True)
        for key in SCORING_WEIGHTS:
            getattr(self, key).valueChanged.connect(
                lambda _value, name=key: self._scoring_weight_edited(name))

        for widget in (
            self.tm_quality_weight,
            self.primer3_quality_weight,
            self.repeat_quality_weight,
            self.structure_quality_weight,
        ):
            widget.valueChanged.connect(self._update_scoring_weight_total_label)
            widget.valueChanged.connect(self._update_summary_label)

        # [P314A] Fixed-reference normalization: primer3_quality =
        # clamp(1 - primer3_penalty / 150.0, 0, 1). 150.0 is not an
        # arbitrary/provisional placeholder -- it is the empirical average
        # per-run p95 of primer3_penalty (excluding the sentinel-value
        # candidates rejected by primer3_metrics_valid) measured across a
        # read-only audit of 132 real run_db.sqlite3 files (clean per-run
        # p95 ranged 127.32-157.31; see docs/phase1_audit_P314A_P314D.md).
        # Run-relative min-max normalization was evaluated and rejected: a
        # single sentinel-valued candidate (observed in 13% of audited
        # runs before the P314A0 fix) would compress an entire run's
        # population to ~1.0 under min-max scaling.
        self.primer3_penalty_reference_max = QDoubleSpinBox(self)
        self.primer3_penalty_reference_max.setRange(1.0, 100000.0)
        self.primer3_penalty_reference_max.setDecimals(1)
        self.primer3_penalty_reference_max.setValue(150.0)

        self._update_scoring_weight_total_label()

        # [P318] Explanation + weight-total status stack full-width below
        # the parameter rows, instead of being squeezed into the narrow
        # right-hand form column -- see _build_two_column_group.
        footer = QWidget(self)
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(4)
        footer_layout.addWidget(self.scoring_explanation_label)
        footer_layout.addWidget(self.scoring_weight_total_label)
        footer_layout.addWidget(self.scoring_validation_label)

        return self._build_two_column_group(
            "Scoring Weights (weighted_score_v1)",
            [
                ("Tm quality weight", self.tm_quality_weight),
                ("Primer3 structure quality weight", self.primer3_quality_weight),
                ("Repeat/complexity quality weight", self.repeat_quality_weight),
                ("Full-probe structure quality weight", self.structure_quality_weight),
                ("Primer3 penalty reference (empirical multi-run p95)", self.primer3_penalty_reference_max),
            ],
            footer_widget=footer,
        )

    def _scoring_weight_edited(self, key: str) -> None:
        self._invalid_scoring_values.pop(key, None)
        getattr(self, key).setSpecialValueText('')
        self._refresh_scoring_validation_label()

    def _refresh_scoring_validation_label(self) -> None:
        self.scoring_validation_label.setText(
            'Invalid stored scoring weights: ' + ', '.join(
                f'{key}={value!r}' for key, value in self._invalid_scoring_values.items())
            + '. Enter values from 0 to 100 before Apply/save. The stored preset is unchanged.'
            if self._invalid_scoring_values else '')

    def _update_scoring_weight_total_label(self) -> None:
        # [P318] Short dynamic status line only -- the "weights need not sum
        # to 100" explanation now lives once, statically, in
        # scoring_explanation_label above it.
        selection_total = (
            float(self.tm_quality_weight.value())
            + float(self.primer3_quality_weight.value())
            + float(self.repeat_quality_weight.value())
        )
        total = selection_total + float(self.structure_quality_weight.value())
        if not math.isfinite(total):
            self.scoring_weight_total_label.setText("Invalid scoring weight. Enter a finite value from 0 to 100.")
        elif selection_total <= 0.0:
            self.scoring_weight_total_label.setText(
                "Warning: at least one Tm, Primer3, or Repeat weight must be > 0."
            )
        else:
            self.scoring_weight_total_label.setText(f"Weight total: {total!r}.")
        # [P313] end

    def _on_engine_changed(self) -> None:
        self._update_structure_qc_visibility()
        self._update_summary_label()

    def _update_structure_qc_visibility(self) -> None:
        # R5 preserves the non-structure score but rejects candidates at the
        # structure reference boundary and reruns the interval scheduler.
        engine = self._current_full_probe_qc_engine()
        enabled = engine in {"viennarna", "rnastructure"}
        note = (
            "Full-probe Structure QC is disabled (Engine = None). Candidate selection, "
            "selection_score, and Rank are based on Tm, Primer3, and repeat/complexity "
            "quality only."
            if not enabled
            else (
                f"Full-probe Structure QC uses {engine} on the currently scheduled candidates. "
                "The alert threshold marks inclusive warnings. A candidate at or above the "
                "structure score reference is rejected, and R5 reruns non-overlapping selection "
                "until every final candidate passes. The original non-structure selection_score "
                "is unchanged. ViennaRNA and RNAstructure use different thermodynamic models; "
                "Engine = None skips structure measurement and structure-aware reselection."
            )
        )
        # Keep Engine operable in none mode; preserve inactive threshold values.
        self.structure_alert_threshold.setEnabled(enabled)
        self.structure_score_reference.setEnabled(enabled)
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
                    "full_length_mode": True,
                },
            )
        if "relaxed_sweep" not in existing:
            create_design_parameter_preset(
                self._db_path,
                preset_id="relaxed_sweep",
                preset_name="Relaxed Sweep",
                sweep={
                    "half_len_min": 8,
                    "half_len_max": 14,
                    "scan_step": 1,
                    "gap_nt": 2,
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
            if preset_id in {"default", "stringent_offtarget", "relaxed_sweep"}:
                try:
                    payload = get_design_parameter_preset(self._db_path, preset_id)
                except (KeyError, OSError, ValueError):
                    payload = {}
                if _has_preserved_legacy_preset_semantics(payload):
                    preset_name += " (Legacy settings preserved)"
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

    def _enforce_int_pair(
        self,
        min_widget: QSpinBox,
        max_widget: QSpinBox,
        *,
        changed: str,
    ) -> None:
        min_value = int(min_widget.value())
        max_value = int(max_widget.value())

        if changed == "min":
            max_value = max(max_value, min_value)
        elif changed == "max":
            min_value = min(min_value, max_value)

        self._set_widget_value_safely(min_widget, min_value)
        self._set_widget_value_safely(max_widget, max_value)
    # [P0060b-r4g] end

    def _fixed_gap_length_nt(self) -> int:
        # [P310] No longer actually fixed -- see the "Gap length (nt)" field
        # in the Sweep group. Name kept for minimal-diff compatibility with
        # existing call sites; it now reflects the live gap_nt widget.
        return int(self.gap_nt.value())

    def _derived_full_probe_length(self, arm_length_per_side: int) -> int:
        return int(2 * int(arm_length_per_side) + self._fixed_gap_length_nt())

    def _update_geometry_summary_labels(self) -> None:
        self.derived_full_len_min_label.setText(
            f"{self._derived_full_probe_length(int(self.half_len_min.value()))} nt"
        )
        self.derived_full_len_max_label.setText(
            f"{self._derived_full_probe_length(int(self.half_len_max.value()))} nt"
        )

    def _working_snapshot_payload(self) -> dict[str, object]:
        sections = self._collect_sections()
        return {
            "preset_id": self._current_preset_id(),
            "full_probe_qc_engine": self._current_full_probe_qc_engine(),
            "scientific_selection_mode": "structure_aware_uncapped_v1",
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
        errors = chemistry_errors(self._chemistry_primer)
        if errors:
            QMessageBox.warning(self, "Unsupported saved chemistry", "\n".join(errors))
            return False
        if self._invalid_scoring_values:
            QMessageBox.warning(self, 'Invalid design parameters', self.scoring_validation_label.text())
            return False
        try:
            validate_scoring_weights({key: getattr(self, key).value() for key in SCORING_WEIGHTS})
        except ValueError as exc:
            QMessageBox.warning(self, 'Invalid design parameters', str(exc))
            return False
        half_len_min = int(self.half_len_min.value())
        half_len_max = int(self.half_len_max.value())

        if half_len_min > half_len_max:
            QMessageBox.warning(
                self,
                "Invalid design parameters",
                "Target-complementary arm lengths must satisfy min <= max.",
            )
            return False

        tm_min = float(self.tm_min.value())
        tm_pref = float(self.tm_pref.value())
        tm_max = float(self.tm_max.value())

        if any(not math.isfinite(value) or not 0.0 <= value <= 120.0
               for value in (tm_min, tm_pref, tm_max)):
            QMessageBox.warning(
                self,
                "Invalid design parameters",
                "Tm values must be finite numbers from 0 to 120 degrees Celsius.",
            )
            return False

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

        if self._current_full_probe_qc_engine() != "none":
            alert = float(self.structure_alert_threshold.value())
            reference = float(self.structure_score_reference.value())
            if reference <= 0 or alert > reference:
                QMessageBox.warning(
                    self,
                    "Invalid design parameters",
                    "Structure QC requires 0 <= alert threshold <= score reference and a positive score reference.",
                )
                return False

        return True

    def _collect_sections(self) -> dict[str, dict[str, object]]:
        return {
            "sweep": {
                "half_len_min": int(self.half_len_min.value()),
                "half_len_max": int(self.half_len_max.value()),
                "scan_step": int(self.scan_step.value()),
                "gap_nt": int(self.gap_nt.value()),
                "max_homopolymer_nt": int(self.max_homopolymer_nt.value()),
                "low_complexity_entropy_min": float(self.low_complexity_entropy_min.value()),
                "repeat_motif_min_repeats_2mer": int(self.repeat_motif_2mer.value()),
                "repeat_motif_min_repeats_3mer": int(self.repeat_motif_3mer.value()),
                "repeat_motif_min_repeats_4mer": int(self.repeat_motif_4mer.value()),
            },
            "search": {
                "bt2_enabled": True,
                "blast_enabled": True,
                "percent_identity": float(self.percent_identity.value()),
                "query_coverage": float(self.query_coverage.value()),
                "max_qualifying_loci": int(self.max_qualifying_loci.value()),
                "full_length_mode": True,
                "bowtie2_alignment_mode": self.bowtie2_alignment_mode.currentText().strip(),
                "bowtie2_sensitivity_preset": self.bowtie2_sensitivity_preset.currentText().strip(),
                "bowtie2_no_unaligned": bool(self.bowtie2_no_unaligned.isChecked()),
                "blast_dust": self.blast_dust.currentText().strip(),
                "blast_soft_masking": self.blast_soft_masking.currentText().strip(),
            },
            "primer3": {
                "tm_min": float(self.tm_min.value()),
                "tm_pref": float(self.tm_pref.value()),
                "tm_max": float(self.tm_max.value()),
                "gc_min": float(self.gc_min.value()),
                "gc_max": float(self.gc_max.value()),
                **deepcopy({key: self._chemistry_primer[key]
                            for key in (*PRIMER3_CHEMISTRY, ORIGIN_KEY)
                            if key in self._chemistry_primer}),
            },
            "scoring": {
                # [P313/P314] weighted_score_v1 contract -- see _build_scoring_group.
                "score_contract_version": "weighted_score_v1",
                "tm_quality_weight": float(self.tm_quality_weight.value()),
                "primer3_quality_weight": float(self.primer3_quality_weight.value()),
                "repeat_quality_weight": float(self.repeat_quality_weight.value()),
                "structure_quality_weight": float(self.structure_quality_weight.value()),
                "primer3_penalty_reference_max": float(self.primer3_penalty_reference_max.value()),
                # [P314A] fixed-reference normalization provenance -- see
                # _score_contract_config in design_run_stub.py.
                "primer3_normalization_method": "fixed_reference",
                "primer3_reference_basis": "empirical_multi_run_p95_v1",
                "structure_alert_threshold": float(self.structure_alert_threshold.value()),
                # R5 uses this as both the rejection boundary and the
                # structure-quality normalization reference.
                "structure_score_reference": float(self.structure_score_reference.value()),
            },
        }

    def _apply_sections(self, sections: dict[str, dict[str, object]]) -> None:
        sweep = dict(sections.get("sweep") or {})
        search = dict(sections.get("search") or {})
        primer3 = dict(sections.get("primer3") or {})
        self._chemistry_primer = normalize_gui_chemistry(primer3)
        self._refresh_chemistry_display()
        scoring = dict(sections.get("scoring") or {})

        self.half_len_min.setValue(int(sweep.get("half_len_min", 23)))
        # [P315-1] half_len_pref (a.k.a. half_len_pref_nt) is intentionally not
        # read here anymore -- it never reached the candidate-generation
        # engine. A legacy working JSON/preset containing the key loads fine;
        # the key is simply ignored.
        self.half_len_max.setValue(int(sweep.get("half_len_max", 27)))
        self.scan_step.setValue(int(sweep.get("scan_step", 1)))
        self.gap_nt.setValue(int(sweep.get("gap_nt", 2)))
        self.max_homopolymer_nt.setValue(int(sweep.get("max_homopolymer_nt", 4)))
        self.low_complexity_entropy_min.setValue(
            float(sweep.get("low_complexity_entropy_min", 1.50))
        )
        self.repeat_motif_2mer.setValue(int(sweep.get("repeat_motif_min_repeats_2mer", 4)))
        self.repeat_motif_3mer.setValue(int(sweep.get("repeat_motif_min_repeats_3mer", 3)))
        self.repeat_motif_4mer.setValue(int(sweep.get("repeat_motif_min_repeats_4mer", 3)))
        self._update_geometry_summary_labels()

        self.percent_identity.setValue(float(search.get("percent_identity", 85.0)))
        self.query_coverage.setValue(float(search.get("query_coverage", 100.0)))
        stored_loci = search.get('max_qualifying_loci', 1)
        valid_loci = isinstance(stored_loci, int) and not isinstance(stored_loci, bool) and 1 <= stored_loci <= 2147483647
        self.loci_validation_label.setText('' if valid_loci else
            f'Stored maximum qualifying genomic loci ({stored_loci!r}) is invalid for a new run. '
            'Select a value >= 1 and Apply to use it. The stored preset has not been changed.')
        self.max_qualifying_loci.setValue(stored_loci if valid_loci else 1)

        # [P315-2] bowtie2_report_all_alignments is intentionally not read
        # here anymore -- _run_bowtie2() never acted on it. A legacy working
        # JSON/preset containing the key loads fine; the key is simply
        # ignored.
        self.bowtie2_no_unaligned.setChecked(bool(search.get("bowtie2_no_unaligned", True)))
        bowtie2_alignment_mode = str(search.get("bowtie2_alignment_mode", "end-to-end"))
        idx = self.bowtie2_alignment_mode.findText(bowtie2_alignment_mode)
        self.bowtie2_alignment_mode.setCurrentIndex(idx if idx >= 0 else 0)
        bowtie2_sensitivity_preset = str(search.get("bowtie2_sensitivity_preset", "very-sensitive"))
        idx = self.bowtie2_sensitivity_preset.findText(bowtie2_sensitivity_preset)
        self.bowtie2_sensitivity_preset.setCurrentIndex(idx if idx >= 0 else 0)
        blast_dust = str(search.get("blast_dust", "no"))
        idx = self.blast_dust.findText(blast_dust)
        self.blast_dust.setCurrentIndex(idx if idx >= 0 else 0)
        blast_soft_masking = str(search.get("blast_soft_masking", "false"))
        idx = self.blast_soft_masking.findText(blast_soft_masking)
        self.blast_soft_masking.setCurrentIndex(idx if idx >= 0 else 0)

        # Loading is not a user edit: never enforce/clamp an incoming triplet.
        # Preserve its exact floats (and show invalid stored values for rejection).
        for name, default in (("tm_min", 61.5), ("tm_pref", 64.0), ("tm_max", 66.5)):
            self._set_widget_value_safely(getattr(self, name), float(primer3.get(name, default)))
        self.gc_min.setValue(float(primer3.get("gc_min", 40.0)))
        self.gc_max.setValue(float(primer3.get("gc_max", 65.0)))

        # [P313] weighted_score_v1 -- old keys (tm_penalty, gc_penalty,
        # primer3_penalty_weight, tm_balance_penalty_weight,
        # gc_balance_penalty_weight, structure_qc_penalty_weight,
        # self_structure_*) are intentionally no longer read here. Presets
        # saved before this change still load without error; those keys are
        # simply ignored now.
        self._invalid_scoring_values.clear()
        for key in SCORING_WEIGHTS:
            value = scoring.get(key, 1.0)
            widget = getattr(self, key)
            blocked = widget.blockSignals(True)
            try:
                validate_scoring_weight(key, value)
            except ValueError:
                self._invalid_scoring_values[key] = value
                widget.setSpecialValueText('Invalid stored value')
                widget.setValue(SCORING_WEIGHT_MIN)
            else:
                widget.setSpecialValueText('')
                widget.setValue(value)
            finally:
                widget.blockSignals(blocked)
        self._refresh_scoring_validation_label()
        self.primer3_penalty_reference_max.setValue(
            float(scoring.get("primer3_penalty_reference_max", 150.0))
        )
        # Defaults match what viennarna_adapter.py / rnastructure_adapter.py
        # hardcoded before these became reachable (see _build_structure_qc_group).
        self.structure_alert_threshold.setValue(float(scoring.get("structure_alert_threshold", 3.0)))
        # [P314-5] Prefer the new key; fall back to the legacy
        # "structure_reject_threshold" key so presets/working JSON saved
        # before this rename keep loading with the same effective value.
        legacy_structure_reference = scoring.get(
            "structure_score_reference", scoring.get("structure_reject_threshold", 8.0)
        )
        self.structure_score_reference.setValue(float(legacy_structure_reference))
        self._update_scoring_weight_total_label()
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
        if not self._validate_before_apply():
            return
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
        if not self._validate_before_apply():
            return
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
        preset_id = self._current_preset_id()
        if not preset_id:
            QMessageBox.warning(self, "Design Parameters", "Select a preset first.")
            return
        save_design_parameters_working_json(self._working_snapshot_payload())
        self._persist_selected_preset_to_selector_state(preset_id)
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
                f"score reference = {self.structure_score_reference.value():.2f} "
                f"(|MFE|, kcal/mol; R5 rejection and quality reference); "
                f"structure quality weight = "
                f"{self.structure_quality_weight.value()!r}."
            )
        self.summary_label.setText(
            f"Preset '{self.preset_combo.currentText()}' is loaded from the asset DB. "
            f"Execution depth='{depth}'. "
            f"Target-complementary arm length (per side, exhaustively swept min..max): "
            f"{int(self.half_len_min.value())}..{int(self.half_len_max.value())} nt. "
            f"Gap length: {self._fixed_gap_length_nt()} nt. "
            f"Derived full-probe length: "
            f"{self._derived_full_probe_length(int(self.half_len_min.value()))}.."
            f"{self._derived_full_probe_length(int(self.half_len_max.value()))} nt. "
            f"{qc_summary} "
            "Apply saves the current Design Parameters as the working run snapshot. Run Design uses the applied working snapshot."
        )


__all__ = ["DesignParametersDialog"]
# [P0059b-r2b] end
