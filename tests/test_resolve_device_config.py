import tempfile
import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.device import resolve_device_config
from euiccbridge.core.security import SafetyError

_DEVICE_A = {"label": "5-3", "serial": None, "usb_path": "5-3", "at_ports": ["/dev/ttyUSB3"], "qmi_devices": ["/dev/cdc-wdm0"], "interfaces": ["wwp0s3u3i4"]}
_DEVICE_B = {"label": "5-2", "serial": None, "usb_path": "5-2", "at_ports": ["/dev/ttyUSB7"], "qmi_devices": ["/dev/cdc-wdm1"], "interfaces": ["wwp0s3u2i4"]}


class ResolveDeviceConfigTests(unittest.TestCase):
    def setUp(self):
        # resolve_device_config takes a per-device lock around its hardware
        # probing step; point it at a writable tmpdir instead of the real
        # /var/lib/euiccbridge/locks (root-owned in production).
        self._lock_dir = tempfile.mkdtemp()
        self._lock_dir_patcher = patch("euiccbridge.core.device_lock.LOCK_DIR", self._lock_dir)
        self._lock_dir_patcher.start()
        self.addCleanup(self._lock_dir_patcher.stop)

    def test_already_pinned_config_short_circuits(self):
        config = Config(at_port="/dev/ttyUSB2", qmi_device="/dev/cdc-wdm0")
        with patch("euiccbridge.core.device.discover_devices") as mock_discover:
            result = resolve_device_config(config)
        mock_discover.assert_not_called()
        self.assertIs(result, config)

    @patch("euiccbridge.core.device.discover_devices", return_value=[])
    def test_no_devices_found_returns_config_unchanged(self, _discover):
        config = Config()
        result = resolve_device_config(config)
        self.assertIs(result, config)

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB3")
    @patch("euiccbridge.core.device.find_working_qmi_device_among", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A])
    def test_single_device_auto_selected(self, _discover, _qmi, _at):
        result = resolve_device_config(Config())
        self.assertEqual(result.at_port, "/dev/ttyUSB3")
        self.assertEqual(result.qmi_device, "/dev/cdc-wdm0")
        self.assertEqual(result.interface, "wwp0s3u3i4")
        self.assertEqual(result.lpac_at_device, "/dev/ttyUSB3")
        self.assertEqual(result.lpac_qmi_device, "/dev/cdc-wdm0")

    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_multiple_devices_no_selector_raises(self, _discover):
        with self.assertRaises(SafetyError):
            resolve_device_config(Config())

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.device.find_working_qmi_device_among", return_value="/dev/cdc-wdm1")
    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_explicit_device_selector_picks_the_right_one(self, _discover, _qmi, _at):
        result = resolve_device_config(Config(), device="5-2")
        self.assertEqual(result.at_port, "/dev/ttyUSB7")
        self.assertEqual(result.qmi_device, "/dev/cdc-wdm1")
        self.assertEqual(result.interface, "wwp0s3u2i4")

    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_unknown_device_selector_raises(self, _discover):
        with self.assertRaises(SafetyError):
            resolve_device_config(Config(), device="does-not-exist")

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.device.find_working_qmi_device_among", return_value="/dev/cdc-wdm1")
    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_default_device_from_config_used_when_no_explicit_selector(self, _discover, _qmi, _at):
        result = resolve_device_config(Config(default_device="5-2"))
        self.assertEqual(result.at_port, "/dev/ttyUSB7")

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.device.find_working_qmi_device_among", return_value="/dev/cdc-wdm1")
    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_explicit_device_overrides_default_device(self, _discover, _qmi, _at):
        result = resolve_device_config(Config(default_device="5-3"), device="5-2")
        self.assertEqual(result.at_port, "/dev/ttyUSB7")

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.device.find_working_qmi_device_among")
    @patch("euiccbridge.core.device.discover_devices", return_value=[_DEVICE_A, _DEVICE_B])
    def test_single_qmi_node_skips_the_probe(self, _discover, mock_qmi_probe, _at):
        # Regression: a device with exactly one QMI node must be pinned to it
        # WITHOUT calling the qmicli working-probe. The probe leaks a QMI CID
        # on firmware whose client-release hangs (qmi_wwan_q EC25 units), and
        # resolve_device_config runs every sms-sync cycle -- so probing here
        # slowly wedged the modem's QMI even though SMS never needs QMI. With a
        # single candidate there's nothing to pick, so the probe must be skipped.
        result = resolve_device_config(Config(), device="5-2")
        self.assertEqual(result.qmi_device, "/dev/cdc-wdm1")  # device B's own node
        self.assertEqual(result.lpac_qmi_device, "/dev/cdc-wdm1")
        mock_qmi_probe.assert_not_called()

    @patch("euiccbridge.core.device.find_responsive_port_among", return_value="/dev/ttyUSB9")
    @patch("euiccbridge.core.device.find_working_qmi_device_among", return_value=None)
    @patch("euiccbridge.core.device.discover_devices")
    def test_multi_qmi_node_probe_failure_falls_back_to_first_own_node(self, mock_discover, _qmi, _at):
        # When a device genuinely has multiple QMI candidates, we probe -- but
        # a probe failure must still fall back to one of the device's OWN nodes,
        # never None (which let a system-wide scan cross into another device).
        multi = {
            "label": "9-9", "serial": None, "usb_path": "9-9",
            "at_ports": ["/dev/ttyUSB9"], "qmi_devices": ["/dev/cdc-wdm8", "/dev/cdc-wdm9"], "interfaces": [],
        }
        mock_discover.return_value = [multi]
        result = resolve_device_config(Config(), device="9-9")
        self.assertEqual(result.qmi_device, "/dev/cdc-wdm8")  # first of the device's own candidates


if __name__ == "__main__":
    unittest.main()
