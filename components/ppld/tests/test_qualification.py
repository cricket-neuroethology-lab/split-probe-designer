from pathlib import Path
from dataclasses import replace
import ast
import csv
import inspect
import json
import os
import tempfile
import unittest
from probe_plate_layout.models import SourceRecord, NamingPolicy, ExportPlan, ContractError
from probe_plate_layout.naming import output_name, HEADER_CONTRACT
from probe_plate_layout.fasta import load_source, parse_records
from probe_plate_layout.placement import build_plan
from probe_plate_layout.exporting import export_bundle, verify_bundle
from probe_plate_layout.gui import MainWindow, NamingDialog, SourceTableModel, SourceTable
from PyQt6.QtWidgets import QApplication, QDialogButtonBox
from .helpers import source


class QualificationTests(unittest.TestCase):
    def test_actual_spd_oracle_all_64_field_masks_both_profiles(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/spd_naming_oracle.json').read_text())
        for case in fixtures:
            with self.subTest(profile=case['profile'], settings=case['settings']):
                row = case['row']
                fields = (('rank', '7'), ('candidate', row['candidate_id']), ('tile', '2-5'), ('penalty', '4.0'), ('adapter', row['selected_adaptor_pair_name']))
                record = SourceRecord(0, '>original|P1', 'aCGT', row['target_name'], row['candidate_id'], 'P1', fields)
                policy = NamingPolicy(preserve_original=False, **case['settings'])
                self.assertEqual('>' + output_name(record, policy, HEADER_CONTRACT if case['profile'] == 'r5' else None), case['header'])
        self.assertEqual(len(fixtures), 128)

    def test_every_qt_connection_slot_exists_in_own_class_or_inherited(self):
        classes = [MainWindow, NamingDialog, SourceTableModel, SourceTable]
        rows = []
        for cls in classes:
            tree = ast.parse(inspect.getsource(cls))
            methods = {n.name for n in tree.body[0].body if isinstance(n, ast.FunctionDef)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'connect':
                    self.assertEqual(len(node.args), 1)
                    slot = node.args[0]
                    self.assertIsInstance(slot, ast.Attribute)
                    self.assertIsInstance(slot.value, ast.Name)
                    self.assertEqual(slot.value.id, 'self')
                    self.assertTrue(slot.attr in methods or hasattr(cls, slot.attr), (cls.__name__, slot.attr))
                    rows.append([cls.__name__, ast.unparse(node.func.value), slot.attr, 'OWN_CLASS' if slot.attr in methods else 'INHERITED_QDIALOG', 'PASS'])
        evidence = os.environ.get('PPLD_TEST_EVIDENCE')
        if evidence:
            with (Path(evidence) / 'qt_connections.tsv').open('w') as handle:
                writer = csv.writer(handle, delimiter='\t')
                writer.writerow(['class', 'signal', 'slot', 'scope', 'definition_check'])
                writer.writerows(rows)
        self.assertGreaterEqual(len(rows), 20)

    def test_naming_dialog_button_connections_and_toggle_preview(self):
        app = QApplication.instance() or QApplication([])
        record = SourceRecord(0, '>A|candidate=C|P1', 'Aa', 'A', 'C', 'P1', (('candidate', 'C'),))
        dialog = NamingDialog(NamingPolicy(), record)
        dialog.original.setChecked(False)
        for control in dialog.fields.values():
            control.setChecked(False)
            control.setChecked(True)
        dialog.normalized.setChecked(True)
        dialog.target.setText('別名')
        dialog.prefix.setText('接頭_')
        self.assertIn('接頭_別名', dialog.preview.toPlainText())
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.accepted.emit()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        buttons.rejected.emit()
        self.assertEqual(dialog.result(), dialog.DialogCode.Rejected)
        dialog.close()
        app.processEvents()

    def test_change_then_restore_requires_explicit_reimport(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = source(tmp, ['A'])
            path = Path(src.path)
            original = path.read_bytes()
            plan = ExportPlan(build_plan([src]))
            path.write_bytes(b'changed')
            path.write_bytes(original)
            with self.assertRaisesRegex(ContractError, 'Stale'):
                export_bundle(Path(tmp) / 'restore', plan)
            reimport = load_source(path)
            self.assertTrue(verify_bundle(export_bundle(Path(tmp) / 'fresh', ExportPlan(build_plan([reimport]))), ExportPlan(build_plan([reimport]))))

    def test_r5_noncanonical_control_and_unknown_contract_rejected(self):
        for target in ['A%7cb', 'A%ZZ', 'A%0Ab', 'A%FF']:
            text = f'>{target}|candidate=C|P1\nAa\n>{target}|candidate=C|P2\nTt\n'
            with self.subTest(target=target), self.assertRaises(ContractError):
                parse_records(text.encode(), HEADER_CONTRACT)
        with self.assertRaises(ContractError):
            parse_records(b'>A|candidate=C|P1\nAa\n', 'UNKNOWN')
