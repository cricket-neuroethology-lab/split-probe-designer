"""Bounded Linux cleanup of a pinned, owned process tree.

pidfds prevent signalling recycled PIDs. Freeze before descendant discovery,
then graceful TERM/CONT and bounded KILL. No global process-name matching.
"""
from __future__ import annotations
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

def _pidfd_open(pid):
    if hasattr(os, 'pidfd_open'):
        return os.pidfd_open(pid)
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    fd=libc.pidfd_open(int(pid),0)
    if fd<0:
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))
    return fd

def _pidfd_signal(fd,sig):
    if hasattr(signal, 'pidfd_send_signal'):
        return signal.pidfd_send_signal(fd,sig)
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.pidfd_send_signal(int(fd),int(sig),None,0)<0:
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))

class WorkerCancelled(RuntimeError):
    pass

def _stat(pid):
    try:
        fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
        return dict(pid=pid,state=fields[0],ppid=int(fields[1]),group=int(fields[2]),
                    session=int(fields[3]),start=int(fields[19]))
    except (OSError,ValueError,IndexError):
        return None

def _snapshot():
    return {int(p.name):v for p in Path('/proc').iterdir() if p.name.isdigit()
            for v in [_stat(int(p.name))] if v}

def terminate_tree(pid, *, grace_seconds=1.0, include_session=False, expected_start=None):
    """Caller must own pid (QProcess/Popen); pin before signalling anything.

    include_session is used only for Popen(start_new_session=True) leaders,
    including normal leader exit, to clean surviving tools in that session.
    """
    if sys.platform!='linux':
        raise RuntimeError('Pinned Linux process-tree cleanup unavailable')
    if type(pid) is not int or pid<=1 or pid==os.getpid():
        return dict(status='ALREADY_EXITED',survivors=[],owned=[])
    pins={};identities={};root=_stat(pid)
    if root and expected_start is not None and root['start']!=expected_start:
        return dict(status='IDENTITY_CHANGED_NO_SIGNAL',survivors=[],owned=[])
    def pin(candidate, expected):
        if candidate in pins:return
        try:
            fd=_pidfd_open(candidate)
            current=_stat(candidate)
            if not current or current['start']!=expected['start']:
                os.close(fd);return
            pins[candidate]=fd;identities[candidate]=current
            _pidfd_signal(fd,signal.SIGSTOP)
        except ProcessLookupError:
            if candidate in pins:
                os.close(pins.pop(candidate));identities.pop(candidate,None)
    def send(candidate, sig):
        try:_pidfd_signal(pins[candidate],sig)
        except ProcessLookupError:pass
    try:
        if root:pin(pid,root)
        # Freeze discovered parents before the next snapshot, preventing new
        # descendants during enumeration. Detached sessions remain ancestry-owned.
        deadline=time.monotonic()+2.0
        while True:
            before=set(pins);snap=_snapshot();owned=set(pins)
            if root:owned.add(pid)
            changed=True
            while changed:
                changed=False
                for candidate,info in snap.items():
                    if candidate==os.getpid():continue
                    if info['ppid'] in owned or (include_session and info['session']==pid):
                        if candidate not in owned:owned.add(candidate);changed=True
            for candidate in sorted(owned):
                if candidate in snap:pin(candidate,snap[candidate])
            if set(pins)==before:break
            if time.monotonic()>deadline:
                raise RuntimeError('Owned process tree did not stabilize while frozen')
        for candidate in pins:send(candidate,signal.SIGTERM)
        for candidate in pins:send(candidate,signal.SIGCONT)
        def alive(candidate):
            current=_stat(candidate);old=identities[candidate]
            return bool(current and current['start']==old['start'] and current['state'] not in ('Z','X'))
        deadline=time.monotonic()+grace_seconds
        while any(alive(p) for p in pins) and time.monotonic()<deadline:time.sleep(.02)
        for candidate in pins:
            if alive(candidate):send(candidate,signal.SIGKILL)
        deadline=time.monotonic()+1.0
        while any(alive(p) for p in pins) and time.monotonic()<deadline:time.sleep(.02)
        survivors=[p for p in pins if alive(p)]
        if survivors:raise RuntimeError('Live owned descendants after cleanup: '+repr(survivors))
        return dict(status='CLEANED',survivors=survivors,owned=list(pins),
                    identities=list(identities.values()))
    finally:
        # In error cases never leave an owned process frozen.
        for candidate,fd in pins.items():
            try:_pidfd_signal(fd,signal.SIGCONT)
            except ProcessLookupError:pass
            os.close(fd)

