import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class R2IdtErrors(unittest.TestCase):
    def test_subprocess_malformed_inputs_and_symlink(self):
        script=Path(__file__).resolve().parents[1]/'scripts/split_probe_fasta_to_idt_plate.py'
        fasta=b'>target|candidate=C1|P1\nACGT\n>target|candidate=C1|P2\nTGCA\n'
        digest=hashlib.sha256(fasta).hexdigest()
        cases={'list':[], 'malformed':'{', 'missing':{}, 'mismatch':{'export_sha256':'0'*64},
               'bad_revision':{'export_sha256':digest,'revision':[]}, 'utf8':None,
               'symlink':{'export_sha256':digest}, 'valid':{'export_sha256':digest}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for label,payload in cases.items():
                for dry in (False,True):
                    with self.subTest(label=label,dry=dry):
                        dest=root/(label+str(dry));dest.mkdir()
                        path=dest/'source.fa';path.write_bytes(b'\xff' if label=='utf8' else fasta)
                        sidecar=path.with_suffix('.fa.provenance.json')
                        if payload is not None:
                            encoded=payload if isinstance(payload,str) else json.dumps(payload)
                            if label=='symlink':
                                real=dest/'real.json';real.write_text(encoded);sidecar.symlink_to(real)
                            else:sidecar.write_text(encoded)
                        args=[sys.executable,str(script),str(path),'--format','csv','--output',str(dest/'plate')]
                        if dry:args.append('--dry-run')
                        p=subprocess.run(args,capture_output=True,text=True,env=os.environ,timeout=30)
                        if label in ('valid','symlink'):
                            self.assertEqual(p.returncode,0,p.stderr)
                        else:
                            self.assertNotEqual(p.returncode,0)
                            self.assertIn('ERROR:',p.stderr)
                            self.assertNotIn('Traceback',p.stderr)
                            self.assertEqual(list(dest.glob('plate*')),[])


if __name__=='__main__':unittest.main()
