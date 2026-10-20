from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from split_probe_designer.production_snapshot_adapters import ExternalCatalogInputs, OwnerCaptureInputs, prepare_production_capture, verify_production_snapshot


class ProductionAdapterGates(unittest.TestCase):
    def config(self):
        catalog=ExternalCatalogInputs('/TEST_EXTERNAL_OWNER_CATALOG/entry.json','a'*64,'11111111-1111-4111-8111-111111111111','1','TEST_RUN','TEST_AUTHORITY','TEST_POLICY','TEST_AUTHORIZATION','0','HISTORICAL_AUTHENTICITY_ONLY_OFFLINE_LATEST_UNKNOWN')
        return OwnerCaptureInputs('TEST_OPERATOR','TEST_HOST','TEST_NEW_DISPOSABLE_SCOPE','TEST_AUTHORIZATION_RECORD','TEST_FREEZE_PROTOCOL_NOT_A_PROOF',catalog)

    def test_missing_owner_inputs_refuse_before_any_path_io(self):
        with patch('os.open',side_effect=AssertionError('original IO')),patch.object(Path,'open',side_effect=AssertionError('original IO')):
            for call in (prepare_production_capture,verify_production_snapshot):
                r=call('/NEVER_OPEN');self.assertEqual(r['verdict'],'BLOCKED_OWNER_CONFIGURATION');self.assertFalse(r['original_path_io']);self.assertFalse(r['production_authenticated'])

    def test_valid_test_values_do_not_grant_production_authority_or_call_adapters(self):
        with patch('os.open',side_effect=AssertionError('original IO')):
            r=prepare_production_capture('/TEST_SNAPSHOT',owner_inputs=self.config())
        self.assertEqual(r['verdict'],'BLOCKED_OWNER_CONFIGURATION');self.assertTrue(r['configuration_values_validated']);self.assertFalse(r['catalog_admitted']);self.assertIn('MUTATION_FREE_STRICT_RN02_BRIDGE',r['required'])

    def test_archive_local_catalog_and_missing_pins_refused_as_invalid(self):
        config=self.config()
        for field,value in [('location','/TEST_SNAPSHOT/catalog.json'),('sha256',''),('expected_sequence','-1'),('expected_run',''),('snapshot_id','not_uuid')]:
            with self.subTest(field=field):
                r=prepare_production_capture('/TEST_SNAPSHOT',owner_inputs=replace(config,catalog=replace(config.catalog,**{field:value})))
                self.assertEqual(r['verdict'],'INVALID');self.assertFalse(r['original_path_io'])

    def test_unsupported_latestness_and_empty_authority_or_host_refused(self):
        config=self.config()
        for altered in [replace(config,host_id=''),replace(config,catalog=replace(config.catalog,authority_id='')),replace(config,catalog=replace(config.catalog,freshness_policy='LATEST'))]:
            self.assertEqual(verify_production_snapshot('/TEST_SNAPSHOT',owner_inputs=altered)['verdict'],'INVALID')

    def test_no_test_policy_object_can_enable_production(self):
        r=prepare_production_capture('/NEVER_OPEN',owner_inputs={'authority':'TEST'})
        self.assertEqual(r,dict(verdict='INVALID',reason='OWNER_CONFIGURATION_TYPE',original_path_io=False))
