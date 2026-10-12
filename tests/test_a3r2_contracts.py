import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication
from split_probe_designer.db.asset_db import (
    initialize_asset_db, get_design_run_defaults, get_default_design_parameter_sections,
    create_design_parameter_preset, get_design_parameter_preset, update_design_parameter_preset,
)
from split_probe_designer.jobs import design_run_stub as worker
from split_probe_designer.provenance import file_identity, verify_run
from split_probe_designer.scientific_contracts import BLAST_OUTFMT, SCORING_WEIGHTS
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.dialogs.design_parameters_dialog import DesignParametersDialog


class R2Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root/'assets.db'
        initialize_asset_db(self.db)
        self.snap = RunSetupTab.__new__(RunSetupTab)._build_run_ready_design_defaults_snapshot(
            legacy_defaults=get_design_run_defaults(self.db), working_payload=None)

    def check(self, snapshot):
        worker._validate_run_context_preflight({'design_defaults_snapshot': snapshot})

    def test_outfmt_entire_schema(self):
        self.assertEqual(self.snap['search_defaults']['blast_short']['outfmt'], BLAST_OUTFMT)
        self.check(self.snap)
        fields = BLAST_OUTFMT.split()
        reordered = fields[:];reordered[6], reordered[7] = reordered[7], reordered[6]
        cases = [None, '', BLAST_OUTFMT.replace('pident','qlen'), ' '.join(reordered),
                 ' '.join(fields[:-1]), BLAST_OUTFMT+' qlen', BLAST_OUTFMT.replace('pident','length'),
                 BLAST_OUTFMT.replace('6 ', '7 ', 1), BLAST_OUTFMT.replace('pident mismatch','mismatch qlen')]
        for value in cases:
            with self.subTest(value=value):
                snapshot = copy.deepcopy(self.snap)
                snapshot['search_defaults']['blast_short']['outfmt'] = value
                with self.assertRaisesRegex(ValueError, 'outfmt'): self.check(snapshot)
        snapshot = copy.deepcopy(self.snap);del snapshot['search_defaults']['blast_short']['outfmt']
        with self.assertRaisesRegex(ValueError, 'outfmt'): self.check(snapshot)

    def test_policy_weights_and_loci(self):
        for value in [0,-1,1.5,True,None,float('nan'),float('inf'),'1']:
            snapshot=copy.deepcopy(self.snap)
            snapshot['search_defaults']['blast_short']['max_qualifying_loci']=value
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'max_qualifying_loci'):self.check(snapshot)
        for value in [1,2,3]:
            snapshot=copy.deepcopy(self.snap)
            snapshot['search_defaults']['blast_short']['max_qualifying_loci']=value
            snapshot['search']['max_qualifying_loci']=value
            self.check(snapshot)
        snapshot=copy.deepcopy(self.snap);snapshot['scoring'].update(dict.fromkeys(SCORING_WEIGHTS,0))
        with self.assertRaisesRegex(ValueError,'At least one'):self.check(snapshot)
        for key in SCORING_WEIGHTS[:3]:
            single=copy.deepcopy(snapshot);single['scoring'][key]=2.5;self.check(single)
        single=copy.deepcopy(snapshot);single['scoring']['structure_quality_weight']=2.5
        with self.assertRaisesRegex(ValueError,'structure-only'):self.check(single)
        custom=copy.deepcopy(self.snap);custom['scoring'].update(dict(zip(SCORING_WEIGHTS,[0,2,3.5,0])))
        self.check(custom)

    def test_invalid_preset_loci_are_not_truncated_in_snapshot(self):
        tab=RunSetupTab.__new__(RunSetupTab)
        for value in [0,1.5,True,None,float('nan'),'2']:
            sections=get_default_design_parameter_sections()
            sections['search']['max_qualifying_loci']=value
            snapshot=tab._build_run_ready_design_defaults_snapshot(
                legacy_defaults=get_design_run_defaults(self.db),working_payload=sections)
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'max_qualifying_loci'):
                self.check(snapshot)

    def test_saving_all_zero_gui_preset_is_blocked_before_prompt_or_write(self):
        dialog=DesignParametersDialog(db_path=self.db)
        for key in SCORING_WEIGHTS:getattr(dialog,key).setValue(0)
        module='split_probe_designer.ui.dialogs.design_parameters_dialog.'
        with patch(module+'QMessageBox.warning') as warning,patch(module+'QInputDialog.getText') as prompt,patch(module+'create_design_parameter_preset') as create,patch(module+'update_design_parameter_preset') as update:
            dialog._save_as_new_preset();dialog._update_current_preset()
            self.assertEqual(warning.call_count,2);prompt.assert_not_called();create.assert_not_called();update.assert_not_called()
        dialog.close()

    def test_worker_rejects_before_generation_and_tool_versions(self):
        cases=[]
        bad=copy.deepcopy(self.snap);bad['search_defaults']['blast_short']['outfmt']=BLAST_OUTFMT.replace('pident','qlen');cases.append({'design_defaults_snapshot':bad})
        bad=copy.deepcopy(self.snap);bad['scoring'].update(dict.fromkeys(SCORING_WEIGHTS,0));cases.append({'design_defaults_snapshot':bad})
        bad=copy.deepcopy(self.snap);bad['search_defaults']['blast_short']['max_qualifying_loci']=0;cases.append({'design_defaults_snapshot':bad})
        cases.append({'design_defaults_snapshot':self.snap,'genome_fasta_sha256':'a'*64})
        for index,context in enumerate(cases):
            out=self.root/str(index);out.mkdir();(out/'run_context.json').write_text(json.dumps(context))
            with patch('sys.argv',['worker','--run-id',str(index),'--output-dir',str(out)]),patch.object(worker,'_tool_version_capture') as tool,patch.object(worker,'_generate_split_probe_candidates') as generate:
                self.assertEqual(worker.main(),1);tool.assert_not_called();generate.assert_not_called()
            self.assertEqual(json.loads((out/'result_stub.json').read_text())['status'],'failed')
            self.assertEqual(verify_run(out)['status'],'VERIFIED')
            self.assertFalse((out/'run_db.sqlite3').exists())

    def test_reference_identity_boundaries(self):
        ref=self.root/'genome.fa';ref.write_text('>R\nACGT\n')
        digest=file_identity(ref)['sha256']
        cases=[({},'UNAVAILABLE'),({'genome_fasta_path':str(ref)},'CALCULATED'),
               ({'genome_fasta_path':str(ref),'genome_fasta_sha256':digest},'VERIFIED'),
               ({'genome_fasta_path':str(ref),'genome_fasta_sha256':digest.upper()},'VERIFIED')]
        for context,state in cases:
            worker._validate_reference_checksum(context)
            self.assertEqual(worker._genome_reference_identity(context)['snapshot_consistency'],state)
        for context in [{'genome_fasta_sha256':digest},{'genome_fasta_sha256':'bad'},
                        {'genome_fasta_path':str(ref),'genome_fasta_sha256':'f'*64},
                        {'genome_fasta_path':str(ref),'genome_fasta_sha256':None},
                        {'genome_fasta_path':str(self.root/'missing')},
                        {'genome_fasta_path':str(self.root),'genome_fasta_sha256':digest}]:
            with self.subTest(context=context),self.assertRaisesRegex(ValueError,'Genome FASTA'):worker._validate_reference_checksum(context)
        with patch.object(worker,'_safe_file_identity',return_value={'capture_status':'UNAVAILABLE','error':'Permission denied'}):
            with self.assertRaises(ValueError):worker._validate_reference_checksum({'genome_fasta_path':str(ref)})
        with patch.object(worker,'_safe_file_identity',side_effect=PermissionError('Permission denied')):
            with self.assertRaises(ValueError):worker._validate_reference_checksum({'genome_fasta_path':str(ref)})
            self.assertEqual(worker._genome_reference_identity({'genome_fasta_path':str(ref)})['snapshot_consistency'],'REFERENCE_UNAVAILABLE')

    def test_presets_new_validation_and_old_readability(self):
        sections=get_default_design_parameter_sections()
        invalid=copy.deepcopy(sections);invalid['search']['max_qualifying_loci']=0
        with self.assertRaisesRegex(ValueError,'max_qualifying_loci'):
            create_design_parameter_preset(self.db,preset_name='bad',**invalid)
        invalid=copy.deepcopy(sections);invalid['scoring'].update(dict.fromkeys(SCORING_WEIGHTS,0))
        with self.assertRaisesRegex(ValueError,'At least one'):
            create_design_parameter_preset(self.db,preset_name='bad',**invalid)
        pid=create_design_parameter_preset(self.db,preset_name='legacy',**sections)
        with self.assertRaises(ValueError):update_design_parameter_preset(self.db,pid,**invalid)
        # Simulate an existing historical preset, not a new invalid write.
        old=copy.deepcopy(sections);old['search']['max_qualifying_loci']=0;old['scoring'].update(dict.fromkeys(SCORING_WEIGHTS,0))
        with sqlite3.connect(self.db) as conn:
            conn.execute('UPDATE design_parameter_preset_values SET search_json=?,scoring_json=? WHERE preset_id=?',
                         (json.dumps(old['search']),json.dumps(old['scoring']),pid))
        loaded=get_design_parameter_preset(self.db,pid)
        self.assertEqual(loaded['search']['max_qualifying_loci'],0)
        self.assertEqual(loaded['scoring']['tm_quality_weight'],0)
        dialog=DesignParametersDialog(db_path=self.db)
        dialog._apply_sections(old)
        self.assertEqual(dialog.max_qualifying_loci.minimum(),1)
        self.assertIn('invalid for a new run',dialog.loci_validation_label.text())
        with patch('split_probe_designer.ui.dialogs.design_parameters_dialog.QMessageBox.warning'):
            self.assertFalse(dialog._validate_before_apply())
        self.assertEqual(get_design_parameter_preset(self.db,pid)['search']['max_qualifying_loci'],0)
        dialog.close()


if __name__=='__main__':unittest.main()
