"""Canonical naming and legacy aliases without scientific reimplementation."""
from pathlib import Path
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch, Mock
from split_probe_designer.export.plate_export.cli import main, build_parser
from split_probe_designer.export.idt_plate.cli import main as legacy_main
from split_probe_designer.export.plate_order_integrity import verify_plate_export
import tests.test_rn02_plate_order_integrity as legacy_tests


class NamingTests(unittest.TestCase):
    def test_help_uses_approved_names(self):
        text=build_parser().format_help()
        self.assertNotIn('IDT',text)
        for name in ('Plate Export','Plate CSV','Export Manifest','Export Provenance','Export Integrity Verification'):
            self.assertIn(name,' '.join(text.split()))

    def test_canonical_and_legacy_cli_identical_sequences_and_manifests(self):
        self.assertIs(main,legacy_main)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);f=root/'input.fa'
            f.write_text('>GeneA|rank=1|candidate=C1|P1\naaCGTA\n>GeneA|rank=1|candidate=C1|P2\nTTggAC\n>GeneB|rank=2|candidate=C2|P1\nAGCTaa\n>GeneB|rank=2|candidate=C2|P2\nccTGAT\n')
            for fmt in ('csv','tsv','xlsx'):
                folders=[]
                for label,fn in [('canonical',main),('legacy',legacy_main)]:
                    p=root/(label+fmt);p.mkdir();folders.append(p)
                    with contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(fn([str(f),'--format',fmt,'--output',str(p/'plate_export')]),0)
                    self.assertNotIn('IDT',out.getvalue())
                    self.assertTrue(all('idt' not in x.name.lower() for x in p.iterdir()))
                    verify_plate_export(p/'plate_export.provenance.json')
                a,b=folders
                for p in a.iterdir():
                    if p.suffix in ('.csv','.tsv','.xlsx'):
                        self.assertEqual(p.read_bytes(),(b/p.name).read_bytes())
                # Provenance differs only by contained absolute native sidecar paths (same source here).
                self.assertEqual(json.loads((a/'plate_export.provenance.json').read_text()),
                                 json.loads((b/'plate_export.provenance.json').read_text()))
                for fn in (main,legacy_main):
                    with contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(fn(['--verify',str(a/'plate_export.provenance.json')]),0)
                    self.assertIn('Export Integrity Verification: VERIFIED',out.getvalue())
                bad=a/('plate_export_Plate_01.'+fmt if fmt!='xlsx' else 'plate_export.xlsx')
                bad.write_bytes(bad.read_bytes()+b'corruption')
                before={str(p):p.read_bytes() for p in a.rglob('*') if p.is_file()}
                for fn in (main,legacy_main):
                    with contextlib.redirect_stdout(io.StringIO()) as out,contextlib.redirect_stderr(io.StringIO()):
                        self.assertNotEqual(fn(['--verify',str(a/'plate_export.provenance.json')]),0)
                    self.assertNotIn('VERIFIED',out.getvalue())
                self.assertEqual(before,{str(p):p.read_bytes() for p in a.rglob('*') if p.is_file()})

    def test_gui_zero_export_uses_neutral_wording(self):
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        controller=Mock()
        controller._table.selectedRanges.return_value=[]
        controller._rows=[]
        controller.get_checked_candidate_ids.return_value=[]
        controller._resolve_export_rows.return_value=[]
        controller._verified_zero_no_export.return_value=True
        dialog=Mock();dialog.Accepted=1;dialog.exec_.return_value=1
        dialog.export_settings.return_value={'format':'FASTA'}
        with patch('split_probe_designer.ui.tabs.results_tab.ExportDialog',return_value=dialog),patch('split_probe_designer.ui.tabs.results_tab.QMessageBox.information') as info:
            ResultsTab._open_export_dialog(controller)
        text=info.call_args.args[2]
        self.assertIn('Plate Export',text);self.assertNotIn('IDT',text)

    def test_neutral_python_aliases_preserve_legacy_api(self):
        from split_probe_designer.export import idt_plate as old,plate_export as new
        self.assertIs(new.PlateExportContractError,old.IdtPlateContractError)
        self.assertIs(new.write_plate_delimited,old.write_idt_delimited)
        self.assertIs(new.write_plate_workbook,old.write_idt_workbook)
        self.assertIs(new.read_plate_workbook,old.read_idt_workbook)

    def test_verify_export_options_cannot_silently_mix_modes(self):
        for args in (['--verify','old.provenance.json','--output','new'],['--verify','old','input.fa'],[]):
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as e:main(args)
            self.assertEqual(e.exception.code,2)


class NeutralPlateIntegrityTests(legacy_tests.PlateOrderIntegrityTests):
    """Run ALL inherited27 RN02 cases again against new automatic sidecar name."""
    def setUp(self):
        super().setUp()
        # Disposable unit fixture only; keep the original legacy fixture suite intact.
        old=self.sidecar;old.unlink()
        for p in (self.ws/'.provenance-exports').glob('idt.provenance.*'):p.unlink()
        self.sidecar=self.ws/'plate_export.provenance.json'
        from split_probe_designer.provenance import record_export,file_identity
        record_export(self.sidecar,self.payload)
        self.inventory.write_text(json.dumps({'schema':'SPD_PLATE_ORDER_INVENTORY_V1','run_id':'run','exports':[{'path':str(self.sidecar),**file_identity(self.sidecar)}]}))
        self.status['artifacts']=[{'path':str(p),**file_identity(p)} for p in (self.sequence,self.manifest,self.sidecar)]

    def test_no_global_legacy_assurance(self):
        self.inventory.unlink();self.sidecar.unlink()
        for p in (self.ws/'.provenance-exports').glob('plate_export.provenance.*'):p.unlink()
        from split_probe_designer.export.plate_order_integrity import verify_run_exports
        self.assertEqual(verify_run_exports(self.root)['status'],'LEGACY_UNVERIFIABLE')

    def test_older_completion_requires_full_source_qualification(self):
        from split_probe_designer.headless import verify_completion
        self.status['package_sha256']='f'*64
        # Bare identical bytes do not admit an unknown or unqualified receipt source.
        with self.assertRaisesRegex(Exception,'qualified executed source'):verify_completion(self.status)
