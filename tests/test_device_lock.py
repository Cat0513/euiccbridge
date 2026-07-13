import fcntl
import os
import tempfile
import unittest
from unittest.mock import patch

from euiccbridge.core.device_lock import _lock_path, device_lock, lock_key_for_config
from euiccbridge.core.security import SafetyError


class DeviceLockTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self._patcher = patch("euiccbridge.core.device_lock.LOCK_DIR", self.tmpdir)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def test_acquire_and_release_is_uncontended(self):
        with device_lock("5-3"):
            pass  # should not raise, should not hang

    def test_lock_file_is_created_and_sanitized(self):
        with device_lock("/dev/ttyUSB3"):
            pass
        path = _lock_path("/dev/ttyUSB3")
        self.assertTrue(os.path.exists(path))
        self.assertNotIn("/dev/", os.path.basename(path))

    def test_none_key_is_a_noop_and_creates_no_file(self):
        with device_lock(None):
            pass
        self.assertEqual(os.listdir(self.tmpdir), [])

    def test_sequential_acquisitions_do_not_deadlock(self):
        for _ in range(3):
            with device_lock("5-2"):
                pass

    def test_different_keys_do_not_contend(self):
        # holding one device's lock shouldn't block acquiring a different device's lock
        with device_lock("5-2"):
            with device_lock("5-3", timeout=0.5):
                pass  # should not raise/timeout -- independent locks

    def test_raises_safety_error_when_still_held_past_timeout(self):
        # simulate "another process" holding the lock via a second, independent fd
        path = _lock_path("5-3")
        holder_fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(holder_fd, fcntl.LOCK_EX)
        try:
            with self.assertRaises(SafetyError):
                with device_lock("5-3", timeout=0.3):
                    pass
        finally:
            fcntl.flock(holder_fd, fcntl.LOCK_UN)
            os.close(holder_fd)

    def test_succeeds_once_other_holder_releases_before_timeout(self):
        path = _lock_path("5-3")
        holder_fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(holder_fd, fcntl.LOCK_EX)

        import threading

        def release_soon():
            import time

            time.sleep(0.2)
            fcntl.flock(holder_fd, fcntl.LOCK_UN)
            os.close(holder_fd)

        threading.Thread(target=release_soon).start()
        with device_lock("5-3", timeout=2.0):
            pass  # should succeed once the other holder releases

    def test_lock_released_even_if_body_raises(self):
        with self.assertRaises(ValueError):
            with device_lock("5-3"):
                raise ValueError("boom")
        # lock must be free again afterward
        with device_lock("5-3", timeout=0.5):
            pass


class LockKeyForConfigTests(unittest.TestCase):
    def test_prefers_device_label(self):
        config = _FakeConfig(device_label="5-3", at_port="/dev/ttyUSB3", qmi_device="/dev/cdc-wdm0")
        self.assertEqual(lock_key_for_config(config), "5-3")

    def test_falls_back_to_at_port(self):
        config = _FakeConfig(device_label=None, at_port="/dev/ttyUSB3", qmi_device="/dev/cdc-wdm0")
        self.assertEqual(lock_key_for_config(config), "/dev/ttyUSB3")

    def test_falls_back_to_qmi_device(self):
        config = _FakeConfig(device_label=None, at_port=None, qmi_device="/dev/cdc-wdm0")
        self.assertEqual(lock_key_for_config(config), "/dev/cdc-wdm0")

    def test_none_when_nothing_known(self):
        config = _FakeConfig(device_label=None, at_port=None, qmi_device=None)
        self.assertIsNone(lock_key_for_config(config))


class _FakeConfig:
    def __init__(self, device_label, at_port, qmi_device):
        self.device_label = device_label
        self.at_port = at_port
        self.qmi_device = qmi_device


if __name__ == "__main__":
    unittest.main()
