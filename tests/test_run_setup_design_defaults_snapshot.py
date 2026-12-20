from __future__ import annotations

import unittest
from importlib.util import find_spec
from tempfile import gettempdir
from types import SimpleNamespace
from unittest.mock import patch


class DesignDefaultsSnapshotMergeTests(unittest.TestCase):
    """P310: values a user sets in DesignParametersDialog must reach the
    exact run_context.json / design_run_stub.py keys the algorithm reads
    (candidate_generation.*, search_defaults.bowtie2.*,
    search_defaults.blast_short.*) -- not just be saved somewhere inert.

    RunSetupTab is a QWidget; its merge helpers are pure data
    transformations that don't touch any widget state, so we build an
    uninitialized instance via RunSetupTab.__new__(RunSetupTab) to call them
    directly without needing a full runtime_context/asset_db/history_db
    wiring.
    """

    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not installed in this Python environment")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

        cls.RunSetupTab = RunSetupTab

    def _tab(self):
        return self.RunSetupTab.__new__(self.RunSetupTab)

    def test_sweep_section_reaches_candidate_generation_keys(self) -> None:
        tab = self._tab()
        sweep = {
            "half_len_min": 15,
            "half_len_pref": 18,
            "half_len_max": 25,
            "scan_step": 2,
            "gap_nt": 3,
            "max_homopolymer_nt": 5,
            "low_complexity_entropy_min": 1.2,
            "repeat_motif_min_repeats_2mer": 5,
            "repeat_motif_min_repeats_3mer": 4,
            "repeat_motif_min_repeats_4mer": 4,
        }
        candidate_generation = tab._merge_candidate_generation_from_sweep({}, sweep)

        self.assertEqual(candidate_generation["half_len_min_nt"], 15)
        self.assertEqual(candidate_generation["half_len_max_nt"], 25)
        self.assertEqual(candidate_generation["anchor_step_nt"], 2)
        self.assertEqual(candidate_generation["gap_nt"], 3)
        self.assertEqual(candidate_generation["max_homopolymer_nt"], 5)
        self.assertEqual(candidate_generation["low_complexity_entropy_min"], 1.2)
        self.assertEqual(candidate_generation["repeat_motif_min_repeats_2mer"], 5)
        self.assertEqual(candidate_generation["repeat_motif_min_repeats_3mer"], 4)
        self.assertEqual(candidate_generation["repeat_motif_min_repeats_4mer"], 4)

    def test_explicit_gap_nt_takes_precedence_over_derived_formula(self) -> None:
        tab = self._tab()
        # probe_len implies gap = 40 - 2*15 = 10, but an explicit gap_nt=3
        # (the new directly-editable field) must win.
        sweep = {
            "half_len_min": 15,
            "half_len_max": 15,
            "probe_len_min": 40,
            "gap_nt": 3,
        }
        candidate_generation = tab._merge_candidate_generation_from_sweep({}, sweep)
        self.assertEqual(candidate_generation["gap_nt"], 3)

    def test_missing_gap_nt_falls_back_to_derived_formula_for_old_presets(self) -> None:
        tab = self._tab()
        sweep = {"half_len_pref": 15, "probe_len_pref": 32}
        candidate_generation = tab._merge_candidate_generation_from_sweep({}, sweep)
        self.assertEqual(candidate_generation["gap_nt"], 2)

    def test_primer3_gc_reaches_candidate_generation_as_fraction(self) -> None:
        tab = self._tab()
        candidate_generation = tab._merge_candidate_generation_from_primer3(
            {}, {"gc_min": 40.0, "gc_max": 65.0}
        )
        self.assertAlmostEqual(candidate_generation["gc_min_fraction"], 0.40)
        self.assertAlmostEqual(candidate_generation["gc_max_fraction"], 0.65)

    def test_search_section_reaches_bowtie2_and_blast_short_keys(self) -> None:
        tab = self._tab()
        search = {
            "percent_identity": 92.5,
            "query_coverage": 88.0,
            "max_hsps": 2,
            "blast_dust": "yes",
            "blast_soft_masking": "true",
            # [P315-2] a legacy search_section may still carry this key; it
            # must be silently ignored (not propagated into bowtie2).
            "bowtie2_report_all_alignments": False,
            "bowtie2_no_unaligned": False,
            "bowtie2_alignment_mode": "local",
            "bowtie2_sensitivity_preset": "fast",
        }
        search_defaults = tab._merge_search_defaults_from_search_section({}, search)

        blast_short = search_defaults["blast_short"]
        self.assertEqual(blast_short["perc_identity"], 92.5)
        self.assertEqual(blast_short["qcov_hsp_perc"], 88.0)
        self.assertNotIn("max_hsps", blast_short)
        self.assertEqual(blast_short["dust"], "yes")
        self.assertEqual(blast_short["soft_masking"], "true")

        bowtie2 = search_defaults["bowtie2"]
        self.assertNotIn("report_all_alignments", bowtie2)
        self.assertEqual(bowtie2["no_unaligned"], False)
        self.assertEqual(bowtie2["alignment_mode"], "local")
        self.assertEqual(bowtie2["sensitivity_preset"], "fast")

    def test_full_snapshot_merge_produces_keys_design_run_stub_reads(self) -> None:
        """End-to-end merge as run_setup_tab._build_run_ready_design_defaults_snapshot
        performs it, then confirm _candidate_generation_config (the actual
        design_run_stub.py reader) resolves the values -- not just that the
        merge dict happens to contain matching keys.
        """
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from split_probe_designer.jobs.design_run_stub import _candidate_generation_config

        tab = self._tab()
        legacy_defaults = {"candidate_generation": {}, "search_defaults": {}}
        working_payload = {
            "preset_id": "default",
            "full_probe_qc_engine": "none",
            "sweep": {
                "half_len_min": 16,
                "half_len_pref": 19,
                "half_len_max": 22,
                "scan_step": 3,
                "gap_nt": 4,
                "max_homopolymer_nt": 6,
                "low_complexity_entropy_min": 1.1,
                "repeat_motif_min_repeats_2mer": 6,
                "repeat_motif_min_repeats_3mer": 5,
                "repeat_motif_min_repeats_4mer": 5,
            },
            "search": {
                "percent_identity": 91.0,
                "query_coverage": 87.0,
                "max_hsps": 3,
            },
            "primer3": {"gc_min": 30.0, "gc_max": 70.0},
            "scoring": {},
        }

        snapshot = tab._build_run_ready_design_defaults_snapshot(
            legacy_defaults=legacy_defaults,
            working_payload=working_payload,
        )
        run_context = {"design_defaults_snapshot": snapshot}
        resolved = _candidate_generation_config(run_context)

        self.assertEqual(snapshot["scientific_selection_mode"], "structure_aware_uncapped_v1")
        self.assertEqual(resolved["half_len_min_nt"], 16)
        self.assertEqual(resolved["half_len_max_nt"], 22)
        self.assertEqual(resolved["anchor_step_nt"], 3)
        self.assertEqual(resolved["gap_nt"], 4)
        self.assertEqual(resolved["max_homopolymer_nt"], 6)
        self.assertEqual(resolved["low_complexity_entropy_min"], 1.1)
        self.assertEqual(resolved["repeat_motif_min_repeats_2mer"], 6)
        self.assertEqual(resolved["repeat_motif_min_repeats_3mer"], 5)
        self.assertEqual(resolved["repeat_motif_min_repeats_4mer"], 5)
        self.assertAlmostEqual(resolved["gc_min_fraction"], 0.30)
        self.assertAlmostEqual(resolved["gc_max_fraction"], 0.70)

    def test_no_apply_snapshot_contains_complete_scientific_sections(self) -> None:
        tab = self._tab()
        legacy_defaults = {
            "candidate_generation": {
                "gap_nt": 2,
                "anchor_step_nt": 1,
                "half_len_min_nt": 23,
                "half_len_max_nt": 27,
                "gc_min_fraction": 0.40,
                "gc_max_fraction": 0.65,
                "max_homopolymer_nt": 4,
                "low_complexity_entropy_min": 1.50,
                "repeat_motif_min_repeats_2mer": 4,
                "repeat_motif_min_repeats_3mer": 3,
                "repeat_motif_min_repeats_4mer": 3,
            },
            "search_defaults": {
                "bowtie2": {
                    "alignment_mode": "end-to-end",
                    "sensitivity_preset": "very-sensitive",
                    "no_unaligned": True,
                },
                "blast_short": {
                    "task": "blastn-short",
                    "dust": "no",
                    "soft_masking": "false",
                    "outfmt": "6 qseqid sseqid sstart send sstrand length pident mismatch gapopen qstart qend evalue bitscore",
                    "perc_identity": 85.0,
                },
            },
        }
        snapshot = tab._build_run_ready_design_defaults_snapshot(
            legacy_defaults=legacy_defaults,
            working_payload=None,
        )

        self.assertEqual(snapshot["design_parameter_source"], "legacy_defaults")
        self.assertEqual(snapshot["scientific_selection_mode"], "structure_aware_uncapped_v1")
        self.assertEqual(snapshot["full_probe_qc_engine"], "viennarna")
        self.assertEqual(snapshot["primer3"]["tm_min"], 61.5)
        self.assertEqual(snapshot["primer3"]["tm_pref"], 64.0)
        self.assertEqual(snapshot["primer3"]["tm_max"], 66.5)
        self.assertEqual(snapshot["scoring"]["score_contract_version"], "weighted_score_v1")
        self.assertEqual(snapshot["scoring"]["primer3_penalty_reference_max"], 150.0)

    def test_gui_run_snapshot_uses_canonical_adaptor_identity_schema(self) -> None:
        tab = self._tab()
        tab._runtime_context = lambda: SimpleNamespace(
            asset_db_path=f"{gettempdir()}/synthetic-assets.sqlite3"
        )
        tab._selected_adaptor_ids = lambda: {"5p": "P1", "3p": "P2"}
        legacy_rows = [
            {"record_id": "P1", "probe_side": "5p", "sequence": "GGTACGCGAaa"},
            {"record_id": "P2", "probe_side": "3p", "sequence": "aaAGGTAGGTGTAA"},
        ]
        details = {
            "P1": {
                "asset_id": "P1", "asset_kind": "adaptor_5p",
                "raw_sequence": "GGTACGCGAaa", "normalized_sequence": "GGTACGCGAAA",
                "spacer_seq": "AA", "spacer_start_1based": 10, "spacer_end_1based": 11,
                "validation_status": "valid", "is_enabled": 1,
            },
            "P2": {
                "asset_id": "P2", "asset_kind": "adaptor_3p",
                "raw_sequence": "aaAGGTAGGTGTAA", "normalized_sequence": "AAAGGTAGGTGTAA",
                "spacer_seq": "AA", "spacer_start_1based": 1, "spacer_end_1based": 2,
                "validation_status": "valid", "is_enabled": 1,
            },
        }
        module = "split_probe_designer.ui.tabs.run_setup_tab"
        with patch(f"{module}.get_selected_adaptor_records", return_value=legacy_rows), patch(
            f"{module}.get_sequence_asset_details", side_effect=lambda _db, asset_id: details[asset_id]
        ):
            self.assertEqual(
                tab._selected_adaptor_records(),
                [
                    {"asset_id": "P1", "probe_side": "5p", "sequence": "GGTACGCGAaa"},
                    {"asset_id": "P2", "probe_side": "3p", "sequence": "aaAGGTAGGTGTAA"},
                ],
            )
            assets = tab._selected_sequence_asset_records()
        self.assertEqual(assets, [details["P1"], details["P2"]])