def run_owned(*popenargs, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """subprocess.run-compatible result/exception with owned-session cleanup."""
    if sys.platform!='linux':
        return subprocess.run(*popenargs,input=input,capture_output=capture_output,
                              timeout=timeout,check=check,**kwargs)
    if input is not None:
        if kwargs.get('stdin') is not None:raise ValueError('stdin and input arguments may not both be used')
        kwargs['stdin']=subprocess.PIPE
    if capture_output:
        if kwargs.get('stdout') is not None or kwargs.get('stderr') is not None:
            raise ValueError('stdout and stderr arguments may not be used with capture_output')
        kwargs['stdout']=subprocess.PIPE;kwargs['stderr']=subprocess.PIPE
    if kwargs.get('start_new_session') is False:
        raise ValueError('Owned tool execution requires a private session')
    kwargs['start_new_session']=True
    if len(popenargs)!=1 or isinstance(popenargs[0], (str,bytes)) or kwargs.get('shell'):
        raise ValueError('Owned execution requires an explicit argument vector')
    command=list(popenargs[0])
    # Preserve launch-time OSError semantics rather than disguising a missing
    # executable as the supervisor's exit code.
    import shutil
    executable=os.fspath(command[0])
    environment=kwargs.get('env') or os.environ
    if os.path.dirname(executable):
        path=Path(executable)
        if not path.is_absolute():path=Path(kwargs.get('cwd') or Path.cwd())/path
        path.stat()
        if not os.access(path,os.X_OK) or path.is_dir():
            raise PermissionError(13,'Executable is not runnable',str(path))
    elif shutil.which(executable,path=environment.get('PATH')) is None:
        raise FileNotFoundError(2,'Executable not found',executable)
    status_read,status_write=os.pipe()
    wrapper=[sys.executable, '-m', 'split_probe_designer.process_ownership',
             '--supervise', str(os.getpid()), str(status_write), *command]
    kwargs['pass_fds']=tuple(kwargs.get('pass_fds',()))+(status_write,)
    try:
        process=subprocess.Popen(wrapper,**kwargs)
    except BaseException:
        os.close(status_read);os.close(status_write)
        raise
    os.close(status_write)
    leader_fd=_pidfd_open(process.pid)
    leader_stat=_stat(process.pid)
    leader_start=leader_stat['start'] if leader_stat else None
    try:
        try:
            stdout,stderr=process.communicate(input,timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            terminate_tree(process.pid,include_session=True,expected_start=leader_start)
            stdout,stderr=process.communicate(timeout=2)
            exc.output=stdout;exc.stderr=stderr;exc.cmd=command
            raise
        except BaseException:
            terminate_tree(process.pid,include_session=True,expected_start=leader_start)
            process.wait(timeout=2)
            raise
        wrapper_code=process.poll()
        native_status=os.read(status_read,64)
        if wrapper_code!=0 or not native_status:
            raise RuntimeError('Owned tool supervision incomplete (wrapper exit '+str(wrapper_code)+')')
        code=int(native_status)
        if check and code:raise subprocess.CalledProcessError(code,command,output=stdout,stderr=stderr)
        return subprocess.CompletedProcess(command,code,stdout,stderr)
    finally:
        # A successful wrapper can still leave a descendant in its own session.
        blocked=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
        try:
            terminate_tree(process.pid,include_session=True,expected_start=leader_start)
            process.wait(timeout=2)
        finally:
            os.close(leader_fd)
            os.close(status_read)
            signal.pthread_sigmask(signal.SIG_SETMASK,blocked)

def install_worker_signal_handlers():
    """CLI worker: route TERM/INT through normal failure evidence and finally."""
    if sys.platform!='linux':return
    import ctypes
    owner=int(os.environ.get('SPLIT_PROBE_WORKER_OWNER_PID',os.getppid()))
    if owner<=1:raise WorkerCancelled('Worker has no live owning parent')
    # QProcess workers get a private session too; an external controller may
    # already have created one. No group other than this worker's is changed.
    if os.getsid(0)!=os.getpid():os.setsid()
    def cancelled(signum, frame):
        raise WorkerCancelled('Worker cancelled by signal '+str(signum))
    signal.signal(signal.SIGTERM,cancelled)
    signal.signal(signal.SIGINT,cancelled)
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.prctl(1,int(signal.SIGTERM),0,0,0)!=0:
        raise OSError(ctypes.get_errno(),'Worker PR_SET_PDEATHSIG failed')
    if os.getppid()!=owner:
        raise WorkerCancelled('Worker owner exited before initialization')

def _supervise(parent_pid, command):
    """Linux parent-death guard; tools keep exact argv and inherit I/O.

    Installed before launching any descendant, avoiding a tool outliving a
    SIGKILL'ed CLI worker. A deliberate kill of this supervisor is outside the
    cooperative ownership contract (GUI cancellation pins the whole tree).
    """
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    previous=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
    process=None
    tool_fd=None
    tool_start=None
    def cancelled(signum,frame):
        raise WorkerCancelled('Owned tool parent exited/cancelled')
    signal.signal(signal.SIGTERM,cancelled);signal.signal(signal.SIGINT,cancelled)
    if libc.prctl(1,int(signal.SIGTERM),0,0,0)!=0:
        raise OSError(ctypes.get_errno(),'PR_SET_PDEATHSIG failed')
    if libc.prctl(36,1,0,0,0)!=0:
        raise OSError(ctypes.get_errno(),'PR_SET_CHILD_SUBREAPER failed')
    if os.getppid()!=parent_pid:return 143
    try:
        process=subprocess.Popen(command,preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK,previous))
        tool_fd=_pidfd_open(process.pid)
        tool_stat=_stat(process.pid)
        tool_start=tool_stat['start'] if tool_stat else None
        signal.pthread_sigmask(signal.SIG_SETMASK,previous)
        return process.wait()
    except WorkerCancelled:
        return 143
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
        if process is not None:
            terminate_tree(process.pid,expected_start=tool_start)
            process.wait(timeout=2)
        # Adopted grandchildren (including detached sessions) are ours, not
        # unrelated processes. Reap them before this private supervisor exits.
        for info in _snapshot().values():
            if info['ppid']==os.getpid():
                terminate_tree(info['pid'],expected_start=info['start'])
        deadline=time.monotonic()+2.0
        while True:
            try:
                child,status=os.waitpid(-1,os.WNOHANG)
            except ChildProcessError:
                break
            if child==0:
                if time.monotonic()>deadline:
                    raise RuntimeError('Owned adopted children were not reaped')
                time.sleep(.02)
        if tool_fd is not None:os.close(tool_fd)

if __name__=='__main__':
    if len(sys.argv)<5 or sys.argv[1]!='--supervise':
        raise SystemExit('Only owned Linux tool supervision is supported')
    code=_supervise(int(sys.argv[2]),sys.argv[4:])
    # Dedicated FD is not inherited by the native tool. Preserve native signal
    # return codes without manufacturing another core dump in the supervisor.
    os.write(int(sys.argv[3]),str(code).encode())
    os.close(int(sys.argv[3]))
    raise SystemExit(0)
