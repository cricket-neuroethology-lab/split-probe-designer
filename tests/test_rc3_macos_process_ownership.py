from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from split_probe_designer.process_ownership import run_owned


def _run_qprocess_helper() -> None:
    from PyQt6.QtCore import QEventLoop, QProcess, QProcessEnvironment, QTimer
    from PyQt6.QtWidgets import QApplication
    from split_probe_designer.process_ownership import (
        mac_process_identity_is_live,
        terminate_worker_descendants_macos,
    )

    app = QApplication([])
    with tempfile.TemporaryDirectory(prefix="spd_mac_qprocess_") as directory:
        root = Path(directory)
        pid_file = root / "tool.pid"
        late_file = root / "late.txt"
        tool_code = (
            "import os,signal,time,pathlib;"
            "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
            "time.sleep(2);"
            f"pathlib.Path({str(late_file)!r}).write_text('late')"
        )
        worker_code = (
            "import sys;"
            "from split_probe_designer.process_ownership import "
            "install_worker_signal_handlers,run_owned;"
            "install_worker_signal_handlers();"
            f"run_owned([sys.executable,'-c',{tool_code!r}])"
        )
        process = QProcess()
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("SPLIT_PROBE_WORKER_OWNER_PID", str(os.getpid()))
        environment.insert("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
        process.setProcessEnvironment(environment)
        process.setProgram(sys.executable)
        process.setArguments(["-c", worker_code])
        loop = QEventLoop()
        cleanup_result = {}
        cleanup_failed = []
        worker_identity = {}

        def force_stop() -> None:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()

        def cancel_when_ready() -> None:
            if not pid_file.is_file():
                QTimer.singleShot(20, cancel_when_ready)
                return
            cleanup_result.update(terminate_worker_descendants_macos(int(process.processId())))
            worker_identity.update(next(
                item for item in cleanup_result["identities"]
                if item["pid"] == int(process.processId())
            ))
            process.terminate()
            QTimer.singleShot(3000, force_stop)

        def safety_timeout() -> None:
            pid = int(process.processId())
            if worker_identity and not mac_process_identity_is_live(
                pid, worker_identity["start"]
            ):
                process.setProcessState(QProcess.ProcessState.NotRunning)
                process.close()
                loop.quit()
                return
            cleanup_failed.append(True)
            force_stop()
            QTimer.singleShot(1000, loop.quit)

        process.finished.connect(loop.quit)
        process.start()
        if not process.waitForStarted(2000):
            raise AssertionError("QProcess worker did not start")
        QTimer.singleShot(0, cancel_when_ready)
        QTimer.singleShot(10000, safety_timeout)
        loop.exec()
        if not pid_file.is_file():
            raise AssertionError("owned tool did not start")
        tool_pid = int(pid_file.read_text())
        if cleanup_failed or cleanup_result.get("survivors") != []:
            raise AssertionError(f"cleanup failed: {cleanup_result}")
        if mac_process_identity_is_live(worker_identity["pid"], worker_identity["start"]):
            raise AssertionError("worker remains live")
        try:
            os.kill(tool_pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("owned tool remains live")
        time.sleep(2.1)
        if late_file.exists():
            raise AssertionError("owned tool wrote after cancellation")
    print("QPROCESS_MAC_OWNERSHIP_PASS")


@unittest.skipUnless(sys.platform == "darwin", "macOS process ownership")
class MacProcessOwnershipTests(unittest.TestCase):
    def test_completed_process_preserves_output_and_status(self) -> None:
        result = run_owned(
            [sys.executable, "-c", "print('owned-mac')"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "owned-mac")

    def test_timeout_cleans_term_ignoring_detached_descendant(self) -> None:
        with tempfile.TemporaryDirectory(prefix="spd_mac_owned_") as directory:
            root = Path(directory)
            pid_file = root / "child.pid"
            late_file = root / "late.txt"
            child_code = (
                "import os,signal,time,pathlib;"
                "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
                "time.sleep(2);"
                f"pathlib.Path({str(late_file)!r}).write_text('late')"
            )
            parent_code = (
                "import subprocess,sys,time;"
                f"subprocess.Popen([sys.executable,'-c',{child_code!r}],start_new_session=True);"
                "time.sleep(10)"
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                run_owned([sys.executable, "-c", parent_code], timeout=0.6)
            self.assertTrue(pid_file.is_file())
            child_pid = int(pid_file.read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(child_pid, 0)
            time.sleep(2.1)
            self.assertFalse(late_file.exists())

    def test_timeout_does_not_signal_unrelated_sibling(self) -> None:
        sibling = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(10)"])
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                run_owned(
                    [sys.executable, "-c", "import time;time.sleep(10)"],
                    timeout=0.3,
                )
            self.assertIsNone(sibling.poll())
        finally:
            sibling.send_signal(signal.SIGTERM)
            sibling.wait(timeout=2)

    def test_qprocess_stop_cleans_descendants_and_blocks_late_write(self) -> None:
        environment = dict(os.environ)
        environment["SPD_QPROCESS_HELPER"] = "1"
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve())],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("QPROCESS_MAC_OWNERSHIP_PASS", result.stdout)


if __name__ == "__main__":
    if os.environ.get("SPD_QPROCESS_HELPER") == "1":
        _run_qprocess_helper()
    else:
        unittest.main()
