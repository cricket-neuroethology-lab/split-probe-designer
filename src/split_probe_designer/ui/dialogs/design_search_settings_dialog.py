from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from split_probe_designer.db.asset_db import (
    get_design_run_defaults,
    reset_design_run_defaults_to_packaged,
    set_design_run_defaults,
)


class DesignSearchSettingsDialog(QDialog):
    """[P310][DEPRECATED] Not opened from any live UI path anymore.

    This dialog used to be the only editor for the candidate-generation and
    Bowtie2/BLAST parameters that design_run_stub.py actually reads (via
    asset_db.get_design_run_defaults / set_design_run_defaults), but nothing
    in the running app ever instantiated it -- the "Design Parameters..."
    button opened DesignParametersDialog instead, so these settings were only
    editable by directly manipulating the asset DB. All of this dialog's
    fields have been added to DesignParametersDialog (see
    design_parameters_dialog.py's "Split-probe Geometry / Sweep" and
    "Search / Off-target" groups), which now writes them into
    run_context.json via run_setup_tab.py's
    _build_run_ready_design_defaults_snapshot merge helpers.

    Kept in the codebase (not deleted) for backward compatibility with any
    code that still imports it and because set_design_run_defaults/
    get_design_run_defaults remain the legacy-defaults fallback layer that
    DesignParametersDialog's values are merged on top of. Do not wire this
    dialog back into the UI -- extend DesignParametersDialog instead.
    """

    def __init__(self, asset_db_path: str | Path, parent=None) -> None:
        super().__init__(parent)
        self._asset_db_path = Path(asset_db_path).expanduser().resolve()
        self.setWindowTitle("Sweep / Search Settings")
        self.resize(560, 520)
        self._build_ui()
        self._load_from_db()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        self.candidate_group = QGroupBox("Candidate Generation")
        candidate_layout = QFormLayout(self.candidate_group)

        self.gap_spin = QSpinBox()
        self.gap_spin.setRange(1, 8)

        self.anchor_step_spin = QSpinBox()
        self.anchor_step_spin.setRange(1, 20)

        self.half_len_min_spin = QSpinBox()
        self.half_len_min_spin.setRange(8, 80)

        self.half_len_max_spin = QSpinBox()
        self.half_len_max_spin.setRange(8, 80)

        self.gc_min_spin = QDoubleSpinBox()
        self.gc_min_spin.setDecimals(2)
        self.gc_min_spin.setSingleStep(0.01)
        self.gc_min_spin.setRange(0.00, 1.00)

        self.gc_max_spin = QDoubleSpinBox()
        self.gc_max_spin.setDecimals(2)
        self.gc_max_spin.setSingleStep(0.01)
        self.gc_max_spin.setRange(0.00, 1.00)

        self.max_homopolymer_spin = QSpinBox()
        self.max_homopolymer_spin.setRange(2, 20)

        self.low_complexity_entropy_spin = QDoubleSpinBox()
        self.low_complexity_entropy_spin.setDecimals(2)
        self.low_complexity_entropy_spin.setSingleStep(0.05)
        self.low_complexity_entropy_spin.setRange(0.00, 4.00)

        self.repeat_motif_2mer_spin = QSpinBox()
        self.repeat_motif_2mer_spin.setRange(2, 20)

        self.repeat_motif_3mer_spin = QSpinBox()
        self.repeat_motif_3mer_spin.setRange(2, 20)

        self.repeat_motif_4mer_spin = QSpinBox()
        self.repeat_motif_4mer_spin.setRange(2, 20)

        candidate_layout.addRow("Gap nt", self.gap_spin)
        candidate_layout.addRow("Anchor step nt", self.anchor_step_spin)
        candidate_layout.addRow("Half len min nt", self.half_len_min_spin)
        candidate_layout.addRow("Half len max nt", self.half_len_max_spin)
        candidate_layout.addRow("GC min fraction", self.gc_min_spin)
        candidate_layout.addRow("GC max fraction", self.gc_max_spin)
        candidate_layout.addRow("Max homopolymer nt", self.max_homopolymer_spin)
        candidate_layout.addRow("Low-complexity entropy min", self.low_complexity_entropy_spin)
        candidate_layout.addRow("Repeat motif min repeats (2-mer)", self.repeat_motif_2mer_spin)
        candidate_layout.addRow("Repeat motif min repeats (3-mer)", self.repeat_motif_3mer_spin)
        candidate_layout.addRow("Repeat motif min repeats (4-mer)", self.repeat_motif_4mer_spin)

        self.bowtie2_group = QGroupBox("Bowtie2")
        bowtie2_layout = QFormLayout(self.bowtie2_group)

        self.bowtie2_report_all_checkbox = QCheckBox("Report all alignments (-a)")
        self.bowtie2_no_unaligned_checkbox = QCheckBox("Suppress unaligned records (--no-unal)")

        self.bowtie2_alignment_mode_combo = QComboBox()
        self.bowtie2_alignment_mode_combo.addItems(["end-to-end", "local"])

        self.bowtie2_sensitivity_combo = QComboBox()
        self.bowtie2_sensitivity_combo.addItems(
            ["very-sensitive", "sensitive", "fast", "very-fast"]
        )

        bowtie2_layout.addRow(self.bowtie2_report_all_checkbox)
        bowtie2_layout.addRow("Alignment mode", self.bowtie2_alignment_mode_combo)
        bowtie2_layout.addRow("Sensitivity preset", self.bowtie2_sensitivity_combo)
        bowtie2_layout.addRow(self.bowtie2_no_unaligned_checkbox)

        self.blast_group = QGroupBox("BLAST Short")
        blast_layout = QFormLayout(self.blast_group)

        self.blast_task_label = QLabel("blastn-short")
        self.blast_task_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.blast_dust_combo = QComboBox()
        self.blast_dust_combo.addItems(["no", "yes"])

        self.blast_soft_masking_combo = QComboBox()
        self.blast_soft_masking_combo.addItems(["false", "true"])

        self.blast_perc_identity_spin = QDoubleSpinBox()
        self.blast_perc_identity_spin.setDecimals(1)
        self.blast_perc_identity_spin.setSingleStep(0.5)
        self.blast_perc_identity_spin.setRange(50.0, 100.0)

        blast_layout.addRow("Task", self.blast_task_label)
        blast_layout.addRow("Dust", self.blast_dust_combo)
        blast_layout.addRow("Soft masking", self.blast_soft_masking_combo)
        blast_layout.addRow("Percent identity min", self.blast_perc_identity_spin)

        root_layout.addWidget(self.candidate_group)
        root_layout.addWidget(self.bowtie2_group)
        root_layout.addWidget(self.blast_group)

        footer_layout = QHBoxLayout()
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)

        self.reset_button = QPushButton("Reset to defaults")
        self.reset_button.clicked.connect(self._reset_to_defaults)

        footer_layout.addWidget(self.reset_button)
        footer_layout.addStretch(1)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel
        )
        self.button_box.accepted.connect(self._save)
        self.button_box.rejected.connect(self.reject)
        footer_layout.addWidget(self.button_box)

        root_layout.addLayout(footer_layout)

    def _load_from_db(self) -> None:
        defaults = get_design_run_defaults(self._asset_db_path)
        candidate = dict(defaults.get("candidate_generation") or {})
        bowtie2 = dict((defaults.get("search_defaults") or {}).get("bowtie2") or {})
        blast_short = dict((defaults.get("search_defaults") or {}).get("blast_short") or {})

        self.gap_spin.setValue(int(candidate.get("gap_nt", 2)))
        self.anchor_step_spin.setValue(int(candidate.get("anchor_step_nt", 1)))
        self.half_len_min_spin.setValue(int(candidate.get("half_len_min_nt", 18)))
        self.half_len_max_spin.setValue(int(candidate.get("half_len_max_nt", 23)))
        self.gc_min_spin.setValue(float(candidate.get("gc_min_fraction", 0.40)))
        self.gc_max_spin.setValue(float(candidate.get("gc_max_fraction", 0.65)))
        self.max_homopolymer_spin.setValue(int(candidate.get("max_homopolymer_nt", 4)))
        self.low_complexity_entropy_spin.setValue(float(candidate.get("low_complexity_entropy_min", 1.50)))
        self.repeat_motif_2mer_spin.setValue(int(candidate.get("repeat_motif_min_repeats_2mer", 4)))
        self.repeat_motif_3mer_spin.setValue(int(candidate.get("repeat_motif_min_repeats_3mer", 3)))
        self.repeat_motif_4mer_spin.setValue(int(candidate.get("repeat_motif_min_repeats_4mer", 3)))

        self.bowtie2_report_all_checkbox.setChecked(bool(bowtie2.get("report_all_alignments", True)))
        self.bowtie2_no_unaligned_checkbox.setChecked(bool(bowtie2.get("no_unaligned", True)))

        alignment_mode = str(bowtie2.get("alignment_mode", "end-to-end"))
        idx = self.bowtie2_alignment_mode_combo.findText(alignment_mode)
        self.bowtie2_alignment_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)

        sensitivity = str(bowtie2.get("sensitivity_preset", "very-sensitive"))
        idx = self.bowtie2_sensitivity_combo.findText(sensitivity)
        self.bowtie2_sensitivity_combo.setCurrentIndex(idx if idx >= 0 else 0)

        dust = str(blast_short.get("dust", "no"))
        idx = self.blast_dust_combo.findText(dust)
        self.blast_dust_combo.setCurrentIndex(idx if idx >= 0 else 0)

        soft_masking = str(blast_short.get("soft_masking", "false"))
        idx = self.blast_soft_masking_combo.findText(soft_masking)
        self.blast_soft_masking_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.blast_perc_identity_spin.setValue(float(blast_short.get("perc_identity", 95.0)))

    def _collect_payload(self) -> dict[str, object]:
        candidate = {
            "gap_nt": int(self.gap_spin.value()),
            "anchor_step_nt": int(self.anchor_step_spin.value()),
            "half_len_min_nt": int(self.half_len_min_spin.value()),
            "half_len_max_nt": int(self.half_len_max_spin.value()),
            "gc_min_fraction": float(self.gc_min_spin.value()),
            "gc_max_fraction": float(self.gc_max_spin.value()),
            "max_homopolymer_nt": int(self.max_homopolymer_spin.value()),
            "low_complexity_entropy_min": float(self.low_complexity_entropy_spin.value()),
            "repeat_motif_min_repeats_2mer": int(self.repeat_motif_2mer_spin.value()),
            "repeat_motif_min_repeats_3mer": int(self.repeat_motif_3mer_spin.value()),
            "repeat_motif_min_repeats_4mer": int(self.repeat_motif_4mer_spin.value()),
        }
        if candidate["half_len_min_nt"] > candidate["half_len_max_nt"]:
            raise ValueError("Half len min nt must be <= half len max nt.")
        if candidate["gc_min_fraction"] > candidate["gc_max_fraction"]:
            raise ValueError("GC min fraction must be <= GC max fraction.")

        return {
            "candidate_generation": candidate,
            "search_defaults": {
                "bowtie2": {
                    "report_all_alignments": bool(self.bowtie2_report_all_checkbox.isChecked()),
                    "alignment_mode": self.bowtie2_alignment_mode_combo.currentText().strip(),
                    "sensitivity_preset": self.bowtie2_sensitivity_combo.currentText().strip(),
                    "no_unaligned": bool(self.bowtie2_no_unaligned_checkbox.isChecked()),
                },
                "blast_short": {
                    "task": "blastn-short",
                    "dust": self.blast_dust_combo.currentText().strip(),
                    "soft_masking": self.blast_soft_masking_combo.currentText().strip(),
                    "outfmt": "6 qseqid sseqid sstart send sstrand length pident mismatch gapopen qstart qend evalue bitscore",
                    "perc_identity": float(self.blast_perc_identity_spin.value()),
                },
            },
        }

    def _reset_to_defaults(self) -> None:
        reset_design_run_defaults_to_packaged(self._asset_db_path)
        self._load_from_db()

    def _save(self) -> None:
        try:
            payload = self._collect_payload()
            set_design_run_defaults(self._asset_db_path, payload)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Save Settings Failed",
                f"Could not save sweep/search settings.\n\n{type(exc).__name__}: {exc}",
            )
            return

        self.accept()
