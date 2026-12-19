"""F2 two-layer controlled regression; no production or live-SHM patching."""
from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from .b07_support import (Files, Proof, HISTORY_SHA, PERMITTED, NO_CHANGE,
    NOT_QUALIFIED, classify, digest, capture, logical_copy, runtime, record,
    run_backup_probe, assert_product_contract, observe_python_writes)


class ProductLayerATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_A01_success_and_persistent_safety(self):
        assert_product_contract(self, run_backup_probe(self.root/'success', 'success'), PERMITTED)

    def test_A02_failure_cleanup_no_receipt_or_history(self):
        assert_product_contract(self, run_backup_probe(self.root/'failure'), PERMITTED)

    def test_A03_failure_no_shm_change(self):
        assert_product_contract(self, run_backup_probe(self.root/'initialized', initialized=True), NO_CHANGE)

    def test_A04_existing_and_racing_destination_preserved(self):
        assert_product_contract(self, run_backup_probe(self.root/'existing', 'existing'), NO_CHANGE)
        assert_product_contract(self, run_backup_probe(self.root/'racing', 'collision'), PERMITTED)

    def test_A11_A12_real_reader_and_writer_liveness(self):
        assert_product_contract(self, run_backup_probe(self.root/'peers', 'concurrent'), PERMITTED)


class ShmLayerBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.observed = run_backup_probe(cls.root/'real')

    def check(self, name, before, after, proof, expected, detached=True):
        decision = classify(before, after, proof)
        record(name, {'expected': expected, 'decision': decision.__dict__,
                     'detached_negative_specimen': detached, 'runtime': proof.runtime.__dict__,
                     'python_write_events': proof.python_writes})
        self.assertEqual(decision.category, expected, decision.reason)
        return decision

    def altered_event(self, data):
        # Explicitly synthetic evidence for parser rejection controls; never attribution proof.
        r = self.observed
        return replace(r.proof, sql_events=tuple(dict(e, after=digest(data)) for e in r.proof.sql_events))

    def test_B01_attributed_real_reader_mark(self):
        r = self.observed
        assert_product_contract(self, r, PERMITTED)
        self.check('B01', r.before, r.after, r.proof, PERMITTED, False)

    def test_B02_identical_shm(self):
        r = self.observed
        self.check('B02', r.before, r.before, r.proof, NO_CHANGE)

    def test_B03_matching_bytes_without_sqlite_attribution_rejected(self):
        r = self.observed
        for proof in (replace(r.proof, sql_events=()), replace(r.proof, origin='UNEXPLAINED'),
                      replace(r.proof, source_ro=False), replace(r.proof, history_sha='unverified')):
            self.check('B03', r.before, r.after, proof, NOT_QUALIFIED)

    def test_B04_actual_python_write_of_matching_detached_specimen_rejected(self):
        r = self.observed
        p = self.root/'detached-shm-specimen.bin'; p.write_bytes(r.before.shm)
        events = observe_python_writes(p, lambda: p.write_bytes(r.after.shm))
        self.assertTrue(events)
        self.check('B04', r.before, replace(r.after, shm=p.read_bytes()),
                   replace(r.proof, python_writes=events), NOT_QUALIFIED)

    def test_B05_outside_verified_field_rejected(self):
        r = self.observed; data = bytearray(r.after.shm); data[200] ^= 1; data = bytes(data)
        self.check('B05', r.before, replace(r.after, shm=data), self.altered_event(data), NOT_QUALIFIED)

    def test_B06_mark_inconsistent_with_recorded_wal_rejected(self):
        r = self.observed; data = bytearray(r.after.shm); data[104:108] = (3).to_bytes(4, 'little'); data = bytes(data)
        self.check('B06', r.before, replace(r.after, shm=data), self.altered_event(data), NOT_QUALIFIED)

    def test_B07_unknown_runtime_or_vfs_rejected(self):
        r = self.observed
        for key, value in [('version','unqualified'),('vfs','unqualified'),('source_id','unknown'),
                           ('system','unknown'),('machine','unknown'),('byteorder','big')]:
            proof = replace(r.proof, runtime=replace(r.proof.runtime, **{key:value}))
            self.check('B07', r.before, r.after, proof, NOT_QUALIFIED)

    def test_B08_real_sqlite_missing_shm_reconstruction_not_narrowly_qualified(self):
        # A private crashed writer leaves static DB/WAL. Copy only those files to
        # a NEW directory. Never unlink or overwrite any live coordination file.
        crash = self.root/'crashed'; crash.mkdir(); db = crash/'source.db'
        code = "import sqlite3,os,sys;c=sqlite3.connect(sys.argv[1]);c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA wal_autocheckpoint=0');c.execute('CREATE TABLE x(v)');c.execute('INSERT INTO x VALUES (7)');c.commit();os._exit(0)"
        subprocess.run([sys.executable,'-B','-c',code,str(db)], check=True, timeout=15)
        dest = self.root/'static-copy'; dest.mkdir(); p = dest/'source.db'
        p.write_bytes(db.read_bytes()); Path(str(p)+'-wal').write_bytes(Path(str(db)+'-wal').read_bytes())
        before = capture(p); self.assertIsNone(before.shm)
        source = sqlite3.connect('file:'+str(p)+'?mode=ro', uri=True)
        try:
            self.assertEqual(source.execute('PRAGMA quick_check').fetchall(), [('ok',)])
            target = sqlite3.connect(':memory:')
            try:
                source.backup(target); self.assertEqual(target.execute('SELECT * FROM x').fetchall(), [(7,)])
            finally: target.close()
            after = capture(p)
        finally: source.close()
        self.assertIsNotNone(after.shm); self.assertNotEqual(before.shm, after.shm)
        self.assertEqual(before.db, after.db); self.assertEqual(before.wal, after.wal)
        b, ok1, counts1 = logical_copy(before, self.root/'missing-before')
        a, ok2, counts2 = logical_copy(after, self.root/'missing-after')
        self.assertEqual(a,b); self.assertTrue(ok1 and ok2); self.assertEqual(counts1,counts2)
        proof = Proof(runtime(),'CONTROLLED_SQLITE_STATIC_COPY',HISTORY_SHA,True,(),(),a==b,ok1 and ok2)
        self.check('B08',before,after,proof,NOT_QUALIFIED,False)
        record('B08_actual_reconstruction', {'before_missing':True,'after_size':len(after.shm),
               'db_equal':before.db==after.db,'wal_equal':before.wal==after.wal,
               'logical_equal':a==b,'integrity':ok1 and ok2,'sqlite_path':'real quick_check and online backup on static copy',
               'classification':'NOT_QUALIFIED: broad reconstruction has no narrow field template'})

    def test_B09_existing_initialized_mark_real_no_change(self):
        r = run_backup_probe(self.root/'initialized', initialized=True)
        assert_product_contract(self,r,NO_CHANGE)
        self.check('B09',r.before,r.after,r.proof,NO_CHANGE,False)

    def test_B10_real_different_reader_mark_requires_peer_evidence(self):
        r = run_backup_probe(self.root/'concurrent','concurrent')
        assert_product_contract(self,r,PERMITTED)
        decision = self.check('B10',r.before,r.after,r.proof,PERMITTED,False)
        self.assertIn('READER_MARK_2',decision.reason)
        self.check('B10_missing_peer_safety',r.before,r.after,replace(r.proof,peer_safe=False),NOT_QUALIFIED)

    def test_persistent_safety_controls_are_strict(self):
        r = self.observed
        for after in (replace(r.after,db=r.after.db+b'x'),replace(r.after,wal=r.after.wal+b'x')):
            self.check('persistent_bytes_negative',r.before,after,r.proof,NOT_QUALIFIED)
        for proof in (replace(r.proof,logical_equal=False),replace(r.proof,integrity_ok=False)):
            self.check('persistent_semantics_negative',r.before,r.after,proof,NOT_QUALIFIED)
