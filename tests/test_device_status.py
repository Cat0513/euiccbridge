import tempfile
import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.device import get_device_status


class GetDeviceStatusQmiToggleTests(unittest.TestCase):
    def setUp(self):
        self._lock_dir = tempfile.mkdtemp()
        p = patch("euiccbridge.core.device_lock.LOCK_DIR", self._lock_dir)
        p.start()
        self.addCleanup(p.stop)

        # Minimal hardware mocks so get_device_status reaches the qmi step.
        for target, value in (
            ("find_responsive_at_port", "/dev/ttyUSB7"),
            ("discover_qmi_devices", ["/dev/cdc-wdm1"]),
            ("discover_cellular_interfaces", []),
        ):
            pp = patch(f"euiccbridge.core.device.{target}", return_value=value)
            pp.start()
            self.addCleanup(pp.stop)
        # run_at returns a non-empty response for every AT command so the
        # "no AT responses" early-out doesn't trigger.
        pr = patch("euiccbridge.core.device.run_at", return_value="OK")
        pr.start()
        self.addCleanup(pr.stop)

    @patch("euiccbridge.core.device.get_qmi_status", return_value={"ok": True, "device": "/dev/cdc-wdm1"})
    def test_qmi_queried_when_enabled(self, mock_qmi):
        status = get_device_status(Config(qmi_status_enabled=True))
        self.assertTrue(status["ok"])
        mock_qmi.assert_called_once()
        self.assertEqual(status["qmi"]["device"], "/dev/cdc-wdm1")

    @patch("euiccbridge.core.device.get_qmi_status")
    def test_qmi_skipped_when_disabled(self, mock_qmi):
        # AT-only mode: no QMI call at all (that call leaks a CID on the
        # driver this mode exists to avoid), but the status is still ok with
        # the AT-derived sections present.
        status = get_device_status(Config(qmi_status_enabled=False))
        self.assertTrue(status["ok"])
        mock_qmi.assert_not_called()
        self.assertEqual(status["qmi"], {"skipped": "qmi disabled (AT-only mode)"})
        self.assertIn("radio", status)
        self.assertIn("data", status)


if __name__ == "__main__":
    unittest.main()
