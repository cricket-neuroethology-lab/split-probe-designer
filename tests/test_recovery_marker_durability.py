import os
import unittest
from unittest.mock import patch
from split_probe_designer import portable_snapshot as ps
try:
    from . import test_capture_commit_recovery as recovery
except ImportError:
    import test_capture_commit_recovery as recovery

class MarkerDurabilityTests(unittest.TestCase):
    setUp = recovery.CommitRecoveryTests.setUp
    publish = recovery.CommitRecoveryTests.publish
    recover = recovery.CommitRecoveryTests.recover
    valid = recovery.CommitRecoveryTests.valid
    state = recovery.CommitRecoveryTests.state
    prepared_pending = recovery.CommitRecoveryTests.prepared_pending

    def marker(self, state):
        if state == "final":
            self.publish()
            return self.root / "COMPLETE.json"
        self.prepared_pending()
        pending = self.root / ".complete.pending"
        if state == "linked":
            os.link(pending, self.root / "COMPLETE.json")
        return pending

    def check_sync(self, state, fail=False):
        marker = self.marker(state)
        identity = (marker.stat().st_dev, marker.stat().st_ino)
        real = os.fsync
        seen = []
        def sync(fd):
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) == identity:
                seen.append(identity)
                if fail:
                    raise OSError("EXACT_MARKER_FSYNC_FAILED")
            return real(fd)
        with patch.object(ps.os, "fsync", side_effect=sync):
            if fail:
                with self.assertRaises(OSError) as caught:
                    self.recover()
                if state == "final":
                    self.assertIsInstance(caught.exception, ps.CapturePublicationOutcome)
                    self.assertTrue(caught.exception.committed)
                    self.assertEqual(caught.exception.durability, "UNCONFIRMED")
                self.assertTrue(marker.exists())
            else:
                self.assertEqual(self.recover(), self.root)
                self.valid()
        self.assertEqual(seen, [identity])

    def test_pending_exact_inode_synced(self): self.check_sync("pending")
    def test_linked_exact_inode_synced(self): self.check_sync("linked")
    def test_final_exact_inode_synced(self): self.check_sync("final")
    def test_pending_marker_sync_failure_no_success(self): self.check_sync("pending", True)
    def test_linked_marker_sync_failure_no_success(self): self.check_sync("linked", True)
    def test_final_marker_sync_failure_preserves_commit(self): self.check_sync("final", True)

    def test_initial_marker_fsync_failure_recovery_syncs_same_inode(self):
        real_open, real_sync = os.open, os.fsync
        owned = []
        def opening(name, *args, **kwargs):
            fd = real_open(name, *args, **kwargs)
            if name == ".complete.pending": owned.append(fd)
            return fd
        def failing(fd):
            if fd in owned: raise OSError("INITIAL_MARKER_FSYNC_FAILED")
            return real_sync(fd)
        with patch.object(ps.os, "open", side_effect=opening), patch.object(ps.os, "fsync", side_effect=failing):
            with self.assertRaisesRegex(OSError, "INITIAL_MARKER_FSYNC_FAILED"):
                self.publish()
        marker = self.root / ".complete.pending"
        inode = marker.stat().st_ino
        seen = []
        def observing(fd):
            if os.fstat(fd).st_ino == inode: seen.append(inode)
            return real_sync(fd)
        with patch.object(ps.os, "fsync", side_effect=observing): self.recover()
        self.assertEqual(seen, [inode])
        self.valid()

    def test_marker_replaced_before_sync_refuses(self):
        marker = self.marker("pending")
        real = ps._recovery_marker
        def reading(child, name, expected, **kwargs):
            if kwargs.get("sync_identity"):
                old = marker.with_name("old-marker")
                marker.rename(old)
                marker.write_bytes(old.read_bytes())
            return real(child, name, expected, **kwargs)
        with patch.object(ps, "_recovery_marker", side_effect=reading):
            with self.assertRaisesRegex(ps.SnapshotError, "OWNERSHIP_CHANGED"): self.recover()
        self.assertFalse((self.root / "COMPLETE.json").exists())

if __name__ == "__main__": unittest.main()

