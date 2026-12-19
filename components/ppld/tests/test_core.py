from dataclasses import replace
from pathlib import Path
import csv
import itertools
import json
import os
import tempfile
import unittest
from probe_plate_layout.models import ContractError, PlacementPolicy, NamingPolicy, SourceOptions
from probe_plate_layout.fasta import load_source, parse_records, reconstruct_pairs, sha256
from probe_plate_layout.naming import HEADER_CONTRACT, escape
from probe_plate_layout.placement import build_plan, validate_geometry
from probe_plate_layout.session import Session, DuplicateImport
from .helpers import record, fasta, source


# A geometric reference uses explicit 48-pair position lists and padded tokens,
# independently of production global-block/within-block coordinate arithmetic.
def reference(sources, policy, spans=None):
    spans = spans or {}
    if policy.orientation == 'Horizontal':
        blocks = [[(f'{a}{c}', f'{b}{c}') for c in range(1, 13)] for a, b in ['AB', 'CD', 'EF', 'GH']]
    else:
        blocks = [[(f'{r}{c}', f'{r}{c+1}') for r in 'ABCDEFGH'] for c in [1, 3, 5, 7, 9, 11]]
    slots = sum(blocks, [])
    occupied = []
    result = []
    for src in sources:
        separated = policy.allocation == 'Target-separated'
        if separated:
            while len(occupied) % len(blocks[0]):
                occupied.append(None)
        tokens = []
        for run in src.runs:
            tokens.extend(run.pairs)
            if separated:
                while len(tokens) % len(blocks[0]):
                    tokens.append(None)
        if spans.get(src.instance_id, policy.spanning) == 'Disallow':
            if len(tokens) > len(slots):
                raise ContractError('Reference capacity exceeded')
            if len(occupied) % 48 + len(tokens) > 48:
                while len(occupied) % 48:
                    occupied.append(None)
        for pair in tokens:
            if pair:
                p = len(occupied) // 48 + 1
                wells = slots[len(occupied) % 48]
                result.extend((src.instance_id, pair.candidate, side, f'Plate_{p:02d}', well) for side, well in zip(('P1', 'P2'), wells))
            occupied.append(pair)
    # The owner now requires record ordinals, independently of role geometry.
    by_identity = {(x[0], x[1], x[2]): x for x in result}
    return [by_identity[(src.instance_id, record.candidate, record.side)]
            for src in sources for record in src.records]


class TemporaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ppld-core-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)


class PlacementTests(TemporaryTest):
    def check(self, sources, policy, options=()):
        try:
            expected = reference(sources, policy, {o.source_id: o.spanning for o in options if o.spanning})
        except ContractError:
            with self.assertRaises(ContractError):
                build_plan(sources, policy, overrides=options)
            return 'EXPECTED_REJECT'
        plan = build_plan(sources, policy, overrides=options)
        validate_geometry(plan)
        self.assertEqual([(a.source_id, a.candidate, a.side, a.plate, a.well) for a in plan.assignments], expected)
        self.assertEqual(plan, build_plan(sources, policy, overrides=options))
        self.assertEqual(len(plan.assignments), sum(len(s.records) for s in sources))
        return 'PASS'

    def test_eight_modes_count_matrix(self):
        results = []
        for orientation, allocation, spanning in itertools.product(['Horizontal', 'Vertical'], ['Target-separated', 'Continuous'], ['Allow', 'Disallow']):
            policy = PlacementPolicy(orientation, allocation, spanning)
            for count in [0, 1, 8, 12, 13, 20, 48, 49, 60]:
                with self.subTest(orientation=orientation, allocation=allocation, spanning=spanning, count=count):
                    sources = [source(self.root, ['target'] * count, name=f'{orientation}{allocation}{spanning}{count}.fa')] if count else []
                    results.append([orientation, allocation, spanning, count, self.check(sources, policy)])
        evidence = os.environ.get('PPLD_TEST_EVIDENCE')
        if evidence:
            with (Path(evidence) / 'eight_mode_counts.tsv').open('w') as f:
                w = csv.writer(f, delimiter='\t')
                w.writerow(['orientation', 'allocation', 'spanning', 'pairs', 'status'])
                w.writerows(results)

    def test_mixed_sources_runs_reverse_and_no_backfill(self):
        sources = [source(self.root, ['A', 'B', 'A'], name='runs.fa', reverse=True),
                   source(self.root, ['A'] * 20, name='twenty.fa'), source(self.root, ['A'] * 13, name='thirteen.fa')]
        for values in itertools.product(['Horizontal', 'Vertical'], ['Target-separated', 'Continuous'], ['Allow', 'Disallow']):
            with self.subTest(values=values):
                self.check(sources, PlacementPolicy(*values))

    def test_disallow_padding_oversize_and_override(self):
        src = source(self.root, ['A', 'B', 'A', 'B', 'A', 'B', 'A'])
        for orientation in ['Horizontal', 'Vertical']:
            with self.assertRaisesRegex(ContractError, 'footprint'):
                build_plan([src], PlacementPolicy(orientation, 'Target-separated', 'Disallow'))
            self.check([src], PlacementPolicy(orientation, 'Target-separated', 'Disallow'), (SourceOptions(src.instance_id, 'Allow'),))

    def test_whole_file_preflight_moves_and_never_backfills(self):
        sources = [source(self.root, ['A'] * 40, 'a.fa'), source(self.root, ['B'] * 13, 'b.fa'), source(self.root, ['C'], 'c.fa')]
        plan = build_plan(sources, PlacementPolicy('Horizontal', 'Continuous', 'Disallow'))
        b = [a for a in plan.assignments if a.source_id == 'b.fa']
        c = [a for a in plan.assignments if a.source_id == 'c.fa']
        self.assertEqual({a.plate for a in b + c}, {'Plate_02'})
        self.assertEqual(c[0].well, 'C2')

    def test_rank_does_not_reorder_and_interleaved_arms(self):
        path = self.root / 'interleaved.fa'
        path.write_text(record('A', 'C9', 'P2') + record('A', 'C1', 'P1') + record('A', 'C9', 'P1') + record('A', 'C1', 'P2'))
        src = load_source(path)
        self.assertEqual([p.candidate for p in src.pairs], ['C9', 'C1'])
        self.assertEqual([a.record_ordinal for a in build_plan([src]).assignments], [0, 1, 2, 3])

    def test_invalid_policy_and_override(self):
        src = source(self.root, ['A'])
        for policy in [PlacementPolicy('Bad'), PlacementPolicy(allocation='Gene-separated'), PlacementPolicy(spanning='Never')]:
            with self.assertRaises(ContractError):
                build_plan([src], policy)
        with self.assertRaises(ContractError):
            build_plan([src], overrides=(SourceOptions('unknown'),))


