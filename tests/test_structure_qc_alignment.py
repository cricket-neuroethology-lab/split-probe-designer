from __future__ import annotations

import math
import unittest

from split_probe_designer.application.preparation import PreparationRequest
from split_probe_designer.application.structure_qc_contract import (
    DEFAULT_ALERT_THRESHOLD,
    DEFAULT_ENGINE,
    DEFAULT_SCORE_REFERENCE,
    R5_SELECTION_MODE,
    effective_r5_structure_qc_settings,
    normalize_r5_structure_qc_snapshot,
)
from split_probe_designer.full_probe_qc.rnastructure_adapter import _single_alert_level as rnastructure_alert
from split_probe_designer.full_probe_qc.viennarna_adapter import _single_alert_level as viennarna_alert
from split_probe_designer.jobs.design_run_stub import _score_contract_config
from split_probe_designer.jobs.structure_selection import validate_single


def snapshot(*, engine=DEFAULT_ENGINE, alert=DEFAULT_ALERT_THRESHOLD, reference=DEFAULT_SCORE_REFERENCE):
    return {
        "scientific_selection_mode": R5_SELECTION_MODE,
        "full_probe_qc_engine": engine,
        "scoring": {
            "structure_alert_threshold": alert,
            "structure_score_reference": reference,
        },
    }


class StructureQcAlignmentTests(unittest.TestCase):
    def test_r5_defaults_are_explicitly_normalized(self):
        normalized = normalize_r5_structure_qc_snapshot(
            {"scientific_selection_mode": R5_SELECTION_MODE, "scoring": {}}
        )
        self.assertEqual(normalized["full_probe_qc_engine"], "viennarna")
        self.assertEqual(normalized["scoring"]["structure_alert_threshold"], 3.0)
        self.assertEqual(normalized["scoring"]["structure_score_reference"], 8.0)

    def test_none_is_admitted_without_changing_inactive_thresholds(self):
        normalized = normalize_r5_structure_qc_snapshot(
            snapshot(engine="none", alert=2.5, reference=9.5)
        )
        self.assertEqual(normalized["full_probe_qc_engine"], "none")
        self.assertEqual(normalized["scoring"]["structure_alert_threshold"], 2.5)
        self.assertEqual(normalized["scoring"]["structure_score_reference"], 9.5)

    def test_rnastructure_is_admitted_explicitly(self):
        normalized = normalize_r5_structure_qc_snapshot(snapshot(engine="rnastructure"))
        self.assertEqual(normalized["full_probe_qc_engine"], "rnastructure")

    def test_unknown_engine_is_rejected_without_fallback(self):
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED_STRUCTURE_QC_ENGINE"):
            normalize_r5_structure_qc_snapshot(snapshot(engine="unknown"))

    def test_nondefault_and_exact_boundary_values_reach_all_calculators(self):
        normalized = normalize_r5_structure_qc_snapshot(snapshot(alert=2.5, reference=9.5))
        context = {
            "full_probe_qc_engine": "viennarna",
            "design_defaults_snapshot": normalized,
        }
        settings = effective_r5_structure_qc_settings(context)
        score_config = _score_contract_config(context)
        self.assertEqual(settings["alert_threshold"], 2.5)
        self.assertEqual(settings["score_reference"], 9.5)
        self.assertEqual(score_config["structure_alert_threshold"], 2.5)
        self.assertEqual(score_config["structure_score_reference"], 9.5)
        adapter_config = {"single_warn_threshold": 2.5, "single_reject_threshold": 9.5}
        for alert_function in (viennarna_alert, rnastructure_alert):
            self.assertEqual(alert_function(2.4999, adapter_config), "info")
            self.assertEqual(alert_function(2.5, adapter_config), "warn")
            self.assertEqual(alert_function(9.5, adapter_config), "reject")

    def test_r5_exact_reject_boundary_uses_configured_reference(self):
        sequence = "ACGTACGT"
        contract = {
            "executable": "/qualified/RNAfold",
            "warn_threshold": 2.5,
            "reject_threshold": 9.5,
        }

        def result(score, alert):
            dot = "." * len(sequence)
            energy = -score
            stdout = f">probe\n{sequence}\n{dot} ({energy:.4f})\n"
            return {
                "engine": "viennarna",
                "probe_id": "probe",
                "mfe_kcal_mol": energy,
                "score_raw": score,
                "penalty": score,
                "paired_count": 0,
                "unpaired_count": len(sequence),
                "paired_fraction": 0.0,
                "max_stem_bp": 0,
                "max_loop_nt": len(sequence),
                "structure_dot_bracket": dot,
                "alert_level": alert,
                "detail_json": {
                    "status": "ok",
                    "probe_id": "probe",
                    "probe_seq_full": sequence,
                    "rnafold_executable": contract["executable"],
                    "temperature_c": 37.0,
                    "energy_kcal_mol": energy,
                    "structure_dot_bracket": dot,
                    "stdout": stdout,
                },
            }

        self.assertEqual(validate_single(result(9.4999, "warn"), sequence, contract), "PASS")
        self.assertEqual(validate_single(result(9.5, "reject"), sequence, contract), "REJECT")

    def test_invalid_threshold_types_ranges_and_combinations(self):
        invalid = (
            (True, 8.0),
            (math.nan, 8.0),
            (3.0, math.inf),
            (-0.01, 8.0),
            (3.0, 0.0),
            (8.01, 8.0),
        )
        for alert, reference in invalid:
            with self.subTest(alert=alert, reference=reference), self.assertRaisesRegex(
                ValueError, "INVALID_STRUCTURE_QC_SETTING"
            ):
                normalize_r5_structure_qc_snapshot(snapshot(alert=alert, reference=reference))

    def test_context_snapshot_engine_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "context/snapshot engine mismatch"):
            effective_r5_structure_qc_settings(
                {
                    "full_probe_qc_engine": "none",
                    "design_defaults_snapshot": snapshot(),
                }
            )

    def test_preparation_request_freezes_normalized_defaults(self):
        request = PreparationRequest(
            targets=(),
            selector_state={},
            design_defaults={"scientific_selection_mode": R5_SELECTION_MODE, "scoring": {}},
            asset_db_path="",
            history_db_path="",
        )
        self.assertEqual(request.design_defaults["full_probe_qc_engine"], "viennarna")
        self.assertEqual(request.design_defaults["scoring"]["structure_alert_threshold"], 3.0)
        self.assertEqual(request.design_defaults["scoring"]["structure_score_reference"], 8.0)


if __name__ == "__main__":
    unittest.main()
