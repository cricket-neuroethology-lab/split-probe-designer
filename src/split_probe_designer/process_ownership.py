"""Bounded cleanup of an owned process tree on Linux and macOS.

Linux uses pidfds; macOS uses launch-time identities plus observed ancestry.
Both freeze before final discovery, then use graceful TERM/CONT and bounded
KILL. No global process-name matching is used.
"""
from __future__ import annotations
import os
import logging
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

def _close_owned_pipes(process):
    """Close Popen-owned streams without hiding the original failure."""
    for name in ('stdin', 'stdout', 'stderr'):
        stream = getattr(process, name, None)
        if stream is not None:
            try:
                stream.close()
            except OSError as error:
                logging.getLogger(__name__).warning('Failed to close owned process %s: %s', name, error)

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

def _terminate_tree_linux(pid, *, grace_seconds=1.0, include_session=False, expected_start=None):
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

def _mac_snapshot():
    """Return a Darwin process snapshot with stable launch-time identities."""
    result=subprocess.run(
        ['/bin/ps','-axo','pid=,ppid=,pgid=,lstart=,state='],
        check=True,capture_output=True,text=True,
    )
    snapshot={}
    for line in result.stdout.splitlines():
        fields=line.split()
        if len(fields)<9:continue
        try:
            pid=int(fields[0]);ppid=int(fields[1]);group=int(fields[2])
            session=os.getsid(pid)
        except (OSError,ValueError,ProcessLookupError):
            continue
        snapshot[pid]=dict(
            pid=pid,ppid=ppid,group=group,session=session,
            start=' '.join(fields[3:8]),state=fields[8],
        )
    return snapshot

def _mac_stat(pid):
    return _mac_snapshot().get(pid)

def process_start_identity(pid):
    """Return the platform-specific launch identity used for owned cleanup."""
    if sys.platform=='linux':
        info=_stat(pid)
        return info['start'] if info else None
    if sys.platform=='darwin':
        info=_mac_stat(pid)
        return info['start'] if info else None
    raise RuntimeError('Owned process identity unavailable on '+sys.platform)

def _mac_identity_matches(pid, identity, snapshot=None):
    current=(snapshot or _mac_snapshot()).get(pid)
    return bool(current and current['start']==identity['start'])

class _MacDescendantTracker:
    """Track owned descendants while their ancestry is still observable."""
    def __init__(self,pid,*,include_session):
        self.pid=pid
        self.include_session=include_session
        self.identities={}
        self._stop=threading.Event()
        self._thread=threading.Thread(target=self._run,daemon=True)

    def _scan(self):
        snapshot=_mac_snapshot()
        root=snapshot.get(self.pid)
        if root:self.identities.setdefault(self.pid,root)
        owned={pid for pid,identity in self.identities.items()
               if _mac_identity_matches(pid,identity,snapshot)}
        root_session=(root or self.identities.get(self.pid) or {}).get('session')
        changed=True
        while changed:
            changed=False
            for pid,info in snapshot.items():
                if pid==os.getpid():continue
                if info['ppid'] in owned or (
                    self.include_session and root_session is not None and
                    info['session']==root_session
                ):
                    if pid not in owned:
                        owned.add(pid);changed=True
        for pid in owned:
            self.identities.setdefault(pid,snapshot[pid])

    def _run(self):
        while not self._stop.wait(.02):
            try:self._scan()
            except (OSError,subprocess.SubprocessError):pass

    def start(self):
        self._scan();self._thread.start()

    def stop(self):
        self._stop.set();self._thread.join(timeout=1.0)
        self._scan()

def _terminate_tree_macos(pid, *, grace_seconds=1.0, include_session=False,
                           expected_start=None, known_identities=None,
                           preserve_root=False):
    """Bounded Darwin cleanup scoped to observed ancestry/private session."""
    if type(pid) is not int or pid<=1 or pid==os.getpid():
        return dict(status='ALREADY_EXITED',survivors=[],owned=[])
    snapshot=_mac_snapshot();root=snapshot.get(pid)
    if root and expected_start is not None and root['start']!=expected_start:
        return dict(status='IDENTITY_CHANGED_NO_SIGNAL',survivors=[],owned=[])
    identities=dict(known_identities or {})
    if root:identities.setdefault(pid,root)
    if not identities:
        return dict(status='ALREADY_EXITED',survivors=[],owned=[])
    root_session=(root or identities.get(pid) or {}).get('session')
    frozen=set()
    try:
        deadline=time.monotonic()+2.0
        while True:
            snapshot=_mac_snapshot()
            owned={candidate for candidate,identity in identities.items()
                   if _mac_identity_matches(candidate,identity,snapshot)}
            changed=True
            while changed:
                changed=False
                for candidate,info in snapshot.items():
                    if candidate==os.getpid():continue
                    if info['ppid'] in owned or (
                        include_session and root_session is not None and
                        info['session']==root_session
                    ):
                        if candidate not in owned:
                            identities[candidate]=info
                            owned.add(candidate);changed=True
            before=set(frozen)
            for candidate in sorted(owned):
                if candidate in frozen:continue
                if not _mac_identity_matches(candidate,identities[candidate],snapshot):continue
                try:os.kill(candidate,signal.SIGSTOP);frozen.add(candidate)
                except ProcessLookupError:pass
            if frozen==before:break
            if time.monotonic()>deadline:
                raise RuntimeError('Owned Darwin process tree did not stabilize while frozen')
        targets=frozen-{pid} if preserve_root else set(frozen)
        def send_all(candidates,sig):
            current=_mac_snapshot()
            for candidate in candidates:
                if _mac_identity_matches(candidate,identities[candidate],current):
                    try:os.kill(candidate,sig)
                    except ProcessLookupError:pass
        def alive_set(candidates):
            current=_mac_snapshot()
            return {
                candidate for candidate in candidates
                if candidate in current
                and current[candidate]['start']==identities[candidate]['start']
                and current[candidate]['state'][:1] not in ('Z','X')
            }
        send_all(targets,signal.SIGTERM)
        send_all(targets,signal.SIGCONT)
        deadline=time.monotonic()+grace_seconds
        alive=alive_set(targets)
        while alive and time.monotonic()<deadline:
            time.sleep(.02)
            alive=alive_set(targets)
        send_all(alive,signal.SIGKILL)
        deadline=time.monotonic()+1.0
        alive=alive_set(targets)
        while alive and time.monotonic()<deadline:
            time.sleep(.02)
            alive=alive_set(targets)
        survivors=sorted(alive)
        if survivors:raise RuntimeError('Live owned Darwin descendants after cleanup: '+repr(survivors))
        return dict(status='CLEANED',survivors=[],owned=sorted(frozen),
                    identities=[identities[candidate] for candidate in sorted(frozen)])
    finally:
        current=_mac_snapshot()
        for candidate in frozen:
            try:
                if _mac_identity_matches(candidate,identities[candidate],current):
                    os.kill(candidate,signal.SIGCONT)
            except ProcessLookupError:pass

