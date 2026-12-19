import gc
import json
import os
import subprocess
import sys
import warnings
from split_probe_designer import process_ownership as owned

foreign = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(20)'])
real_popen = subprocess.Popen
captured = []
class RecordingPopen(real_popen):
    def __init__(self, args, **kwargs):
        super().__init__(args, **kwargs)
        if kwargs.get('start_new_session') and kwargs.get('stdin') == subprocess.PIPE:
            captured.append(self)
subprocess.Popen = RecordingPopen
try:
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter('always', ResourceWarning)
        try:
            owned.run_owned([sys.executable, '-c', 'import sys;print(sys.stdin.read())'], input='probe', capture_output=True, text=True)
        except PermissionError as error:
            assert 'Operation not permitted' in str(error), repr(error)
            error_type = type(error).__name__
        else:
            raise AssertionError('Genuine tracker denial was not reproduced')
        assert len(captured) == 1
        process = captured[0]
        assert process.poll() is not None
        assert all(getattr(process, key).closed for key in ('stdin','stdout','stderr'))
        try:
            os.waitpid(process.pid, os.WNOHANG)
        except ChildProcessError:
            reaped = True
        else:
            raise AssertionError('Child was not reaped')
        assert foreign.poll() is None
        gc.collect()
        leaked = [str(w.message) for w in seen if issubclass(w.category, ResourceWarning)]
        assert not leaked, leaked
        print(json.dumps({'original_error':error_type,'owned_child_reaped':reaped,'all_owned_pipes_closed':True,'foreign_child_alive':True,'resource_warnings':leaked}))
finally:
    subprocess.Popen = real_popen
    foreign.terminate()
    foreign.wait(timeout=5)

