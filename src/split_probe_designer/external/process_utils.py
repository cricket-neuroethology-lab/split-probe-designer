from __future__ import annotations

# [P0011] begin
import os
import logging
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Mapping, Sequence


# No slots=True: this module is imported by scripts/audit_runtime_environment.py,
# which must run under whatever bootstrap python3 is found (e.g. macOS's
# system /usr/bin/python3, which can be older than 3.10 and lacks the
# dataclass slots= kwarg) before the conda env is confirmed to exist.
@dataclass
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def combined_output(self) -> str:
        text = "\n".join(part for part in (self.stdout.strip(), self.stderr.strip()) if part).strip()
        return text


class OperationCancelled(RuntimeError):
    """Raised when an owned external-tool operation is cancelled."""


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen] = set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            _terminate_owned_process(process)

    def check(self) -> None:
        if self.cancelled:
            raise OperationCancelled("External-tool operation was cancelled.")

    def register(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.add(process)
        if self.cancelled:
            _terminate_owned_process(process)

    def unregister(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.discard(process)


_ACTIVE_CANCELLATION_TOKEN: ContextVar[CancellationToken | None] = ContextVar(
    "external_tool_cancellation_token", default=None
)


@contextmanager
def cancellation_scope(token: CancellationToken):
    handle = _ACTIVE_CANCELLATION_TOKEN.set(token)
    try:
        yield
    finally:
        _ACTIVE_CANCELLATION_TOKEN.reset(handle)


def _terminate_owned_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=2)
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (OSError, ProcessLookupError):
            pass
        try:
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            logging.getLogger(__name__).warning("Owned external process could not be reaped cleanly")
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError as exc:
                    logging.getLogger(__name__).warning("Failed to close owned process pipe: %s", exc)


def run_command(
    args: Sequence[str],
    timeout_sec: int = 20,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    merged_env = os.environ.copy()
    if env:
        merged_env.update({str(key): str(value) for key, value in env.items()})

    token = _ACTIVE_CANCELLATION_TOKEN.get()
    if token is not None:
        token.check()

    process = subprocess.Popen(
        list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=merged_env,
        start_new_session=(os.name == "posix"),
    )
    if token is not None:
        token.register(process)
    started = time.monotonic()
    try:
        while True:
            if token is not None:
                token.check()
            remaining = float(timeout_sec) - (time.monotonic() - started)
            if remaining <= 0:
                _terminate_owned_process(process)
                raise subprocess.TimeoutExpired(list(args), timeout_sec)
            try:
                stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        if token is not None:
            token.unregister(process)
        if process.poll() is not None:
            try:
                process.communicate(timeout=0)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
    return ProcessResult(
        returncode=int(process.returncode),
        stdout=stdout or "",
        stderr=stderr or "",
    )
# [P0011] end