class ParserNamingTests(TemporaryTest):
    def test_invalid_pairs_and_headers(self):
        fixtures = {
            'missing P1': record('A', 'C', 'P2'), 'missing P2': record('A', 'C', 'P1'),
            'duplicate P1': fasta(['A']) + record('A', 'C0', 'P1', extra='|tile=1-4'),
            'duplicate P2': fasta(['A']) + record('A', 'C0', 'P2', extra='|tile=1-4'),
            'target conflict': record('A', 'C', 'P1') + record('B', 'C', 'P2'),
            'duplicate field': fasta(['A']).replace('candidate=C0', 'candidate=C0|candidate=C1'),
            'missing candidate': fasta(['A']).replace('|candidate=C0', ''),
            'missing target': fasta(['A']).replace('>A|', '>'),
            'bad side': fasta(['A']).replace('|P2', '|P3'),
            'invalid base': fasta(['A']).replace('aaCG', 'aaNG'),
            'sequence spaces': fasta(['A']).replace('aaCG', 'aa CG'),
            'header control': fasta(['A']).replace('>A|', '>A\t|'),
            'metadata disagreement': fasta(['A']).replace('>A|rank=1|candidate=C0|P2', '>A|rank=2|candidate=C0|P2'),
            'data before header': 'ACGT\n' + fasta(['A']),
        }
        for label, value in fixtures.items():
            with self.subTest(label=label), self.assertRaises(ContractError):
                reconstruct_pairs(parse_records(value.encode()))

    def test_multiline_blank_case_original_and_unicode(self):
        text = '>日 本 α|candidate=C|P2\nTT\n\ngg\n>日 本 α|candidate=C|P1\naa\nCG\n'
        path = self.root / '日本.fa'
        path.write_bytes(text.encode())
        src = load_source(path)
        self.assertEqual([r.sequence for r in src.records], ['TTgg', 'aaCG'])
        self.assertEqual([a.output_name for a in build_plan([src]).assignments], [src.records[0].original_name, src.records[1].original_name])
        self.assertEqual(src.raw_bytes, text.encode())

    def test_legacy_percent_not_decoded_r5_explicit_decode(self):
        path = self.root / 'escaped.fa'
        path.write_text(fasta([escape('日|本%語')], prefix=escape('C|')))
        raw = load_source(path)
        self.assertEqual(raw.pairs[0].target, '日%7C本%25語')
        path.with_suffix('.fa.provenance.json').write_text(json.dumps({'export_sha256': sha256(path.read_bytes()), 'header_contract': HEADER_CONTRACT}))
        src = load_source(path)
        self.assertEqual(src.pairs[0].target, '日|本%語')
        generated = build_plan([src], naming=NamingPolicy(preserve_original=False))
        self.assertEqual(generated.assignments[0].output_name, src.pairs[0].p1.original_name)
        # False/mismatched checksum must not select decoding semantics.
        path.with_suffix('.fa.provenance.json').write_text(json.dumps({'export_sha256': '0' * 64, 'header_contract': HEADER_CONTRACT}))
        with self.assertRaises(ContractError):
            load_source(path)

    def test_spd_field_order_missing_values_long_name_and_no_placement_change(self):
        path = self.root / 'naming.fa'
        extra = '|tile=1-4|penalty=0|adapter=日本語'
        path.write_text(record('A' * 300, 'C', 'P1', extra=extra) + record('A' * 300, 'C', 'P2', extra=extra))
        src = load_source(path)
        policy = NamingPolicy(preserve_original=False, prefix='前_', use_normalized_target_name=True, normalized_target_name='新名')
        plan = build_plan([src], naming=policy)
        self.assertEqual(plan.assignments[0].output_name, '前_新名|rank=1|candidate=C|tile=1-4|penalty=0|adapter=日本語|P1')
        self.assertEqual([(a.plate, a.well) for a in plan.assignments], [(a.plate, a.well) for a in build_plan([src]).assignments])
        self.assertGreater(len(build_plan([src]).assignments[0].output_name), 300)
        minimal = replace(policy, include_rank=False, include_candidate_id=False, include_target=False, include_tile=False, include_penalty=False, include_adapter=False)
        self.assertEqual(build_plan([src], naming=minimal).assignments[0].output_name, 'P1')
        with self.assertRaises(ContractError):
            build_plan([src], naming=replace(policy, prefix='bad\tX'))

    def test_same_candidate_across_sources_collisions_and_override(self):
        a = source(self.root, ['A'], 'one.fa', prefix='C')
        b = source(self.root, ['A'], 'two.fa', prefix='C')
        with self.assertRaisesRegex(ContractError, 'Colliding'):
            build_plan([a, b])
        naming = NamingPolicy(preserve_original=False, prefix='二_')
        plan = build_plan([a, b], overrides=(SourceOptions(b.instance_id, naming=naming),))
        self.assertEqual(len(plan.assignments), 4)
        self.assertEqual(len({(x.source_id, x.candidate) for x in plan.assignments}), 2)


