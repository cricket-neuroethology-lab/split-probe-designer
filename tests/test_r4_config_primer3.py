import copy
from pathlib import Path
import shutil
import tempfile
import unittest

from split_probe_designer.db import asset_db
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.scientific_contracts import PRIMER3_CHEMISTRY, SCORING_WEIGHTS
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab


class R4ConfigAndPrimer3Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        db_path = Path(self.temp.name) / "asset.db"
        asset_db.initialize_asset_db(db_path)
        self.snapshot = RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(
            legacy_defaults=asset_db.get_design_run_defaults(db_path),
            working_payload=None,
        )

    def context(self):
        return {
            "full_probe_qc_engine": self.snapshot["full_probe_qc_engine"],
            "target_annotations": [],
            "design_defaults_snapshot": copy.deepcopy(self.snapshot),
        }

    def test_structure_only_is_rejected_but_each_selection_component_is_valid(self):
        context = self.context()
        context["design_defaults_snapshot"]["scoring"].update(dict.fromkeys(SCORING_WEIGHTS, 0))
        context["design_defaults_snapshot"]["scoring"]["structure_quality_weight"] = 1
        with self.assertRaisesRegex(ValueError, "structure-only"):
            worker._validate_run_context_preflight(context)
        for key in SCORING_WEIGHTS[:3]:
            valid = self.context()
            valid["design_defaults_snapshot"]["scoring"].update(dict.fromkeys(SCORING_WEIGHTS, 0))
            valid["design_defaults_snapshot"]["scoring"][key] = 1
            worker._validate_run_context_preflight(valid)

    def test_fixed_chemistry_is_persisted_and_emitted_with_exact_tags(self):
        context = self.context()
        worker._validate_run_context_preflight(context)
        cfg = worker._primer3_cfg_from_run_context(context)
        for key, expected in PRIMER3_CHEMISTRY.items():
            self.assertEqual(cfg[key], expected)
        record = worker._build_primer3_check_record("C1", "A" * 23, "C" * 23, cfg)
        self.assertEqual(record["PRIMER_SALT_MONOVALENT"], "50.0")
        self.assertEqual(record["PRIMER_SALT_DIVALENT"], "1.5")
        self.assertEqual(record["PRIMER_DNTP_CONC"], "0.6")
        self.assertEqual(record["PRIMER_DNA_CONC"], "50.0")
        self.assertEqual(record["PRIMER_TM_FORMULA"], "1")
        self.assertEqual(record["PRIMER_SALT_CORRECTIONS"], "1")

    def test_explicit_chemistry_override_is_rejected(self):
        for key in PRIMER3_CHEMISTRY:
            context = self.context()
            context["design_defaults_snapshot"]["primer3"][key] = 2
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                worker._validate_run_context_preflight(context)

    def test_primer3_261_implicit_and_explicit_chemistry_match(self):
        executable = shutil.which("primer3_core")
        if not executable:
            candidate = Path("/opt/anaconda3/envs/split-probe-designer/bin/primer3_core")
            executable = str(candidate) if candidate.is_file() else ""
        if not executable:
            self.skipTest("primer3_core is not available")
        cases = [
            ("A" * 23, "C" * 23),
            ("ACGTGCGTACGTGCGTACGTGCG", "CGTACGCACGTACGCACGTACGC"),
        ]
        chemistry_tags = (
            "PRIMER_SALT_MONOVALENT", "PRIMER_SALT_DIVALENT", "PRIMER_DNTP_CONC",
            "PRIMER_DNA_CONC", "PRIMER_TM_FORMULA", "PRIMER_SALT_CORRECTIONS",
        )
        for index, (left, right) in enumerate(cases):
            explicit = worker._build_primer3_check_record(
                str(index), left, right, PRIMER3_CHEMISTRY,
            )
            implicit = dict(explicit)
            for tag in chemistry_tags:
                implicit.pop(tag)
            implicit_result = worker._run_primer3_boulder_records(
                primer3_executable=executable, records=[implicit],
            )[str(index)]
            explicit_result = worker._run_primer3_boulder_records(
                primer3_executable=executable, records=[explicit],
            )[str(index)]
            self.assertEqual(
                (explicit_result.get("PRIMER_LEFT_0_TM"), explicit_result.get("PRIMER_RIGHT_0_TM")),
                (implicit_result.get("PRIMER_LEFT_0_TM"), implicit_result.get("PRIMER_RIGHT_0_TM")),
            )

    def test_annotation_types_links_and_bounds_are_strict(self):
        valid = self.context()
        valid["target_annotations"] = [{
            "target_id": "T1", "start_1based": 1, "end_1based": 10,
            "exclude_design": False,
        }]
        worker._validate_run_context_preflight(valid, target_lengths={"T1": 10})
        cases = [
            {"target_id": "T1", "start_1based": 1, "end_1based": 10, "exclude_design": 0},
            {"target_id": "T1", "start_1based": True, "end_1based": 10, "exclude_design": False},
            {"target_id": "T1", "start_1based": 10, "end_1based": 9, "exclude_design": False},
            {"target_id": "UNKNOWN", "start_1based": 1, "end_1based": 2, "exclude_design": False},
            {"target_id": "T1", "start_1based": 1, "end_1based": 11, "exclude_design": False},
        ]
        for row in cases:
            context = self.context()
            context["target_annotations"] = [row]
            with self.subTest(row=row), self.assertRaises(ValueError):
                worker._validate_run_context_preflight(context, target_lengths={"T1": 10})

    def test_unknown_structure_engine_is_rejected(self):
        context = self.context()
        context["full_probe_qc_engine"] = "mystery"
        with self.assertRaisesRegex(ValueError, "Unsupported full_probe_qc_engine"):
            worker._validate_run_context_preflight(context)
        with self.assertRaisesRegex(ValueError, "unsupported full-probe QC engine"):
            worker._resolve_requested_full_probe_qc_engines(context)


if __name__ == "__main__":
    unittest.main()
