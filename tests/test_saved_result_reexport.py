"""Independent new-save boundary; publication fixture mocks science only here.
Real retained QA31 science/Qt/installed checks are recorded separately.
"""
import json,unittest,hashlib,os
from unittest.mock import patch
from pathlib import Path
from tests import test_h1_fix1_publication as fixture
TEXT,SETTINGS=fixture.TEXT,fixture.SETTINGS
from split_probe_designer.export import _publication as p
from split_probe_designer import provenance as v

class IndependentSavedExportTests(fixture.PublicationTests):
    def independent(self,destination=None):
        return p._publish(self.root,destination or self.parent/'new.fa',['C'],SETTINGS,TEXT,self.register,independent=True)
    def test_R01_fresh_independent_export(self):
        side=self.independent();self.assertEqual(v.export_source_identity(self.parent/'new.fa')['run_id'],'RUN')
    def test_R02_saved_run_new_export(self):
        self.publish();side=self.independent();self.assertTrue(side.is_file())
    def test_R03_previous_exists_new_export(self):
        self.publish();before=self.dest.read_bytes();self.independent();self.assertEqual(self.dest.read_bytes(),before)
    def test_R04_previous_moved_new_export(self):
        self.publish();self.dest.rename(self.parent/'moved.fa');self.independent();self.assertFalse(self.dest.exists())
    def test_R05_previous_deleted_new_export(self):
        self.publish();self.dest.unlink();self.independent();self.assertFalse(self.dest.exists())
    def test_R06_previous_receipt_missing_new_export(self):
        self.publish();self.dest.with_suffix('.fa.provenance.json').unlink();self.independent()
    def test_R07_previous_corrupted_new_independent_export(self):
        self.publish();self.dest.write_text('broken');self.independent();self.assertEqual(self.dest.read_text(),'broken')
    def test_R08_invalid_science_refuses_no_output(self):
        with patch.object(v,'_verify_run_science',side_effect=v.ProvenanceError('corrupt science')):
            with self.assertRaises(v.ProvenanceError):self.independent()
        self.assertFalse((self.parent/'new.fa').exists())
    def test_R10_destination_collision_refuses(self):
        destination=self.parent/'new.fa';destination.write_text('KEEP')
        with self.assertRaises(v.ProvenanceError):self.independent()
        self.assertEqual(destination.read_text(),'KEEP')
    def test_R11_sidecar_collision_no_partial_output(self):
        destination=self.parent/'new.fa';side=destination.with_suffix('.fa.provenance.json');side.write_text('KEEP')
        with self.assertRaises(v.ProvenanceError):self.independent()
        self.assertFalse(destination.exists());self.assertEqual(side.read_text(),'KEEP')
    def test_R16_strict_still_rejects_missing_historical_export(self):
        self.publish();self.dest.unlink();self.independent()
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)
        self.assertEqual(v.export_source_identity(self.parent/'new.fa')['run_id'],'RUN')
    def test_R18_historical_receipt_bytes_unchanged(self):
        self.publish();paths=list((self.root/p._FOLDER).glob('*'))+[self.dest.with_suffix('.fa.provenance.json'),p._marker(self.dest)]
        before={x:x.read_bytes() for x in paths if x.is_file()};self.dest.unlink();self.independent()
        self.assertTrue(all(x.read_bytes()==b for x,b in before.items()))
    def test_new_scope_cannot_be_changed_in_sidecar(self):
        self.independent();side=self.parent/'new.fa.provenance.json';j=json.loads(side.read_text());j.pop('verification_scope');side.write_text(json.dumps(j))
        with self.assertRaises(v.ProvenanceError):v.export_source_identity(self.parent/'new.fa')
    def test_independent_pending_transaction_is_not_false_success(self):
        with patch.object(p,'_fault',side_effect=lambda s: (_ for _ in ()).throw(RuntimeError('interrupted')) if s=='after_final_publication' else None):
            with self.assertRaises(RuntimeError):self.independent()
        with self.assertRaises(v.ProvenanceError):v.export_source_identity(self.parent/'new.fa')
        with self.assertRaises(v.ProvenanceError):v.verify_run(self.root)

    def test_all_interrupted_independent_stages_never_legacy_recover(self):
        stages=('during_temporary_write','before_final_publication','after_final_publication',
                'before_db_registration','before_final_verification','after_commit_receipt_before_journal')
        for stage in stages:
            with self.subTest(stage=stage):
                case=fixture.PublicationTests('test_happy_repeat_no_duplicate');case.setUp()
                try:
                    destination=case.parent/'interrupted.fa'
                    def fresh(dest):return p._publish(case.root,dest,['C'],SETTINGS,TEXT,case.register,independent=True)
                    with patch.object(p,'_fault',side_effect=lambda current: (_ for _ in ()).throw(RuntimeError('interrupted')) if current==stage else None):
                        with self.assertRaises(RuntimeError):fresh(destination)
                    before={x:x.read_bytes() for x in case.parent.rglob('*') if x.is_file()}
                    with self.assertRaisesRegex(v.ProvenanceError,'automatic legacy recovery is not authorized'):
                        p._recover(case.root,case.register)
                    self.assertEqual(before,{x:x.read_bytes() for x in case.parent.rglob('*') if x.is_file()})
                    with self.assertRaises(v.ProvenanceError):v.export_source_identity(destination)
                    fresh(case.parent/'new_name.fa')
                finally:case.doCleanups()

class QtSaveFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def test_R09_cancel_does_not_recover_or_write(self):
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        from split_probe_designer.ui.tabs import results_tab as module
        tab=ResultsTab();self.addCleanup(tab.close)
        row=dict(candidate_id='C',target_name='Name',p1_display_full='ACGT',p2_display_full='TGCA');tab._rows=[row]
        with patch.object(module,'ExportDialog') as dialog,patch.object(module.QFileDialog,'getSaveFileName',return_value=('','')) as save,patch.object(tab,'_recover_fasta_export_publications',side_effect=AssertionError('historical recovery must not run')),patch.object(tab,'_build_fasta_export_text') as build:
            from PyQt6.QtWidgets import QDialog
            dialog.return_value.exec.return_value=QDialog.DialogCode.Accepted
            dialog.return_value.export_settings.return_value=dict(SETTINGS,format='FASTA')
            tab._open_export_dialog();save.assert_called_once();build.assert_not_called()
    def test_R14_R15_uses_shared_Qt_save_dialog_defaults(self):
        import inspect
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        source=inspect.getsource(ResultsTab._open_export_dialog)
        self.assertEqual(source.count('QFileDialog.getSaveFileName('),2)
        self.assertNotIn('DontUseNativeDialog',source)
        self.assertNotIn('_recover_fasta_export_publications()',source)
    def test_R13_svg_atomic_no_clobber(self):
        import tempfile
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        tab=ResultsTab();self.addCleanup(tab.close);tab._target_sequence_map={}
        with tempfile.TemporaryDirectory() as d:
            destination=Path(d)/'panel.svg'
            tab._export_rows_to_stacked_svg([{}],{},destination)
            import xml.etree.ElementTree as ET
            self.assertEqual(ET.parse(destination).getroot().tag,'{http://www.w3.org/2000/svg}svg')
            before=destination.read_bytes()
            with self.assertRaises(FileExistsError):tab._export_rows_to_stacked_svg([{}],{},destination)
            self.assertEqual(destination.read_bytes(),before)
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()),['panel.svg','panel.svg.provenance.json'])
            side=json.loads(destination.with_suffix('.svg.provenance.json').read_text())
            self.assertEqual(side['export_sha256'],hashlib.sha256(before).hexdigest())

    def test_svg_sidecar_collision_rolls_back_new_svg(self):
        import tempfile
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        tab=ResultsTab();self.addCleanup(tab.close);tab._target_sequence_map={}
        with tempfile.TemporaryDirectory() as d:
            destination=Path(d)/'panel.svg';side=destination.with_suffix('.svg.provenance.json');side.write_text('KEEP')
            with self.assertRaises(FileExistsError):tab._export_rows_to_stacked_svg([{}],{},destination)
            self.assertFalse(destination.exists());self.assertEqual(side.read_text(),'KEEP')
