"""Independent disposable mutations of the public plate-export boundary."""
from pathlib import Path
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch, Mock

from split_probe_designer.provenance import record_export, file_identity, export_source_identity, verify_run
from split_probe_designer.export.plate_order_integrity import (verify_plate_export, verify_run_exports, PlateOrderIntegrityError, INVENTORY, SCHEMA)
from split_probe_designer.headless import verify_completion, main as cli_main, STATUS_SCHEMA
from split_probe_designer.source_identity import package_source_digest


class PlateOrderIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='spd_rn02_')
        self.addCleanup(self.temp.cleanup)
        self.ws = Path(self.temp.name)
        self.root = self.ws/'run'; self.root.mkdir()
        self.native = self.ws/'native.fa'; self.native.write_text('>gene|candidate=C1|P1\nACGT\n>gene|candidate=C1|P2\nTGCA\n')
        record_export(self.ws/'native.fa.provenance.json', {'export_sha256':file_identity(self.native)['sha256'],'run_id':'run','source_candidate_ids':['C1']})
        self.sequence = self.ws/'sequences.data'; self.sequence.write_text('Well Position,Name,Sequence\nA1,one,ACGT\n')
        self.manifest = self.ws/'assignments.data'; self.manifest.write_text('Plate,Well,Name,Sequence\nPlate_01,A1,one,ACGT\n')
        self.sidecar = self.ws/'idt.provenance.json'
        self.payload = {'schema':'F6_IDT_EXPORT_V1','format':'csv','sources':[export_source_identity(self.native)],'artifacts':[{'path':p.name,**file_identity(p)} for p in [self.sequence,self.manifest]],'transform_contract':'existing_idt_plate_assignment_unchanged'}
        record_export(self.sidecar,self.payload)
        self.context = self.root/'run_context.json';self.context.write_text(json.dumps({'run_id':'run','design_defaults_snapshot':{}}))
        self.inventory = self.root/INVENTORY;self.inventory.write_text(json.dumps({'schema':SCHEMA,'run_id':'run','exports':[{'path':str(self.sidecar),**file_identity(self.sidecar)}]}))
        self.status = {'schema':STATUS_SCHEMA,'status':'COMPLETE_VERIFIED','worker_exit':0,'run_root':str(self.root),'workspace':str(self.ws),'attempt_id':'run','context_sha256':file_identity(self.context)['sha256'],'effective_settings':{},'package_sha256':package_source_digest()['sha256'],'selected_count':1,'artifacts':[{'path':str(p),**file_identity(p)} for p in [self.sequence,self.manifest,self.sidecar]]}
        self.science = patch('split_probe_designer.provenance._verify_run_science',return_value={'status':'VERIFIED','run_id':'run','run_status':'completed','scientific_database':'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1'})
        self.science.start();self.addCleanup(self.science.stop)
        self.service=patch('split_probe_designer.headless.NativeExportService.for_run',return_value=Mock(selected_rows=lambda:[{'candidate_id':'C1'}]));self.service.start();self.addCleanup(self.service.stop)

    def snapshot(self):
        return {str(p.relative_to(self.ws)):(p.read_bytes(),p.stat().st_mtime_ns) for p in self.ws.rglob('*') if p.is_file()}

    def refused_unchanged(self, path=None, classification=None):
        before=self.snapshot()
        with self.assertRaises(PlateOrderIntegrityError) as caught:verify_run(self.root)
        self.assertEqual(before,self.snapshot())
        if path:self.assertIn(str(path),str(caught.exception))
        if classification:self.assertEqual(caught.exception.classification,classification)
        with self.assertRaises(Exception):verify_completion(self.status)
        self.assertEqual(before,self.snapshot())

    def rewrite_payload(self, mutate):
        value=json.loads(self.sidecar.read_text());value.pop('revision');mutate(value);record_export(self.sidecar,value)
        # Explicitly reseal only the disposable test inventory so deeper semantic
        # rejection is exercised instead of stopping at the sidecar byte hash.
        self.inventory.write_text(json.dumps({'schema':SCHEMA,'run_id':'run','exports':[{'path':str(self.sidecar),**file_identity(self.sidecar)}]}))

    def test_R01_valid(self):
        self.assertEqual(verify_run(self.root)['plate_order_exports']['status'],'VERIFIED_REGISTERED');verify_completion(self.status)

    def test_R02_sequence_corruption(self):
        self.sequence.write_text(self.sequence.read_text().replace('ACGT','AAAA'));self.refused_unchanged(self.sequence,'CORRUPTED')

    def test_R03_manifest_corruption(self):
        self.manifest.write_bytes(self.manifest.read_bytes()+b'corruption');self.refused_unchanged(self.manifest,'CORRUPTED')

    def test_R04_provenance_corruption(self):
        self.sidecar.write_text('{"corrupted":true}');self.refused_unchanged(self.sidecar,'CORRUPTED')

    def test_R05_missing_sequence(self):
        self.sequence.unlink();self.refused_unchanged(self.sequence,'MISSING')

    def test_R06_missing_manifest(self):
        self.manifest.unlink();self.refused_unchanged(self.manifest,'MISSING')

    def test_R07_missing_provenance(self):
        self.sidecar.unlink();self.refused_unchanged(self.sidecar,'MISSING')

    def test_R08_nonexistent_manifest_artifact(self):
        self.rewrite_payload(lambda v:v['artifacts'][1].update(path='absent.payload'));self.refused_unchanged(self.ws/'absent.payload','MISSING')

    def test_R09_wrong_recorded_hash(self):
        self.rewrite_payload(lambda v:v['artifacts'][1].update(sha256='0'*64));self.refused_unchanged(self.manifest,'CORRUPTED')

    def test_R10_inconsistent_source(self):
        self.rewrite_payload(lambda v:v['sources'][0].update(sha256='0'*64));self.refused_unchanged(self.native,'CORRUPTED')

    def test_R11_success_read_only(self):
        before=self.snapshot();verify_run(self.root);verify_completion(self.status);self.assertEqual(before,self.snapshot())

    def test_R12_failure_read_only(self):
        self.sequence.write_text('damaged');self.refused_unchanged()

    def test_R13_shared_entry_points(self):
        for p in [self.sequence,self.manifest,self.sidecar]:
            original=p.read_bytes()
            try:p.write_bytes(b'changed');self.refused_unchanged()
            finally:p.write_bytes(original)

    def test_R14_cli_failure_exit(self):
        receipt=self.ws/'receipt.json';receipt.write_text(json.dumps(self.status));self.manifest.write_text('changed');before=self.snapshot()
        stream=io.StringIO()
        with contextlib.redirect_stdout(stream):code=cli_main(['--verify-status',str(receipt)])
        self.assertEqual(code,13);self.assertIn('refused_receipt',stream.getvalue());self.assertNotIn('verified_receipt',stream.getvalue());self.assertIn(str(self.manifest),stream.getvalue());self.assertEqual(before,self.snapshot())

    def test_R16_valid_legacy_discovery(self):
        self.inventory.unlink();before=self.snapshot();self.assertEqual(verify_run_exports(self.root)['status'],'VERIFIED_LEGACY_DISCOVERED');self.assertEqual(before,self.snapshot())

    def test_legacy_missing_sidecar_detected_from_revision(self):
        self.inventory.unlink();self.sidecar.unlink();self.refused_unchanged(self.sidecar,'MISSING')

    def test_unknown_schema(self):
        self.rewrite_payload(lambda v:v.update(schema='UNKNOWN'));self.refused_unchanged(self.sidecar,'UNSUPPORTED')

    def test_incomplete_inventory(self):
        self.rewrite_payload(lambda v:v.update(artifacts=[]));self.refused_unchanged(self.sidecar,'INCOMPLETE')

    def test_path_escape(self):
        self.rewrite_payload(lambda v:v['artifacts'][0].update(path='../escape'));self.refused_unchanged(self.sidecar,'CORRUPTED')

    def test_wrong_run_registration(self):
        obj=json.loads(self.inventory.read_text());obj['run_id']='another';self.inventory.write_text(json.dumps(obj));self.refused_unchanged(self.inventory,'INCOMPLETE')

    def test_symlink_payload_rejected(self):
        copy=self.ws/'real.data';copy.write_bytes(self.sequence.read_bytes());self.sequence.unlink();self.sequence.symlink_to(copy);self.refused_unchanged(self.sequence,'CORRUPTED')

    def test_no_global_legacy_assurance(self):
        self.inventory.unlink();self.sidecar.unlink()
        for p in (self.ws/'.provenance-exports').glob('idt.provenance.*'):p.unlink()
        self.assertEqual(verify_run_exports(self.root)['status'],'LEGACY_UNVERIFIABLE')

    def test_R15_new_gui_export_independent_of_historical_plate_failure(self):
        # Owner-approved recovery contract: historical verification stays strict,
        # but is not a prerequisite to opening the normal new-save dialog.
        from split_probe_designer.ui.tabs.results_tab import ResultsTab
        self.sequence.write_text('corrupted sequence')
        controller=Mock()
        controller._recover_fasta_export_publications=Mock(side_effect=lambda:verify_run(self.root))
        controller._table.selectedRanges.return_value=[]
        controller._rows=[]
        controller.get_checked_candidate_ids.return_value=[]
        before=self.snapshot()
        with patch('split_probe_designer.ui.tabs.results_tab.ExportDialog') as dialog, patch('split_probe_designer.ui.tabs.results_tab.QMessageBox.critical') as critical:
            dialog.return_value.Accepted=1
            dialog.return_value.exec_.return_value=0  # User cancels, no publication.
            ResultsTab._open_export_dialog(controller)
            dialog.assert_called_once()
            controller._recover_fasta_export_publications.assert_not_called()
            critical.assert_not_called()
        self.assertEqual(before,self.snapshot())
        with self.assertRaises(PlateOrderIntegrityError):verify_run(self.root)

    def anchor_inventory(self):
        from split_probe_designer.provenance import atomic_json
        revision=self.root/'.provenance/manifest-fixture.json'
        atomic_json(revision,{'artifacts':[{'path':INVENTORY,**file_identity(self.inventory)}]})
        atomic_json(self.root/'provenance_manifest.json',{'revision':str(revision.relative_to(self.root)),**file_identity(revision)})

    def test_missing_registered_inventory_is_not_legacy(self):
        self.anchor_inventory();self.inventory.unlink();self.refused_unchanged(self.inventory,'MISSING')

    def test_changed_inventory_cannot_drop_required_entries(self):
        self.anchor_inventory();self.inventory.write_text(json.dumps({'schema':SCHEMA,'run_id':'run','exports':[]}));self.refused_unchanged(self.inventory,'CORRUPTED')

    def test_incomplete_registration(self):
        p=self.root/'.provenance/finalization_pending.json';p.parent.mkdir(exist_ok=True);p.write_text('{}');self.refused_unchanged(p,'INCOMPLETE')

    def test_overlapping_registration_fails_closed(self):
        from split_probe_designer.export._publication import _lease
        from split_probe_designer.export.plate_order_integrity import register_plate_export
        record_export(self.ws/'native.fa.provenance.json',{'export_sha256':file_identity(self.native)['sha256'],'run_id':'run','source_candidate_ids':['C1'],'publication_root':str(self.root)})
        self.rewrite_payload(lambda v:v.update(sources=[export_source_identity(self.native)]))
        with _lease(self.root):
            before=self.inventory.read_bytes()
            with self.assertRaisesRegex(Exception,'another export publisher is active'):register_plate_export(self.sidecar)
            self.assertEqual(before,self.inventory.read_bytes())
