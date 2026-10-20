from __future__ import annotations
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication, QMessageBox
from split_probe_designer.application.chemistry_control import (
    normalize_gui_chemistry, chemistry_errors, chemistry_summary, ORIGIN_KEY, ORIGIN_SCHEMA,
)
from split_probe_designer.application.preparation import PreparationRequest
from split_probe_designer.db.asset_db import get_design_run_defaults, get_default_design_parameter_sections, create_design_parameter_preset, get_design_parameter_preset
from split_probe_designer.jobs.scientific_identity import chemistry
from split_probe_designer.jobs.design_run_stub import _primer3_cfg_from_run_context, _build_primer3_check_record
from split_probe_designer.scientific_contracts import PRIMER3_CHEMISTRY
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

class GuiFixedChemistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "assets.sqlite3"
        self.state_patch = patch("split_probe_designer.utils.design_parameters_state.get_app_base_dir", return_value=self.root / "app-data")
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.defaults = get_design_run_defaults(self.db)
        self.sections = get_default_design_parameter_sections()

    @property
    def profile(self):
        return self.root / "app-data/state/design_parameters_working.json"

    def payload(self, missing=False):
        result = {"preset_id":"default","full_probe_qc_engine":"viennarna"}
        for key in ("sweep","search","primer3","scoring"):
            result[key] = copy.deepcopy(self.sections[key])
        if missing:
            for key in PRIMER3_CHEMISTRY:
                result["primer3"].pop(key, None)
        return result

    def save_profile(self, payload):
        self.profile.parent.mkdir(parents=True, exist_ok=True)
        self.profile.write_text(json.dumps(payload))
        return self.profile.read_bytes()

    def dialog(self):
        d = DesignParametersDialog(db_path=self.db,preset_id="default")
        self.addCleanup(d.close)
        return d

    def snapshot(self, payload):
        return RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(legacy_defaults=self.defaults,working_payload=payload)

    def test_fresh_standard_visible_and_read_only(self):
        d = self.dialog()
        self.assertFalse(self.profile.exists())
        self.assertIn("Standard chemistry",d.chemistry_status_label.text())
        for key,value in PRIMER3_CHEMISTRY.items():
            self.assertTrue(d.chemistry_fields[key].isReadOnly())
            expected = "SantaLucia (1)" if key in {"tm_formula", "salt_corrections"} else str(value)
            self.assertEqual(d.chemistry_fields[key].text(), expected)
        self.assertFalse(hasattr(d,"advanced_chemistry_checkbox"))
        self.assertEqual({k:d._collect_sections()["primer3"][k] for k in PRIMER3_CHEMISTRY},PRIMER3_CHEMISTRY)

    def test_legacy_open_has_no_disk_mutation_and_marks_defaults(self):
        before=self.save_profile(self.payload(missing=True));d=self.dialog()
        self.assertEqual(self.profile.read_bytes(),before)
        p=d._collect_sections()["primer3"]
        self.assertEqual(p[ORIGIN_KEY]["schema"],ORIGIN_SCHEMA)
        self.assertEqual(set(p[ORIGIN_KEY]["defaulted_fields"]),set(PRIMER3_CHEMISTRY))
        self.assertIn("supplied in memory",d.chemistry_status_label.text())
        chemistry(p)

    def test_explicit_apply_saves_effective_origin_and_reload_preserves(self):
        before=self.save_profile(self.payload(missing=True));d=self.dialog()
        d._apply_and_close()
        self.assertEqual(d.result(),d.Accepted)
        self.assertNotEqual(self.profile.read_bytes(),before)
        saved=json.loads(self.profile.read_text())["primer3"]
        self.assertEqual(saved[ORIGIN_KEY]["effective_values"],PRIMER3_CHEMISTRY)
        r=self.dialog()
        self.assertEqual(r._collect_sections()["primer3"][ORIGIN_KEY],saved[ORIGIN_KEY])

    def test_full_custom_preserved_read_only_and_apply_refused(self):
        payload=self.payload();payload["primer3"]["salt_monovalent_mM"]=75.125
        before=self.save_profile(payload);d=self.dialog()
        self.assertEqual(d.chemistry_fields["salt_monovalent_mM"].text(),"75.125")
        self.assertEqual(d._collect_sections()["primer3"]["salt_monovalent_mM"],75.125)
        self.assertIn("Saved custom",d.chemistry_status_label.text())
        with patch.object(QMessageBox,"warning") as warning:
            d._apply_and_close()
        warning.assert_called_once();self.assertEqual(self.profile.read_bytes(),before)

    def test_partial_custom_does_not_gain_silent_defaults(self):
        payload=self.payload(missing=True);payload["primer3"]["salt_monovalent_mM"]=75.0
        before=copy.deepcopy(payload);s=self.snapshot(payload)
        self.assertNotIn("dna_concentration_nM",s["primer3"])
        self.assertEqual(s["primer3"]["salt_monovalent_mM"],75.0)
        self.assertEqual(payload,before)
        self.assertTrue(chemistry_errors(s["primer3"]))

    def test_partial_standard_only_missing_fields_inserted(self):
        raw={"salt_monovalent_mM":50,"tm_pref":63.123456789}
        s=normalize_gui_chemistry(raw)
        self.assertEqual(type(s["salt_monovalent_mM"]),int)
        self.assertEqual(s["tm_pref"],raw["tm_pref"])
        self.assertNotIn("salt_monovalent_mM",s[ORIGIN_KEY]["defaulted_fields"])
        self.assertEqual(len(s[ORIGIN_KEY]["defaulted_fields"]),5)
        self.assertEqual(raw,{"salt_monovalent_mM":50,"tm_pref":63.123456789})

    def test_malformed_and_method_values_remain_invalid(self):
        for key,value in [("salt_monovalent_mM",True),("salt_monovalent_mM",float("nan")),("dntp_mM",-1),("dna_concentration_nM","50"),("salt_divalent_mM",float("inf")),("tm_formula",1.0),("salt_corrections",2)]:
            with self.subTest(key=key,value=value):
                raw=dict(PRIMER3_CHEMISTRY);raw[key]=value;s=normalize_gui_chemistry(raw)
                self.assertTrue(chemistry_errors(s))
                with self.assertRaises(Exception):chemistry({**self.sections["primer3"],**s})

    def test_n06_runsetup_fills_in_memory_without_dialog_or_save(self):
        payload=self.payload(missing=True);before=self.save_profile(payload)
        s=self.snapshot(json.loads(self.profile.read_text()))
        chemistry(s["primer3"])
        self.assertEqual(s["primer3"][ORIGIN_KEY]["source"],"legacy_defaults_inserted")
        self.assertEqual(self.profile.read_bytes(),before)

    def test_n05_other_saved_conditions_are_not_reset(self):
        payload=self.payload(missing=True)
        payload["primer3"].update(tm_min=58.0,tm_pref=62.0,tm_max=68.0,gc_min=35.0)
        payload["search"]["percent_identity"]=65.0
        payload["sweep"].update(half_len_min=19,half_len_max=26)
        s=self.snapshot(payload)
        for k in ("tm_min","tm_pref","tm_max","gc_min"):
            self.assertEqual(s["primer3"][k],payload["primer3"][k])
        self.assertEqual(s["search"]["percent_identity"],65.0)
        self.assertEqual(s["candidate_generation"]["half_len_min_nt"],19)

    def test_gui_request_worker_primer3_values_and_tm_independent(self):
        d=self.dialog();triplet=(60.123456789,63.456789123,67.789123456)
        for key,value in zip(("tm_min","tm_pref","tm_max"),triplet):getattr(d,key).lineEdit().setText(repr(value))
        payload=d._working_snapshot_payload();s=self.snapshot(payload)
        req=PreparationRequest(targets=(),selector_state={},design_defaults=s,asset_db_path=str(self.db),history_db_path=str(self.root/"history.sqlite3"))
        cfg=_primer3_cfg_from_run_context({"design_defaults_snapshot":req.design_defaults})
        tags=_build_primer3_check_record("C1","ACGTACGTACGTACGTACGTA","TGCATGCATGCATGCATGCAT",cfg)
        mapping={"salt_monovalent_mM":"PRIMER_SALT_MONOVALENT","salt_divalent_mM":"PRIMER_SALT_DIVALENT","dntp_mM":"PRIMER_DNTP_CONC","dna_concentration_nM":"PRIMER_DNA_CONC","tm_formula":"PRIMER_TM_FORMULA","salt_corrections":"PRIMER_SALT_CORRECTIONS"}
        for key,tag in mapping.items():self.assertEqual(tags[tag],str(req.design_defaults["primer3"][key]))
        self.assertEqual(tuple(cfg[k] for k in ("tm_min","tm_pref","tm_max")),triplet)
        self.assertEqual(req.design_defaults["primer3"][ORIGIN_KEY]["effective_values"],PRIMER3_CHEMISTRY)

    def test_original_cli_missing_and_custom_still_refused(self):
        p=self.payload(missing=True)["primer3"]
        with self.assertRaises(Exception):chemistry(p)
        p=dict(self.sections["primer3"]);p["salt_monovalent_mM"]=75.0
        with self.assertRaises(Exception):chemistry(p)

    def test_custom_update_and_save_as_do_not_overwrite_preset(self):
        custom=dict(self.sections["primer3"]);custom["dna_concentration_nM"]=100.0
        pid=create_design_parameter_preset(self.db,preset_name="Explicit custom",primer3=custom)
        with patch("split_probe_designer.ui.dialogs.design_parameters_dialog.load_design_parameters_working_json",return_value={}):
            d=DesignParametersDialog(db_path=self.db,preset_id=pid)
        self.addCleanup(d.close)
        with patch.object(QMessageBox,"warning") as warning:
            d._update_current_preset();d._save_as_new_preset()
        self.assertEqual(warning.call_count,2)
        self.assertEqual(get_design_parameter_preset(self.db,pid)["primer3"]["dna_concentration_nM"],100.0)

    def test_explicit_load_standard_replaces_custom_only_in_editor(self):
        payload=self.payload();payload["primer3"]["salt_monovalent_mM"]=75.0
        before=self.save_profile(payload);d=self.dialog();d.load_button.click()
        self.assertFalse(chemistry_errors(d._collect_sections()["primer3"]))
        self.assertEqual(self.profile.read_bytes(),before)

    def test_collected_origin_does_not_alias_editor(self):
        d=self.dialog();p=d._collect_sections()["primer3"];p[ORIGIN_KEY]["effective_values"]["salt_monovalent_mM"]=999
        self.assertEqual(d._collect_sections()["primer3"][ORIGIN_KEY]["effective_values"]["salt_monovalent_mM"],50.0)

if __name__ == "__main__":unittest.main()