def terminate_tree(pid, *, grace_seconds=1.0, include_session=False, expected_start=None):
    if sys.platform=='linux':
        return _terminate_tree_linux(
            pid,grace_seconds=grace_seconds,include_session=include_session,
            expected_start=expected_start,
        )
    if sys.platform=='darwin':
        return _terminate_tree_macos(
            pid,grace_seconds=grace_seconds,include_session=include_session,
            expected_start=expected_start,
        )
    raise RuntimeError('Owned process-tree cleanup unavailable on '+sys.platform)

def terminate_worker_descendants_macos(pid, *, grace_seconds=1.0):
    """Freeze a Darwin worker and clean its descendants before QProcess stops it."""
    if sys.platform!='darwin':
        raise RuntimeError('Darwin worker cleanup requested on '+sys.platform)
    return _terminate_tree_macos(
        pid,grace_seconds=grace_seconds,preserve_root=True,
    )

def mac_process_identity_is_live(pid, expected_start):
    """Check a Darwin PID without accepting a recycled or zombie identity."""
    if sys.platform!='darwin':
        raise RuntimeError('Darwin process identity requested on '+sys.platform)
    current=_mac_stat(pid)
    return bool(current and current['start']==expected_start
                and current['state'][:1] not in ('Z','X'))

def _run_owned_macos(*popenargs,input=None,capture_output=False,timeout=None,
                     check=False,**kwargs):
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
    if len(popenargs)!=1 or isinstance(popenargs[0],(str,bytes)) or kwargs.get('shell'):
        raise ValueError('Owned execution requires an explicit argument vector')
    command=list(popenargs[0])
    process=subprocess.Popen(command,**kwargs)
    tracker=_MacDescendantTracker(process.pid,include_session=True)
    try:
        tracker.start()
    except BaseException:
        try:
            process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as cleanup_error:
            logging.getLogger(__name__).warning('Owned child cleanup after tracker failure: %s', cleanup_error)
        finally:
            _close_owned_pipes(process)
        raise
    try:
        try:
            stdout,stderr=process.communicate(input,timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            tracker.stop()
            _terminate_tree_macos(process.pid,include_session=True,
                                  known_identities=tracker.identities)
            stdout,stderr=process.communicate(timeout=2)
            exc.output=stdout;exc.stderr=stderr;exc.cmd=command
            raise
        except BaseException:
            tracker.stop()
            _terminate_tree_macos(process.pid,include_session=True,
                                  known_identities=tracker.identities)
            process.wait(timeout=2)
            raise
        if check and process.returncode:
            raise subprocess.CalledProcessError(process.returncode,command,output=stdout,stderr=stderr)
        return subprocess.CompletedProcess(command,process.returncode,stdout,stderr)
    finally:
        try:
            if tracker._thread.is_alive():tracker.stop()
            _terminate_tree_macos(process.pid,include_session=True,
                                  known_identities=tracker.identities)
            if process.poll() is None:process.wait(timeout=2)
        finally:
            _close_owned_pipes(process)

def run_owned(*popenargs, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """subprocess.run-compatible result/exception with owned-session cleanup."""
    if sys.platform=='darwin':
        return _run_owned_macos(
            *popenargs,input=input,capture_output=capture_output,timeout=timeout,
            check=check,**kwargs,
        )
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
    if sys.platform=='darwin':
        owner=int(os.environ.get('SPLIT_PROBE_WORKER_OWNER_PID',os.getppid()))
        if owner<=1:raise WorkerCancelled('Worker has no live owning parent')
        def cancelled(signum,frame):
            raise WorkerCancelled('Worker cancelled by signal '+str(signum))
        signal.signal(signal.SIGTERM,cancelled)
        signal.signal(signal.SIGINT,cancelled)
        if os.getppid()!=owner:
            raise WorkerCancelled('Worker owner exited before initialization')
        return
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
