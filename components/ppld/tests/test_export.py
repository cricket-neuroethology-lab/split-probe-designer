from dataclasses import replace
from pathlib import Path
import csv
import json
import tempfile
import unittest
from probe_plate_layout.models import ContractError, ExportPlan, NamingPolicy
from probe_plate_layout.placement import build_plan
from probe_plate_layout.exporting import export_bundle, verify_bundle, sha256, canonical_json
from .helpers import source


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ppld-export-test-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.src = source(self.root, ['日本語'] * 49)
        self.plan = ExportPlan(build_plan([self.src]))

    def reseal(self, directory, name):
        path = directory / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['artifacts'][name] = sha256((directory / name).read_bytes())
        path.write_text(canonical_json(manifest))

    def test_all_formats_readback_deterministic_and_overwrite(self):
        a = export_bundle(self.root / 'first', self.plan)
        b = export_bundle(self.root / 'second', self.plan)
        self.assertTrue(verify_bundle(a, self.plan))
        self.assertEqual({p.name: p.read_bytes() for p in a.iterdir()}, {p.name: p.read_bytes() for p in b.iterdir()})
        with self.assertRaises(ContractError):
            export_bundle(a, self.plan)

    def test_resealed_csv_semantic_tamper_matrix(self):
        def changed_sequence(rows): rows[1][3] = 'AAAA'
        def swapped_well(rows): rows[1][1], rows[2][1] = rows[2][1], rows[1][1]
        def wrong_plate(rows): rows[1][0] = 'Plate_99'
        def wrong_name(rows): rows[1][2] = 'WRONG'
        def duplicate_well(rows): rows[2][1] = rows[1][1]
        def missing(rows): rows.pop()
        def added(rows): rows.append(rows[1])
        for label, mutate in [('sequence', changed_sequence), ('well_swap', swapped_well), ('plate', wrong_plate), ('name', wrong_name), ('duplicate', duplicate_well), ('missing', missing), ('added', added)]:
            with self.subTest(label=label):
                directory = export_bundle(self.root / label, self.plan)
                path = directory / 'Plate_01.csv'
                with path.open(newline='') as f:
                    rows = list(csv.reader(f))
                mutate(rows)
                with path.open('w', newline='') as f:
                    csv.writer(f).writerows(rows)
                self.reseal(directory, path.name)
                with self.assertRaises(ContractError):
                    verify_bundle(directory, self.plan)

    def test_resealed_manifest_mapping_and_current_settings(self):
        directory = export_bundle(self.root / 'mapping', self.plan)
        path = directory / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['plan']['mapping'][0]['well'] = 'H12'
        manifest['plan_sha256'] = sha256(canonical_json(manifest['plan']).encode())
        path.write_text(canonical_json(manifest))
        with self.assertRaises(ContractError):
            verify_bundle(directory, self.plan)
        directory = export_bundle(self.root / 'settings', self.plan)
        changed = ExportPlan(build_plan([self.src], naming=NamingPolicy(preserve_original=False, prefix='changed')))
        with self.assertRaises(ContractError):
            verify_bundle(directory, changed)

    def test_resealed_xlsx_mapping_layout_metadata_and_data_tamper(self):
        from openpyxl import load_workbook
        for label, sheet, cell, value in [('data', 'Plate_01', 'D2', 'AAAA'), ('mapping', 'Name Mapping', 'G2', 'wrong'),
                                           ('view', 'Plate_01_Layout', 'B2', 'wrong'), ('metadata', 'Metadata', 'B2', 'wrong')]:
            with self.subTest(label=label):
                directory = export_bundle(self.root / ('xlsx_' + label), self.plan)
                path = directory / 'probe_plates.xlsx'
                wb = load_workbook(path)
                wb[sheet][cell] = value
                wb.save(path)
                wb.close()
                self.reseal(directory, path.name)
                with self.assertRaises(ContractError):
                    verify_bundle(directory, self.plan)

    def test_stale_and_corrupted_plan_never_published(self):
        bad_assignment = replace(self.plan.layout.assignments[0], sequence='BAD')
        bad_layout = replace(self.plan.layout, assignments=(bad_assignment,) + self.plan.layout.assignments[1:])
        with self.assertRaises(ContractError):
            export_bundle(self.root / 'badplan', ExportPlan(bad_layout))
        self.assertFalse((self.root / 'badplan').exists())
        Path(self.src.path).write_bytes(b'>changed\nAAAA\n')
        with self.assertRaises(ContractError):
            verify_bundle(self.root / 'absent', self.plan)
        with self.assertRaises(ContractError):
            export_bundle(self.root / 'stale', self.plan)
        self.assertFalse((self.root / 'stale').exists())

    def test_long_unicode_and_excel_formula_names_are_literal(self):
        src = source(self.root, ['=SUM(1,2)' + '名' * 1000], 'formula.fa')
        plan = ExportPlan(build_plan([src]))
        directory = export_bundle(self.root / 'literal', plan)
        self.assertTrue(verify_bundle(directory, plan))
        src = source(self.root, ['名' * 33000], 'overlong.fa')
        layout = build_plan([src])
        with self.assertRaisesRegex(ContractError, '32767'):
            export_bundle(self.root / 'overlong', ExportPlan(layout))
        self.assertFalse((self.root / 'overlong').exists())
        self.assertTrue(verify_bundle(export_bundle(self.root / 'csv_long', ExportPlan(layout, ('csv',))), ExportPlan(layout, ('csv',))))

    def test_missing_added_artifact_and_resealed_tsv(self):
        directory = export_bundle(self.root / 'missing', self.plan)
        (directory / 'Plate_01.tsv').unlink()
        with self.assertRaises(ContractError): verify_bundle(directory, self.plan)
        directory = export_bundle(self.root / 'added', self.plan)
        (directory / 'extra.txt').write_text('extra')
        with self.assertRaises(ContractError): verify_bundle(directory, self.plan)
        directory = export_bundle(self.root / 'tsv', self.plan)
        path = directory / 'Plate_01.tsv'
        path.write_text(path.read_text().replace('aaCG', 'AAAA', 1))
        self.reseal(directory, path.name)
        with self.assertRaises(ContractError): verify_bundle(directory, self.plan)
