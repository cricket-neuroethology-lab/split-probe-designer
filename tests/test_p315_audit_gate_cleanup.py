from __future__ import annotations

import subprocess
import unittest
import unittest.mock as mock
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.jobs.design_run_stub import (
    _apply_tm_filters_and_preference,
    _build_primer3_check_record,
    _build_candidate_primer3_rows,
    _candidate_generation_config,
    _collect_tile_screen_rows,
    _is_valid_primer3_metric,
    _primer3_cfg_from_run_context,
    _resolve_requested_full_probe_qc_engines,
    _resolved_max_alignments_for_tile_screen,
    _run_blast_short,
    _run_bowtie2,
    _score_contract_config,
    _select_qc_candidate_subset,
)


def _flag_value(command: list[str], flag: str) -> str | None:
    try:
        idx = command.index(flag)
    except ValueError:
        return None
    return command[idx + 1] if idx + 1 < len(command) else None


# ---------------------------------------------------------------------------
# P315-1: half_len_pref_nt removed from public UI, engine unaffected
# ---------------------------------------------------------------------------
class HalfLenPrefRemovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt5") is None:
            raise unittest.SkipTest("PyQt5 is not installed in this Python environment")
        from PyQt5.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_dialog(self, tmp_path):
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        return DesignParametersDialog(db_path=tmp_path / "assets.sqlite3")

    def test_widget_not_present_in_public_ui(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            self.assertFalse(hasattr(dialog, "half_len_pref"))
            self.assertFalse(hasattr(dialog, "derived_full_len_pref_label"))
            sections = dialog._collect_sections()
            self.assertNotIn("half_len_pref", sections["sweep"])
            self.assertNotIn("probe_len_pref", sections["sweep"])

    def test_legacy_working_snapshot_with_half_len_pref_loads_without_error(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            legacy_sections = {
                "sweep": {
                    "half_len_min": 12,
                    "half_len_pref": 15,
                    "half_len_max": 20,
                    "probe_len_pref": 32,
                    "scan_step": 1,
                },
                "search": {},
                "primer3": {},
                "scoring": {},
            }
            # Must not raise despite half_len_pref/probe_len_pref no longer
            # mapping to any widget.
            dialog._apply_sections(legacy_sections)
            self.assertEqual(dialog.half_len_min.value(), 12)
            self.assertEqual(dialog.half_len_max.value(), 20)

    def test_engine_ignores_half_len_pref_nt_even_if_present_in_run_context(self) -> None:
        run_context_without = {
            "design_defaults_snapshot": {
                "candidate_generation": {"half_len_min_nt": 10, "half_len_max_nt": 30},
            }
        }
        run_context_with_stale_key = {
            "design_defaults_snapshot": {
                "candidate_generation": {
                    "half_len_min_nt": 10,
                    "half_len_max_nt": 30,
                    # A legacy run_context.json may still carry this key.
                    "half_len_pref_nt": 999,
                },
            }
        }
        resolved_without = _candidate_generation_config(run_context_without)
        resolved_with = _candidate_generation_config(run_context_with_stale_key)
        self.assertEqual(resolved_without, resolved_with)
        self.assertNotIn("half_len_pref_nt", resolved_with)

    def test_new_default_preset_writes_omit_dead_sweep_fields(self) -> None:
        from split_probe_designer.db.asset_db import (
            create_design_parameter_preset,
            get_design_parameter_preset,
        )

        with TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "assets.sqlite3"
            preset_id = create_design_parameter_preset(db_path, preset_name="Fresh")
            sweep = get_design_parameter_preset(db_path, preset_id)["sweep"]
            self.assertEqual((sweep["half_len_min"], sweep["half_len_max"], sweep["gap_nt"]), (23, 27, 2))
            for stale_key in ("half_len_pref", "probe_len_min", "probe_len_pref", "probe_len_max"):
                self.assertNotIn(stale_key, sweep)


# ---------------------------------------------------------------------------
# P315-2: bowtie2_report_all_alignments removed from public UI, -k contract
# maintained, -a never emitted
# ---------------------------------------------------------------------------
class Bowtie2ReportAllRemovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt5") is None:
            raise unittest.SkipTest("PyQt5 is not installed in this Python environment")
        from PyQt5.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_dialog(self, tmp_path):
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        return DesignParametersDialog(db_path=tmp_path / "assets.sqlite3")

    def test_widget_not_present_in_public_ui(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            self.assertFalse(hasattr(dialog, "bowtie2_report_all_alignments"))
            sections = dialog._collect_sections()
            self.assertNotIn("bowtie2_report_all_alignments", sections["search"])

    def test_legacy_search_section_with_report_all_alignments_loads_without_error(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            legacy_sections = {
                "sweep": {},
                "search": {
                    "bowtie2_report_all_alignments": True,
                    "bowtie2_no_unaligned": False,
                    "bowtie2_alignment_mode": "local",
                },
                "primer3": {},
                "scoring": {},
            }
            dialog._apply_sections(legacy_sections)
            self.assertEqual(dialog.bowtie2_no_unaligned.isChecked(), False)
            self.assertEqual(dialog.bowtie2_alignment_mode.currentText(), "local")

    def _capture_bowtie2_command(self, search_defaults: dict[str, object], tmp_dir: str) -> list[str]:
        captured: dict[str, list[str]] = {}

        def fake_run(command, **_kwargs):
            captured["command"] = command
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with mock.patch(
            "split_probe_designer.jobs.design_run_stub.run_owned", side_effect=fake_run
        ):
            _run_bowtie2(
                bowtie2_executable="bowtie2",
                bowtie2_index_prefix="/fake/index",
                targets_fasta=Path(tmp_dir) / "targets.fasta",
                sam_path=Path(tmp_dir) / "out.sam",
                stderr_path=Path(tmp_dir) / "err.log",
                search_defaults=search_defaults,
            )
        return captured["command"]

    def test_generated_bowtie2_command_never_contains_dash_a(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            for report_all_value in (True, False, None):
                search_defaults: dict[str, object] = {"threads": 1}
                if report_all_value is not None:
                    search_defaults["report_all_alignments"] = report_all_value
                command = self._capture_bowtie2_command(search_defaults, tmp_dir)
                self.assertNotIn("-a", command, msg=f"report_all_value={report_all_value}")

    def test_k_contract_maintained_default_2(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            command = self._capture_bowtie2_command({"threads": 1}, tmp_dir)
            self.assertEqual(_flag_value(command, "-k"), "2")

    def test_max_alignments_for_tile_screen_below_2_floors_to_2(self) -> None:
        self.assertEqual(
            _resolved_max_alignments_for_tile_screen({"max_alignments_for_tile_screen": 1}), 2
        )
        self.assertEqual(
            _resolved_max_alignments_for_tile_screen({"max_alignments_for_tile_screen": 0}), 2
        )
        self.assertEqual(
            _resolved_max_alignments_for_tile_screen({"max_alignments_for_tile_screen": 5}), 5
        )
        self.assertEqual(_resolved_max_alignments_for_tile_screen({}), 2)

        with TemporaryDirectory() as tmp_dir:
            command = self._capture_bowtie2_command(
                {"threads": 1, "max_alignments_for_tile_screen": 1}, tmp_dir
            )
            self.assertEqual(_flag_value(command, "-k"), "2")


# ---------------------------------------------------------------------------
# P315-3: Primer3 Tm sentinel/non-finite validation
# ---------------------------------------------------------------------------
class Primer3TmSentinelValidationTests(unittest.TestCase):
    def test_normal_finite_tm_valid(self) -> None:
        for value in (0.0, 45.0, 60.0, 75.0):
            self.assertTrue(_is_valid_primer3_metric(value), value)

    def test_nan_tm_invalid(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(float("nan")))

    def test_inf_tm_invalid(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(float("inf")))
        self.assertFalse(_is_valid_primer3_metric(float("-inf")))

    def test_sentinel_tm_invalid(self) -> None:
        self.assertFalse(_is_valid_primer3_metric(-1.7976931348623157e308))

    def _run_build_candidate_primer3_rows(self, fake_primer3_results: dict) -> tuple[list, dict]:
        candidate_eval_rows = [
            {"candidate_id": "C1", "target_id": "T001", "anchor_id": "A1", "blast_screen_pass": 1},
            {"candidate_id": "C2", "target_id": "T001", "anchor_id": "A2", "blast_screen_pass": 1},
        ]
        child_rows = [
            {"candidate_id": "C1", "left_seq": "ACGTACGTACGTACGTACGT", "right_seq": "ACGTACGTACGTACGTACGT"},
            {"candidate_id": "C2", "left_seq": "ACGTACGTACGTACGTACGT", "right_seq": "ACGTACGTACGTACGTACGT"},
        ]
        run_context = {"design_defaults_snapshot": {}}
        with mock.patch(
            "split_probe_designer.jobs.design_run_stub._resolve_primer3_core_executable",
            return_value="/usr/bin/true",
        ), mock.patch(
            "split_probe_designer.jobs.design_run_stub._run_primer3_boulder_records",
            return_value=fake_primer3_results,
        ), mock.patch(
            "split_probe_designer.jobs.design_run_stub._selected_adaptor_sequences_for_primer3",
            return_value={
                "adaptor_5p_sequence": "", "adaptor_3p_sequence": "",
                "adaptor_5p_id": "", "adaptor_3p_id": "",
            },
        ):
            return _build_candidate_primer3_rows(
                run_context=run_context,
                child_rows=child_rows,
                candidate_eval_rows=candidate_eval_rows,
                emit=lambda _msg: None,
            )

    def _valid_structural_metrics(self) -> dict[str, str]:
        return {
            "PRIMER_LEFT_0_SELF_ANY_TH": "0.0", "PRIMER_LEFT_0_SELF_END_TH": "0.0",
            "PRIMER_LEFT_0_HAIRPIN_TH": "0.0", "PRIMER_RIGHT_0_SELF_ANY_TH": "0.0",
            "PRIMER_RIGHT_0_SELF_END_TH": "0.0", "PRIMER_RIGHT_0_HAIRPIN_TH": "0.0",
            "PRIMER_PAIR_0_COMPL_ANY_TH": "0.0", "PRIMER_PAIR_0_COMPL_END_TH": "0.0",
        }

    def test_sentinel_left_tm_end_to_end_marks_row_invalid_primer3_tm(self) -> None:
        fake_results = {
            "BASE::C1": {
                "PRIMER_LEFT_0_TM": "-1.7976931348623157e+308",
                "PRIMER_RIGHT_0_TM": "60.0",
                **self._valid_structural_metrics(),
            },
            "BASE::C2": {
                "PRIMER_LEFT_0_TM": "58.0", "PRIMER_RIGHT_0_TM": "60.0",
                **self._valid_structural_metrics(),
            },
        }
        rows, summary = self._run_build_candidate_primer3_rows(fake_results)
        by_id = {row["candidate_id"]: row for row in rows}

        self.assertEqual(by_id["C1"]["eval_status"], "invalid_primer3_tm")
        self.assertFalse(by_id["C1"]["primer3_tm_valid"])
        # Never reaches eval_status=="completed", so it must never enter the
        # primer3_penalty-summing branch or the left_tm/right_tm fields that
        # feed the Tm range filter / selection_score arithmetic.
        self.assertIsNone(by_id["C1"].get("left_tm"))
        self.assertIsNone(by_id["C1"].get("right_tm"))
        self.assertEqual(by_id["C1"]["primer3_penalty"], 0.0)
        # The 8 structural metrics were never reached (separate contract).
        self.assertIsNone(by_id["C1"]["primer3_metrics_valid"])

        self.assertEqual(by_id["C2"]["eval_status"], "completed")
        self.assertTrue(by_id["C2"]["primer3_tm_valid"])

    def test_nan_and_inf_right_tm_end_to_end_marks_row_invalid(self) -> None:
        for bad_value in ("nan", "inf", "-inf"):
            with self.subTest(bad_value=bad_value):
                fake_results = {
                    "BASE::C1": {
                        "PRIMER_LEFT_0_TM": "58.0",
                        "PRIMER_RIGHT_0_TM": bad_value,
                        **self._valid_structural_metrics(),
                    },
                    "BASE::C2": {
                        "PRIMER_LEFT_0_TM": "58.0", "PRIMER_RIGHT_0_TM": "60.0",
                        **self._valid_structural_metrics(),
                    },
                }
                rows, _summary = self._run_build_candidate_primer3_rows(fake_results)
                by_id = {row["candidate_id"]: row for row in rows}
                self.assertEqual(by_id["C1"]["eval_status"], "invalid_primer3_tm")
                self.assertFalse(by_id["C1"]["primer3_tm_valid"])

    def test_invalid_tm_excluded_from_selection_score_arithmetic(self) -> None:
        fake_results = {
            "BASE::C1": {
                "PRIMER_LEFT_0_TM": "-1.7976931348623157e+308",
                "PRIMER_RIGHT_0_TM": "60.0",
                **self._valid_structural_metrics(),
            },
            "BASE::C2": {
                "PRIMER_LEFT_0_TM": "58.0", "PRIMER_RIGHT_0_TM": "60.0",
                **self._valid_structural_metrics(),
            },
        }
        rows, _summary = self._run_build_candidate_primer3_rows(fake_results)

        run_context = {
            "design_defaults_snapshot": {
                "candidate_generation": {"low_complexity_entropy_min": 1.5},
                "primer3": {"tm_min": 57.0, "tm_pref": 60.0, "tm_max": 63.0},
                "scoring": {},
            }
        }
        child_rows = [
            {
                "candidate_id": cid, "target_id": "T001",
                "left_start_1based": 1, "left_end_1based": 20,
                "right_start_1based": 25, "right_end_1based": 44,
                "left_low_complexity_score": 3.9, "right_low_complexity_score": 3.9,
            }
            for cid in ("C1", "C2")
        ]

        tm_filtered_rows, _tm_summary = _apply_tm_filters_and_preference(
            run_context, rows, emit=lambda _msg: None
        )
        _selected, _subset_rows, _summary, scored_rows = _select_qc_candidate_subset(
            run_context=run_context, child_rows=child_rows, candidate_primer3_rows=tm_filtered_rows,
        )
        scored_ids = {row["candidate_id"] for row in scored_rows}
        self.assertNotIn("C1", scored_ids)
        self.assertIn("C2", scored_ids)

    def test_tm_filter_uses_candidate_identity_not_shared_anchor_only(self) -> None:
        rows = [
            {
                "candidate_id": "C1", "target_id": "T001", "anchor_id": "A1", "gap_nt": 2,
                "eval_status": "completed", "left_tm": 80.0, "right_tm": 80.0,
                "left_len_nt": 23, "right_len_nt": 23,
                "left_start_1based": 1, "left_end_1based": 23,
                "right_start_1based": 26, "right_end_1based": 48,
                "left_seq": "A" * 23, "right_seq": "C" * 23,
            },
            {
                "candidate_id": "C2", "target_id": "T001", "anchor_id": "A1", "gap_nt": 2,
                "eval_status": "completed", "left_tm": 60.0, "right_tm": 60.0,
                "left_len_nt": 23, "right_len_nt": 23,
                "left_start_1based": 1, "left_end_1based": 23,
                "right_start_1based": 26, "right_end_1based": 48,
                "left_seq": "A" * 23, "right_seq": "C" * 23,
            },
        ]
        run_context = {
            "design_defaults_snapshot": {
                "primer3": {"tm_min": 58.0, "tm_pref": 60.0, "tm_max": 64.0},
            }
        }
        filtered_rows, summary = _apply_tm_filters_and_preference(
            run_context, rows, emit=lambda _msg: None
        )
        self.assertEqual([row["candidate_id"] for row in filtered_rows], ["C2"])
        self.assertEqual(summary["rejected_group_count"], 0)

    def test_tm_filter_rejects_missing_candidate_identity(self) -> None:
        row = {
            "target_id": "T001", "anchor_id": "A1", "gap_nt": 2,
            "eval_status": "completed", "left_tm": 60.0, "right_tm": 60.0,
            "left_len_nt": 23, "right_len_nt": 23,
            "left_start_1based": 1, "left_end_1based": 23,
            "right_start_1based": 26, "right_end_1based": 48,
            "left_seq": "A" * 23, "right_seq": "C" * 23,
        }
        with self.assertRaisesRegex(ValueError, "candidate_id"):
            _apply_tm_filters_and_preference(
                {"design_defaults_snapshot": {"primer3": {"tm_min": 58.0, "tm_max": 64.0}}},
                [row],
                emit=lambda _msg: None,
            )

    def test_valid_but_out_of_range_tm_gets_different_reason_than_sentinel(self) -> None:
        # A real, finite Tm (95.0) that is simply outside tm_min/tm_max must
        # be rejected by the group-level Tm range filter with its own
        # left_empty/right_empty reason -- not conflated with the
        # invalid_primer3_tm sentinel contract, which never fires here.
        completed_row = {
            "candidate_id": "C1", "target_id": "T001", "anchor_id": "A1", "gap_nt": 2,
            "eval_status": "completed", "primer3_metrics_valid": True, "primer3_tm_valid": True,
            "left_tm": 95.0, "right_tm": 95.0,
            "left_len_nt": 20, "right_len_nt": 20,
            "left_start_1based": 1, "left_end_1based": 20,
            "right_start_1based": 25, "right_end_1based": 44,
            "left_seq": "A" * 20, "right_seq": "A" * 20,
        }
        run_context = {
            "design_defaults_snapshot": {
                "primer3": {"tm_min": 57.0, "tm_pref": 60.0, "tm_max": 63.0},
            }
        }
        filtered_rows, summary = _apply_tm_filters_and_preference(
            run_context, [completed_row], emit=lambda _msg: None
        )
        self.assertEqual(filtered_rows, [])
        self.assertEqual(summary["rejected_group_count"], 1)
        reason = summary["rejected_groups"][0]["reason"]
        self.assertIn(reason, ("left_empty", "right_empty"))
        self.assertNotEqual(reason, "invalid_primer3_tm")


# ---------------------------------------------------------------------------
# P315-4: UI -> engine consumption gate (Algorithm Audit v2 Section 13
# regression fixture). Every currently editable DesignParametersDialog field
# must be traced UI -> _collect_sections -> run_context snapshot -> the
# actual engine reader/consumer, not merely confirmed present in the
# snapshot dict.
# ---------------------------------------------------------------------------
class UiToEngineConsumptionGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if find_spec("PyQt5") is None:
            raise unittest.SkipTest("PyQt5 is not installed in this Python environment")
        from PyQt5.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def _make_dialog(self, tmp_path):
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog

        return DesignParametersDialog(db_path=tmp_path / "assets.sqlite3")

    def _run_context_from_dialog(self, dialog) -> dict[str, object]:
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

        tab = RunSetupTab.__new__(RunSetupTab)
        working_payload = dialog._working_snapshot_payload()
        snapshot = tab._build_run_ready_design_defaults_snapshot(
            legacy_defaults={}, working_payload=working_payload,
        )
        return {
            "design_defaults_snapshot": snapshot,
            "full_probe_qc_engine": str(snapshot.get("full_probe_qc_engine", "none")),
        }

    def test_all_editable_candidate_generation_fields_reach_engine(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.half_len_min.setValue(11)
            dialog.half_len_max.setValue(29)
            dialog.scan_step.setValue(7)
            dialog.gap_nt.setValue(5)
            dialog.max_homopolymer_nt.setValue(9)
            dialog.low_complexity_entropy_min.setValue(2.25)
            dialog.repeat_motif_2mer.setValue(11)
            dialog.repeat_motif_3mer.setValue(9)
            dialog.repeat_motif_4mer.setValue(8)
            dialog.gc_min.setValue(20.0)
            dialog.gc_max.setValue(80.0)

            run_context = self._run_context_from_dialog(dialog)
            resolved = _candidate_generation_config(run_context)

            self.assertEqual(resolved["half_len_min_nt"], 11)
            self.assertEqual(resolved["half_len_max_nt"], 29)
            self.assertEqual(resolved["anchor_step_nt"], 7)
            self.assertEqual(resolved["gap_nt"], 5)
            self.assertEqual(resolved["max_homopolymer_nt"], 9)
            self.assertAlmostEqual(resolved["low_complexity_entropy_min"], 2.25)
            self.assertEqual(resolved["repeat_motif_min_repeats_2mer"], 11)
            self.assertEqual(resolved["repeat_motif_min_repeats_3mer"], 9)
            self.assertEqual(resolved["repeat_motif_min_repeats_4mer"], 8)
            self.assertAlmostEqual(resolved["gc_min_fraction"], 0.20)
            self.assertAlmostEqual(resolved["gc_max_fraction"], 0.80)

    def test_all_editable_primer3_tm_fields_reach_engine(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.tm_min.setValue(50.0)
            dialog.tm_pref.setValue(55.0)
            dialog.tm_max.setValue(60.0)

            run_context = self._run_context_from_dialog(dialog)
            resolved = _primer3_cfg_from_run_context(run_context)

            self.assertAlmostEqual(resolved["tm_min"], 50.0)
            self.assertAlmostEqual(resolved["tm_pref"], 55.0)
            self.assertAlmostEqual(resolved["tm_max"], 60.0)

    def test_all_editable_scoring_fields_reach_engine(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.tm_quality_weight.setValue(2.0)
            dialog.primer3_quality_weight.setValue(3.0)
            dialog.repeat_quality_weight.setValue(4.0)
            dialog.structure_quality_weight.setValue(5.0)
            dialog.primer3_penalty_reference_max.setValue(199.0)
            dialog.structure_alert_threshold.setValue(2.5)
            dialog.structure_score_reference.setValue(9.5)

            run_context = self._run_context_from_dialog(dialog)
            resolved = _score_contract_config(run_context)

            self.assertAlmostEqual(resolved["tm_quality_weight"], 2.0)
            self.assertAlmostEqual(resolved["primer3_quality_weight"], 3.0)
            self.assertAlmostEqual(resolved["repeat_quality_weight"], 4.0)
            self.assertAlmostEqual(resolved["structure_quality_weight"], 5.0)
            self.assertAlmostEqual(resolved["primer3_penalty_reference_max"], 199.0)
            self.assertAlmostEqual(resolved["structure_alert_threshold"], 2.5)
            self.assertAlmostEqual(resolved["structure_score_reference"], 9.5)

    def test_all_editable_blast_fields_reach_generated_command(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            dialog.percent_identity.setValue(77.5)
            dialog.query_coverage.setValue(66.5)
            self.assertFalse(hasattr(dialog, "max_hsps"))
            idx = dialog.blast_dust.findText("yes")
            dialog.blast_dust.setCurrentIndex(idx)
            idx = dialog.blast_soft_masking.findText("true")
            dialog.blast_soft_masking.setCurrentIndex(idx)

            run_context = self._run_context_from_dialog(dialog)
            blast_short = run_context["design_defaults_snapshot"]["search_defaults"]["blast_short"]

            captured: dict[str, list[str]] = {}

            def fake_run(command, **_kwargs):
                captured["command"] = command
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            with mock.patch(
                "split_probe_designer.jobs.design_run_stub.run_owned", side_effect=fake_run
            ):
                _run_blast_short(
                    blastn_executable="blastn",
                    blast_db_prefix="/fake/db",
                    targets_fasta=Path(tmp_dir) / "t.fasta",
                    out_path=Path(tmp_dir) / "out.tsv",
                    stderr_path=Path(tmp_dir) / "err.log",
                    search_defaults=blast_short,
                )

            command = captured["command"]
            self.assertEqual(_flag_value(command, "-perc_identity"), "77.5")
            self.assertEqual(_flag_value(command, "-qcov_hsp_perc"), "66.5")
            self.assertIsNone(_flag_value(command, "-max_hsps"))
            self.assertEqual(_flag_value(command, "-max_target_seqs"), "10000")
            self.assertEqual(_flag_value(command, "-dust"), "yes")
            self.assertEqual(_flag_value(command, "-soft_masking"), "true")

    def test_all_editable_bowtie2_fields_reach_generated_command(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            idx = dialog.bowtie2_alignment_mode.findText("local")
            dialog.bowtie2_alignment_mode.setCurrentIndex(idx)
            idx = dialog.bowtie2_sensitivity_preset.findText("fast")
            dialog.bowtie2_sensitivity_preset.setCurrentIndex(idx)
            dialog.bowtie2_no_unaligned.setChecked(False)

            run_context = self._run_context_from_dialog(dialog)
            bowtie2_defaults = run_context["design_defaults_snapshot"]["search_defaults"]["bowtie2"]

            captured: dict[str, list[str]] = {}

            def fake_run(command, **_kwargs):
                captured["command"] = command
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            with mock.patch(
                "split_probe_designer.jobs.design_run_stub.run_owned", side_effect=fake_run
            ):
                _run_bowtie2(
                    bowtie2_executable="bowtie2",
                    bowtie2_index_prefix="/fake/index",
                    targets_fasta=Path(tmp_dir) / "targets.fasta",
                    sam_path=Path(tmp_dir) / "out.sam",
                    stderr_path=Path(tmp_dir) / "err.log",
                    search_defaults=bowtie2_defaults,
                )

            command = captured["command"]
            self.assertIn("--local", command)
            self.assertNotIn("--end-to-end", command)
            self.assertIn("--fast", command)
            self.assertNotIn("--no-unal", command)

    def test_full_probe_qc_engine_field_reaches_engine(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            idx = dialog.full_probe_qc_engine_combo.findData("rnastructure")
            dialog.full_probe_qc_engine_combo.setCurrentIndex(idx)

            run_context = self._run_context_from_dialog(dialog)
            requested_engine, _executed = _resolve_requested_full_probe_qc_engines(run_context)
            self.assertEqual(requested_engine, "rnastructure")

    def test_structure_qc_note_describes_r5_rejection_and_none_skip(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            idx = dialog.full_probe_qc_engine_combo.findData("rnastructure")
            dialog.full_probe_qc_engine_combo.setCurrentIndex(idx)
            note = dialog.structure_engine_note.text()
            self.assertIn("is rejected", note)
            self.assertIn("reruns non-overlapping selection", note)
            self.assertIn("original non-structure selection_score is unchanged", note)
            idx = dialog.full_probe_qc_engine_combo.findData("none")
            dialog.full_probe_qc_engine_combo.setCurrentIndex(idx)
            self.assertIn("disabled", dialog.structure_engine_note.text())

    def test_algorithm_audit_v2_section_13_class_d_count_is_zero(self) -> None:
        """Consolidated gate: as of P315, no currently-editable
        DesignParametersDialog field is a class-D (UI-editable but
        engine-unused) parameter. This test intentionally re-asserts the two
        confirmed-and-fixed findings from docs/algorithm_audit_v2.md so a
        future regression (re-adding a dead field, or adding a new one
        without wiring it up) fails loudly here rather than silently.
        """
        with TemporaryDirectory() as tmp_dir:
            dialog = self._make_dialog(Path(tmp_dir))
            # D-1 (half_len_pref_nt) and D-2 (bowtie2_report_all_alignments)
            # must not exist as widgets at all.
            self.assertFalse(hasattr(dialog, "half_len_pref"))
            self.assertFalse(hasattr(dialog, "bowtie2_report_all_alignments"))


class ExplicitZeroAndGeometryContractTests(unittest.TestCase):
    def test_candidate_generation_preserves_legal_explicit_zero_values(self) -> None:
        resolved = _candidate_generation_config(
            {
                "design_defaults_snapshot": {
                    "candidate_generation": {
                        "gc_min_fraction": 0.0,
                        "low_complexity_entropy_min": 0.0,
                    }
                }
            }
        )
        self.assertEqual(resolved["gc_min_fraction"], 0.0)
        self.assertEqual(resolved["low_complexity_entropy_min"], 0.0)

    def test_candidate_generation_omitted_values_use_defaults(self) -> None:
        resolved = _candidate_generation_config({"design_defaults_snapshot": {"candidate_generation": {}}})
        self.assertEqual(resolved["gap_nt"], 2)
        self.assertEqual(resolved["half_len_min_nt"], 23)
        self.assertEqual(resolved["half_len_max_nt"], 27)

    def test_candidate_generation_rejects_invalid_zero_lengths(self) -> None:
        for key in ("gap_nt", "anchor_step_nt", "half_len_min_nt", "half_len_max_nt"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, key):
                    _candidate_generation_config(
                        {"design_defaults_snapshot": {"candidate_generation": {key: 0}}}
                    )

    def test_bowtie2_tile_uses_contiguous_antisense_orientation(self) -> None:
        child_rows = [
            {
                "candidate_id": "C1", "target_id": "T001", "anchor_id": "A1",
                "pass_pair": 1, "left_len_nt": 4, "right_len_nt": 4,
                "gap_start_1based": 5, "gap_end_1based": 6,
                "left_seq": "LLLL", "right_seq": "RRRR",
            }
        ]
        rows = _collect_tile_screen_rows(child_rows)
        self.assertEqual(rows[0]["tile_sequence"], "RRRRNNLLLL")

    def test_primer3_record_sets_explicit_user_facing_size_and_tm_contract(self) -> None:
        record = _build_primer3_check_record(
            "BASE::C1",
            "A" * 23,
            "C" * 27,
            {"tm_min": 58.0, "tm_pref": 60.0, "tm_max": 64.0},
        )
        self.assertEqual(record["PRIMER_MIN_SIZE"], "23")
        self.assertEqual(record["PRIMER_OPT_SIZE"], "25")
        self.assertEqual(record["PRIMER_MAX_SIZE"], "27")
        self.assertEqual(record["PRIMER_MIN_TM"], "58.0")
        self.assertEqual(record["PRIMER_OPT_TM"], "60.0")
        self.assertEqual(record["PRIMER_MAX_TM"], "64.0")


if __name__ == "__main__":
    unittest.main()