class SessionTests(TemporaryTest):
    def test_duplicate_canonical_symlink_hardlink_and_atomic_bad_batch(self):
        a = source(self.root, ['A'])
        session = Session()
        session.import_paths([a.path])
        before = session.plan
        symlink = self.root / 'alias.fa'
        symlink.symlink_to(a.path)
        hardlink = self.root / 'hard.fa'
        os.link(a.path, hardlink)
        for path in [a.path, symlink, hardlink]:
            with self.assertRaises(DuplicateImport):
                session.import_paths([path])
        good = source(self.root, ['B'], 'good.fa')
        bad = self.root / 'bad.fa'
        bad.write_text('bad')
        with self.assertRaises(ContractError):
            session.import_paths([good.path, bad])
        self.assertEqual(session.plan, before)
        self.assertEqual(len(session.sources), 1)

    def test_same_content_warning_retained_invalid_state_and_stale(self):
        a = source(self.root, ['A'], 'a.fa', prefix='C')
        b = self.root / 'b.fa'
        b.write_bytes(Path(a.path).read_bytes())
        session = Session()
        session.import_paths([a.path])
        warnings = session.import_paths([b])
        self.assertEqual(len(warnings), 1)
        self.assertIsNone(session.plan)
        self.assertEqual(len(session.sources), 2)
        session.set_source_options(session.sources[1].instance_id, naming=NamingPolicy(preserve_original=False, prefix='b_'))
        self.assertIsNotNone(session.plan)
        Path(a.path).write_text(fasta(['CHANGED']))
        self.assertIsNone(session.recompute())
        self.assertIn('Stale', session.error)

    def test_reorder_and_source_override(self):
        a = source(self.root, ['A'] * 49, 'a.fa')
        b = source(self.root, ['A'], 'b.fa')
        session = Session()
        session.import_paths([a.path, b.path])
        ids = [s.instance_id for s in session.sources]
        session.set_source_options(ids[0], spanning='Disallow')
        self.assertIsNone(session.plan)
        session.set_source_options(ids[0], spanning='Allow')
        session.reorder(ids[::-1])
        self.assertEqual(session.plan.assignments[0].source_id, ids[1])
        session.remove({ids[0]})
        self.assertNotIn(ids[0], session.overrides)
