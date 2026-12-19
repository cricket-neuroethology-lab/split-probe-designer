import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from split_probe_designer.process_ownership import run_owned

@unittest.skipUnless(sys.platform == 'darwin', 'Darwin owned pipe lifecycle regression')
class OwnedPipeCleanupTests(unittest.TestCase):
    def test_genuine_tracker_denial_closes_pipes_reaps_child_and_preserves_error(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder)/'deny_ps.sb'
            profile.write_text('(version 1)\n(allow default)\n(deny process-exec (literal "/bin/ps"))\n')
            result = subprocess.run(['/usr/bin/sandbox-exec','-f',str(profile),sys.executable,'-B',str(Path(__file__).with_name('r1h_tracker_denial_helper.py'))], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertNotIn('ResourceWarning', result.stderr)
            self.assertIn('"foreign_child_alive": true', result.stdout)

    def test_success_keeps_captured_result(self):
        result = run_owned([sys.executable,'-c','import sys;sys.stderr.write("err");print(sys.stdin.read())'], input='input',capture_output=True,text=True,timeout=5)
        self.assertEqual((result.returncode,result.stdout,result.stderr),(0,'input\n','err'))

    def test_check_error_keeps_original_output(self):
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            run_owned([sys.executable,'-c','import sys;print("out");sys.stderr.write("err");sys.exit(7)'],capture_output=True,text=True,check=True)
        self.assertEqual((caught.exception.returncode,caught.exception.output,caught.exception.stderr),(7,'out\n','err'))

    def test_timeout_preserves_exception_and_captured_output(self):
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            run_owned([sys.executable,'-u','-c','import time;print("started");time.sleep(20)'],capture_output=True,text=True,timeout=0.3)
        self.assertIn('started',caught.exception.output)

