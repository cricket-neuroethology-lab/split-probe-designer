import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from split_probe_designer.jobs.blast_loci import assess, settings
from split_probe_designer.jobs import design_run_stub as worker

QUERY = "A__L__LEN25"


def hit(start=1, end=25, strand="plus", **extra):
    return dict(target_id=QUERY, reference_name="chr1", start_1based=start,
                end_1based=end, strand=strand, query_start_1based=1, query_end_1based=25,
                percent_identity=100, alignment_length=25, mismatch_count=0, gapopen_count=0, **extra)


class LocusTests(unittest.TestCase):
    def test_defaults_zero_and_invalid(self):
        self.assertEqual(settings({})["max_qualifying_loci"], 1)
        self.assertEqual(settings(dict(perc_identity=0, qcov_hsp_perc=0, max_qualifying_loci=0)),
                         dict(perc_identity=0, qcov_hsp_perc=0, max_qualifying_loci=0))
        for value in (-1, 1.5, True):
            with self.assertRaises(ValueError):
                settings({"max_qualifying_loci": value})

    def test_counts_zero_one_two_three_and_dedup(self):
        for count in range(4):
            rows=[hit(1+i*50,25+i*50) for i in range(count)]
            for limit in range(4):
                result=assess(rows+rows, {QUERY:25}, {"max_qualifying_loci":limit})[QUERY]
                self.assertEqual(result["qualifying_genomic_locus_count"],count)
                self.assertEqual(result["decision"],"PASS" if count<=limit else "REJECT")

    def test_strand_coordinates_and_overlap(self):
        result=assess([hit(),hit(25,1,"minus")],{QUERY:25},{})[QUERY]
        self.assertEqual(result["decision"],"REJECT")
        self.assertIn(["chr1",1,25,"minus"],result["loci"])
        rows=[hit(),hit(2,26)]
        conservative=assess(rows,{QUERY:25},{})[QUERY]
        self.assertEqual(conservative["decision"],"REJECT")
        self.assertEqual(conservative["reason"],"overlapping_nonidentical_loci_conservative_reject")
        self.assertEqual(assess(rows,{QUERY:25},{"max_qualifying_loci":2})[QUERY]["decision"],"PASS")
        self.assertEqual(assess(rows+[hit(100,124)],{QUERY:25},{})[QUERY]["decision"],"REJECT")

    def test_query_coverage_and_indels(self):
        row=hit(); row.update(percent_identity=96, alignment_length=26, gapopen_count=1)
        self.assertEqual(assess([row],{QUERY:25},{"perc_identity":96})[QUERY]["qualifying_hsp_count"],1)
        self.assertEqual(assess([row],{QUERY:25},{"perc_identity":96.1})[QUERY]["qualifying_hsp_count"],0)
        row.update(percent_identity=100, query_end_1based=20)
        self.assertEqual(assess([row],{QUERY:25},{"qcov_hsp_perc":80})[QUERY]["qualifying_hsp_count"],1)
        self.assertEqual(assess([row],{QUERY:25},{"qcov_hsp_perc":80.1})[QUERY]["qualifying_hsp_count"],0)
        row["query_end_1based"]=26
        with self.assertRaises(ValueError): assess([row],{QUERY:25},{})
        with self.assertRaises(ValueError): assess([hit()],{}, {})

    def test_reporting_cap_cannot_silently_pass(self):
        rows=[hit(),dict(hit(),reference_name="chr2")]
        with patch("split_probe_designer.jobs.blast_loci.SUBJECT_REPORT_LIMIT",2):
            self.assertEqual(assess(rows,{QUERY:25},{})[QUERY]["decision"],"REJECT")
            self.assertEqual(assess(rows,{QUERY:25},{"max_qualifying_loci":2})[QUERY]["decision"],"INDETERMINATE")

    def test_no_unsafe_safe_max_inference(self):
        child=dict(candidate_id="C",anchor_id="A",target_id="T",left_len_nt=25,right_len_nt=25,pass_pair=1,pass_cheap=1)
        halves=[dict(half_group_id="A__"+side,safe_max_len_nt=27,shortest_hit_count=0,longest_hit_count=0,
                     length_decisions={25:{"decision":"REJECT"}}) for side in ("L","R")]
        rows=worker._build_candidate_eval_rows(child_rows=[child],tile_screen_rows=[dict(anchor_id="A",tile_hit_count=1,tile_pass=1)],half_screen_rows=halves)
        self.assertEqual(rows[0]["blast_screen_pass"],0)
        child.update(pass_pair=0,left_len_nt=24,right_len_nt=24)
        rows=worker._build_candidate_eval_rows(child_rows=[child],tile_screen_rows=[dict(anchor_id="A",tile_hit_count=1,tile_pass=1)],half_screen_rows=halves)
        self.assertEqual(rows[0]["blast_screen_pass"],0)
        child["pass_pair"]=1
        with self.assertRaises(ValueError):
            worker._build_candidate_eval_rows(child_rows=[child],tile_screen_rows=[dict(anchor_id="A",tile_hit_count=1,tile_pass=1)],half_screen_rows=halves)


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])

    def test_gui_snapshot_zero_default_and_roundtrip(self):
        from PyQt5.QtCore import QTimer
        from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
        from split_probe_designer.db.asset_db import create_design_parameter_preset, get_design_parameter_preset
        with TemporaryDirectory() as directory:
            db=Path(directory)/"assets.sqlite3"
            dialog=DesignParametersDialog(db_path=db)
            self.assertFalse(hasattr(dialog,"max_hsps"))
            dialog._apply_sections({"search":{"max_hsps":99}})
            self.assertEqual(dialog.max_qualifying_loci.value(),1)
            tab=RunSetupTab.__new__(RunSetupTab)
            self.assertEqual(tab._merge_search_defaults_from_search_section({}, {})["blast_short"]["max_qualifying_loci"],1)
            # R2 new-run GUI minimum is one; the historical assessor still reads zero.
            dialog.max_qualifying_loci.setValue(0)
            self.assertEqual(dialog.max_qualifying_loci.value(),1)
            for value in (1,2,3):
                dialog.max_qualifying_loci.setValue(value)
                dialog.percent_identity.setValue(0)
                dialog.query_coverage.setValue(0)
                sections=dialog._collect_sections()
                merged=tab._merge_search_defaults_from_search_section({},sections["search"])["blast_short"]
                self.assertEqual(settings(merged),dict(perc_identity=0,qcov_hsp_perc=0,max_qualifying_loci=value))
                create_design_parameter_preset(db,preset_id="f5_"+str(value),preset_name="F5",**sections)
                loaded=get_design_parameter_preset(db,"f5_"+str(value))
                self.assertIsNotNone(loaded)
                self.assertNotIn("max_hsps",loaded["search"])
                self.assertEqual(loaded["search"]["max_qualifying_loci"],value)
            legacy={"search_defaults":{"blast_short":{"max_hsps":7,"perc_identity":0}},"search":{"max_hsps":7}}
            snapshot=tab._build_run_ready_design_defaults_snapshot(legacy_defaults=legacy,working_payload=None)
            self.assertNotIn("max_hsps",snapshot["search_defaults"]["blast_short"])
            self.assertNotIn("max_hsps",snapshot["search"])
            self.assertEqual(legacy["search"]["max_hsps"],7)
            self.assertEqual(snapshot["search_defaults"]["blast_short"]["perc_identity"],0)
            dialog.show()
            QTimer.singleShot(20,dialog.close)
            QTimer.singleShot(40,self.app.quit)
            self.app.exec_()


if __name__ == "__main__": unittest.main()