class DesignParametersDialogWidgetContractTests(unittest.TestCase):
    """Confirms the dialog widgets added in P310 actually round-trip through
    _collect_sections/_apply_sections, and that the removed
    offtarget_penalty/repeat_penalty widgets no longer exist while old
    working JSON containing those keys still loads without error.
    """

    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt6") is None:
            raise unittest.SkipTest("PyQt6 is not installed in this Python environment")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_dialog(self, tmp_path):
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        return DesignParametersDialog(db_path=tmp_path / "assets.sqlite3")

    def test_new_fields_round_trip_through_collect_and_apply(self) -> None:
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.gap_nt.setValue(5)
            dialog.max_homopolymer_nt.setValue(7)
            dialog.low_complexity_entropy_min.setValue(1.75)
            dialog.repeat_motif_2mer.setValue(6)
            dialog.repeat_motif_3mer.setValue(5)
            dialog.repeat_motif_4mer.setValue(5)
            dialog.bowtie2_no_unaligned.setChecked(False)
            idx = dialog.bowtie2_alignment_mode.findText("local")
            dialog.bowtie2_alignment_mode.setCurrentIndex(idx)
            idx = dialog.blast_dust.findText("yes")
            dialog.blast_dust.setCurrentIndex(idx)

            sections = dialog._collect_sections()
            self.assertEqual(
                dialog._working_snapshot_payload()["scientific_selection_mode"],
                "structure_aware_uncapped_v1",
            )
            self.assertEqual(sections["sweep"]["gap_nt"], 5)
            self.assertEqual(sections["sweep"]["max_homopolymer_nt"], 7)
            self.assertEqual(sections["sweep"]["low_complexity_entropy_min"], 1.75)
            self.assertEqual(sections["sweep"]["repeat_motif_min_repeats_2mer"], 6)
            self.assertEqual(sections["search"]["bowtie2_alignment_mode"], "local")
            self.assertEqual(sections["search"]["blast_dust"], "yes")
            self.assertNotIn("bowtie2_report_all_alignments", sections["search"])
            self.assertEqual(sections["search"]["bowtie2_no_unaligned"], False)

            # A fresh dialog re-applying those exact sections must reproduce
            # the same widget values (the load path DesignParametersDialog
            # uses when a preset/working-snapshot is loaded).
            dialog2 = self._make_dialog(Path(tmp_dir))
            dialog2._apply_sections(sections)
            self.assertEqual(dialog2.gap_nt.value(), 5)
            self.assertEqual(dialog2.max_homopolymer_nt.value(), 7)
            self.assertAlmostEqual(dialog2.low_complexity_entropy_min.value(), 1.75)
            self.assertEqual(dialog2.bowtie2_alignment_mode.currentText(), "local")
            self.assertEqual(dialog2.blast_dust.currentText(), "yes")

    def test_offtarget_and_repeat_penalty_widgets_removed(self) -> None:
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            self.assertFalse(hasattr(dialog, "offtarget_penalty"))
            self.assertFalse(hasattr(dialog, "repeat_penalty"))
            sections = dialog._collect_sections()
            self.assertNotIn("offtarget_penalty", sections["scoring"])
            self.assertNotIn("repeat_penalty", sections["scoring"])

    def test_old_working_snapshot_with_removed_keys_still_applies_without_error(self) -> None:
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            old_sections = {
                "sweep": {"half_len_min": 9, "half_len_pref": 10, "half_len_max": 12, "scan_step": 1},
                "search": {"percent_identity": 85.0, "query_coverage": 100.0, "max_hsps": 1},
                "primer3": {"tm_min": 58.0, "tm_pref": 60.0, "tm_max": 64.0, "gc_min": 35.0, "gc_max": 65.0},
                # Pre-P313 scoring keys (offtarget_penalty/repeat_penalty were
                # already removed in P310; tm_penalty/gc_penalty/
                # primer3_penalty_weight/tm_balance_penalty_weight/
                # gc_balance_penalty_weight/structure_qc_penalty_weight/
                # self_structure_* were removed in P313's weighted_score_v1
                # redesign). None of these map to a widget anymore.
                "scoring": {
                    "offtarget_penalty": 150.0,
                    "repeat_penalty": 25.0,
                    "tm_penalty": 10.0,
                    "gc_penalty": 10.0,
                    "primer3_penalty_weight": 1.0,
                    "tm_balance_penalty_weight": 0.8,
                    "gc_balance_penalty_weight": 0.4,
                    "structure_qc_penalty_weight": 1.2,
                    "self_structure_alert_threshold": 5.0,
                    "self_structure_reject_threshold": 10.0,
                    "self_structure_penalty_weight": 25.0,
                },
            }
            # Must not raise despite none of these scoring keys mapping to a
            # widget anymore -- and the current weighted_score_v1 widgets
            # fall back to their own defaults since old keys don't collide
            # with the new key names.
            dialog._apply_sections(old_sections)
            self.assertEqual(dialog.tm_quality_weight.value(), 1.0)
            self.assertEqual(dialog.structure_alert_threshold.value(), 3.0)
            self.assertEqual(dialog.structure_score_reference.value(), 8.0)

    def test_gap_nt_field_is_editable_and_feeds_derived_full_length(self) -> None:
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.half_len_min.setValue(18)
            dialog.gap_nt.setValue(4)
            dialog._update_geometry_summary_labels()
            self.assertEqual(dialog.derived_full_len_min_label.text(), "40 nt")


if __name__ == "__main__":
    unittest.main()
