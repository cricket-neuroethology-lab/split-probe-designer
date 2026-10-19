"""Exact qualified-code metric profiles; historical bytes are never repaired."""
import copy
import json
import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from split_probe_designer.jobs import structure_selection as s
from split_probe_designer.full_probe_qc import viennarna_adapter as v
from split_probe_designer.provenance import _verify_run_science, ProvenanceError
from split_probe_designer.source_identity import package_source_digest
from tests.test_fix3_independent_verification import FIX2_RUN, _rehash

GEN20_SOURCE=Path(os.environ.get('SPD_GEN20_SOURCE_ROOT','__external_gen20_source_not_configured__'))


@unittest.skipUnless(FIX2_RUN.is_dir() and GEN20_SOURCE.is_dir(), 'external legacy evidence is not configured')
class LegacyMetricBindingTests(unittest.TestCase):
    def root(self):
        temporary=tempfile.TemporaryDirectory(prefix='spd_r1c_binding_');self.addCleanup(temporary.cleanup)
        root=Path(temporary.name)/'run';shutil.copytree(FIX2_RUN,root);return root

    def legacy(self):
        return json.loads((FIX2_RUN/'execution_contract.json').read_text())['source_identity']

    def new(self):
        # Actual frozen generation20 source manifest, bound to the existing QA entry.
        return dict(schema='SPD_SOURCE_IDENTITY_V3',identity_scheme='GIT_CHECKOUT',
                    installation_mode='GIT_CHECKOUT',package_version='2.0.0',
                    package_digest=package_source_digest(GEN20_SOURCE))

    def result(self):
        seq='ACGTACGT';stdout='>P1\n'+seq+'\n(())(()) (-1.00)\n'
        with tempfile.TemporaryDirectory() as folder,patch.object(v,'_resolve_executable',return_value='/fake/RNAfold'),patch.object(v,'_run_command',return_value=subprocess.CompletedProcess([],0,stdout,'')):
            result=v.evaluate_single_impl(probe_id='P1',probe_seq_full=seq,work_dir=Path(folder),config={})
        return result,seq,dict(executable='/fake/RNAfold',warn_threshold=3,reject_threshold=8)

    def test_authentic_qualified_source_profiles(self):
        for engine in ('viennarna','rnastructure'):
            self.assertEqual(s._source_metric_profile(self.legacy(),'SPD_EXECUTION_CONTRACT_V2',engine),'LEGACY_PAREN_RUN')
            self.assertEqual(s._source_metric_profile(self.new(),'SPD_EXECUTION_CONTRACT_V2',engine),'NESTED_BASE_PAIR')

    def test_same_record_never_accepts_both_metrics(self):
        result,seq,contract=self.result()
        self.assertEqual(result['max_stem_bp'],2)
        for source,expected in [(self.legacy(),8),(self.new(),2)]:
            profile=s._source_metric_profile(source,'SPD_EXECUTION_CONTRACT_V2','viennarna')
            token=s._metric_validation_profile.set(profile)
            try:
                good=copy.deepcopy(result);good['max_stem_bp']=expected
                self.assertEqual(s.validate_single(good,seq,contract),'PASS')
                good['max_stem_bp']=2 if expected==4 else 4
                with self.assertRaisesRegex(s.StructureSelectionError,'Invalid structure integer metric'):
                    s.validate_single(good,seq,contract)
            finally:s._metric_validation_profile.reset(token)
        self.assertEqual(s._metric_validation_profile.get(),'NESTED_BASE_PAIR')

    def test_live_default_ignores_untrusted_version_label(self):
        result,seq,contract=self.result();result['max_stem_bp']=4
        contract.update(metric_version='legacy',metric_semantics='LEGACY_PAREN_RUN')
        with self.assertRaisesRegex(s.StructureSelectionError,'Invalid structure integer metric'):
            s.validate_single(result,seq,contract)

    def test_forged_unknown_and_missing_source_refuse(self):
        forged=self.legacy();forged['git_commit']='0'*40
        with self.assertRaisesRegex(s.StructureSelectionError,'SOURCE_MISMATCH'):
            s._source_metric_profile(forged,'SPD_EXECUTION_CONTRACT_V2','viennarna')
        unknown=self.new();d=unknown['package_digest'];d['files'][0][1]='0'*64
        d['sha256']=hashlib.sha256(json.dumps(d['files'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self.assertRaisesRegex(s.StructureSelectionError,'SOURCE_UNKNOWN'):
            s._source_metric_profile(unknown,'SPD_EXECUTION_CONTRACT_V2','viennarna')
        with self.assertRaisesRegex(s.StructureSelectionError,'SOURCE_IDENTITY_UNAVAILABLE'):
            s._source_metric_profile({},'SPD_EXECUTION_CONTRACT_V2','viennarna')

    def test_unknown_mixed_or_ambiguous_qualified_code_refuses(self):
        # Unit fault injection models future qualified but unmapped code; not an admission.
        for change in ('shared','adapter','duplicate'):
            source=self.new();files=source['package_digest']['files']
            if change=='duplicate':files.append(copy.deepcopy(files[0]))
            else:
                name='full_probe_qc/structure_metrics.py' if change=='shared' else 'full_probe_qc/viennarna_adapter.py'
                next(row for row in files if row[0]==name)[1]='0'*64
            with patch('split_probe_designer.source_identity.verify_qualified_source',return_value={'status':'SOURCE_VERIFIED'}):
                with self.assertRaisesRegex(s.StructureSelectionError,'Unknown/mixed|Ambiguous'):
                    s._source_metric_profile(source,'SPD_EXECUTION_CONTRACT_V2','viennarna')

    def test_wrong_attempt_refuses_before_profile(self):
        with self.assertRaisesRegex(s.StructureSelectionError,'attempt identity mismatch'):
            s._persisted_metric_profile(self.root(),'wrong-attempt','viennarna')

    def test_authentic_legacy_receipt_verifies_without_rewrite(self):
        root=self.root()
        before={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
        proof=_verify_run_science(root)
        self.assertEqual(proof['status'],'VERIFIED');self.assertEqual(proof['source_identity'],'SOURCE_VERIFIED')
        self.assertEqual(proof['scientific_database'],'VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1')
        self.assertEqual(before,{str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()})

    def test_corrupt_legacy_metric_refuses_and_profile_resets(self):
        root=self.root()
        with sqlite3.connect(root/'run_db.sqlite3') as conn:
            conn.execute('PRAGMA journal_mode=DELETE')
            changed=False
            for cid,text in conn.execute('SELECT candidate_id,evidence_json FROM r5_structure_outcome'):
                ev=json.loads(text)
                for strand in ev['strands']:
                    if strand['max_stem_bp']==6:
                        strand['max_stem_bp']=3;changed=True;break
                if changed:
                    conn.execute('UPDATE r5_structure_outcome SET evidence_json=? WHERE candidate_id=?',(json.dumps(ev),cid));break
            self.assertTrue(changed)
        _rehash(root)
        with self.assertRaisesRegex(ProvenanceError,'Invalid structure integer metric'):
            _verify_run_science(root)
        self.assertEqual(s._metric_validation_profile.get(),'NESTED_BASE_PAIR')
