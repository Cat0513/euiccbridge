import stat
import tempfile
import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.doctor import _check_qmi, run_doctor
from euiccbridge.core.runner import CommandResult


class CheckQmiAtOnlyModeTests(unittest.TestCase):
    @patch("euiccbridge.core.doctor.discover_working_qmi_device")
    @patch("euiccbridge.core.doctor.discover_qmi_devices")
    def test_qmi_check_skipped_without_probing_when_disabled(self, mock_discover, mock_working):
        # AT-only mode: the check must pass without probing QMI at all (the
        # probe leaks a CID on the driver this mode avoids).
        result = _check_qmi(Config(qmi_status_enabled=False))
        self.assertEqual(result["status"], "pass")
        self.assertIn("AT-only", result["detail"])
        mock_discover.assert_not_called()
        mock_working.assert_not_called()

# doctor's hardware-touching checks take a per-device lock; point it at a
# writable tmpdir instead of /var/lib/euiccbridge/locks (root-owned in
# production) for the whole module.
_lock_dir = tempfile.mkdtemp()
_lock_dir_patcher = patch("euiccbridge.core.device_lock.LOCK_DIR", _lock_dir)


def setUpModule():
    _lock_dir_patcher.start()


def tearDownModule():
    _lock_dir_patcher.stop()


def _by_check(result: dict, name: str) -> dict:
    return next(c for c in result["checks"] if c["check"] == name)


class DoctorHealthyTests(unittest.TestCase):
    @patch("euiccbridge.core.doctor._check_vohive", return_value={"check": "vohive", "status": "pass", "detail": "", "hint": None})
    @patch("euiccbridge.core.doctor.os.geteuid", return_value=0)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    @patch("euiccbridge.core.doctor.os.stat")
    @patch("euiccbridge.core.doctor._read_raw_ip", return_value="Y")
    @patch("euiccbridge.core.doctor.discover_cellular_interfaces", return_value=["wwan0"])
    @patch("euiccbridge.core.doctor.discover_devices", return_value=[{"label": "1-1", "serial": None, "usb_path": "1-1", "at_ports": ["/dev/ttyUSB2"], "qmi_devices": ["/dev/cdc-wdm0"], "interfaces": ["wwan0"]}])
    def test_all_checks_pass(
        self, _devices, _ifaces, _raw_ip, mock_stat, _access, _ports, _at_port, _qmi_devs, _qmi_working, _cmd_exists, mock_run_lpac, _euid, _vohive
    ):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=0, stdout="{}", stderr="")
        mock_stat.return_value.st_mode = stat.S_IFCHR
        result = run_doctor(Config())
        self.assertTrue(result["ok"])
        self.assertTrue(all(c["status"] == "pass" for c in result["checks"]))


class DoctorFailureTests(unittest.TestCase):
    @patch("euiccbridge.core.doctor.command_exists", return_value=False)
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    def test_missing_lpac_binary(self, _access, _ports, _at_port, _qmi_devs, _qmi_working, _cmd_exists):
        result = run_doctor(Config())
        self.assertFalse(result["ok"])
        lpac_check = _by_check(result, "lpac")
        self.assertEqual(lpac_check["status"], "fail")
        backend_check = _by_check(result, "lpac_backend")
        self.assertEqual(backend_check["status"], "warn")  # skipped, not a false pass

    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    def test_missing_qmi_device(self, _access, _ports, _at_port, _qmi_devs, mock_run_lpac, _cmd_exists):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=0, stdout="{}", stderr="")
        result = run_doctor(Config())
        self.assertFalse(result["ok"])
        qmi_check = _by_check(result, "qmi_device")
        self.assertEqual(qmi_check["status"], "fail")
        self.assertIn("no /dev/cdc-wdm", qmi_check["detail"])

    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=False)
    @patch("euiccbridge.core.doctor.discover_devices", return_value=[{"label": "1-1", "serial": None, "usb_path": "1-1", "at_ports": ["/dev/ttyUSB2"], "qmi_devices": ["/dev/cdc-wdm0"], "interfaces": []}])
    def test_permission_denied_at_port(self, _devices, _access, _ports, _at_port, _qmi_devs, _qmi_working, mock_run_lpac, _cmd_exists):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=0, stdout="{}", stderr="")
        result = run_doctor(Config())
        at_check = _by_check(result, "at_port")
        self.assertEqual(at_check["status"], "warn")
        self.assertIn("dialout", at_check["hint"])
        # a "warn" alone shouldn't fail the overall doctor run
        self.assertTrue(result["ok"])

    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    def test_no_at_ports_found_at_all(self, _ports):
        result = run_doctor(Config())
        at_check = _by_check(result, "at_port")
        self.assertEqual(at_check["status"], "fail")
        self.assertFalse(result["ok"])

    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    def test_lpac_backend_failure(self, _access, _ports, _at_port, _qmi_devs, _qmi_working, mock_run_lpac, _cmd_exists):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=1, stdout="", stderr="no reader found")
        result = run_doctor(Config())
        self.assertFalse(result["ok"])
        backend_check = _by_check(result, "lpac_backend")
        self.assertEqual(backend_check["status"], "fail")
        self.assertIn("no reader found", backend_check["detail"])

    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    def test_lpac_backend_warns_when_no_euicc_present(self, _access, _ports, _at_port, _qmi_devs, _qmi_working, mock_run_lpac, _cmd_exists):
        mock_run_lpac.return_value = CommandResult(
            args=["lpac"], returncode=255, stdout="",
            stderr="error: open logical channel operation failed: QMI protocol error (80): 'SimFileNotFound'",
        )
        result = run_doctor(Config())
        backend_check = _by_check(result, "lpac_backend")
        self.assertEqual(backend_check["status"], "warn")
        self.assertIn("no eUICC detected", backend_check["detail"])

    @patch("euiccbridge.core.doctor.run_command")
    @patch("euiccbridge.core.doctor.command_exists", return_value=True)
    @patch("euiccbridge.core.esim._run_lpac")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.doctor.os.access", return_value=True)
    def test_vohive_active_is_a_warning_not_a_failure(
        self, _access, _ports, _at_port, _qmi_devs, _qmi_working, mock_run_lpac, _cmd_exists, mock_run_command
    ):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=0, stdout="{}", stderr="")
        mock_run_command.return_value = CommandResult(args=["systemctl"], returncode=0, stdout="active\n", stderr="")
        result = run_doctor(Config())
        vohive_check = _by_check(result, "vohive")
        self.assertEqual(vohive_check["status"], "warn")
        self.assertIn("stop", vohive_check["hint"])

    @patch("euiccbridge.core.doctor.os.stat")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    def test_device_node_corrupted_into_regular_file(self, _ports, _at_port, _qmi_devs, _qmi_working, mock_stat):
        """The real failure mode this check exists for: USB re-enumeration
        corrupted a device path into a plain regular file. stat succeeds
        (the path exists) but it's not a character device."""
        mock_stat.return_value.st_mode = stat.S_IFREG
        result = run_doctor(Config())
        self.assertFalse(result["ok"])
        check = _by_check(result, "device_node_types")
        self.assertEqual(check["status"], "fail")
        self.assertIn("/dev/ttyUSB2", check["detail"])

    @patch("euiccbridge.core.doctor.os.stat")
    @patch("euiccbridge.core.doctor.discover_working_qmi_device", return_value="/dev/cdc-wdm0")
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.doctor.find_responsive_at_port", return_value="/dev/ttyUSB2")
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=["/dev/ttyUSB2"])
    def test_device_node_types_pass_when_char_devices(self, _ports, _at_port, _qmi_devs, _qmi_working, mock_stat):
        mock_stat.return_value.st_mode = stat.S_IFCHR
        result = run_doctor(Config())
        check = _by_check(result, "device_node_types")
        self.assertEqual(check["status"], "pass")

    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    def test_device_node_types_warn_when_nothing_to_check(self, _qmi_devs, _ports):
        result = run_doctor(Config())
        check = _by_check(result, "device_node_types")
        self.assertEqual(check["status"], "warn")

    @patch("euiccbridge.core.doctor._read_raw_ip", return_value="N")
    @patch("euiccbridge.core.doctor.discover_cellular_interfaces", return_value=["wwp0s3u3i4"])
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    def test_qmi_raw_ip_warns_when_ethernet_mode(self, _qmi_devs, _ports, _ifaces, _raw_ip):
        result = run_doctor(Config())
        check = _by_check(result, "qmi_raw_ip")
        self.assertEqual(check["status"], "warn")
        self.assertIn("wwp0s3u3i4", check["detail"])
        self.assertIn("udev", check["hint"])
        # a warn here shouldn't fail the overall doctor run on its own
        self.assertNotIn("qmi_raw_ip", [c["check"] for c in result["checks"] if c["status"] == "fail"])

    @patch("euiccbridge.core.doctor._read_raw_ip", return_value="Y")
    @patch("euiccbridge.core.doctor.discover_cellular_interfaces", return_value=["wwp0s3u3i4"])
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    def test_qmi_raw_ip_pass_when_raw_ip_mode(self, _qmi_devs, _ports, _ifaces, _raw_ip):
        result = run_doctor(Config())
        check = _by_check(result, "qmi_raw_ip")
        self.assertEqual(check["status"], "pass")

    @patch("euiccbridge.core.doctor.discover_cellular_interfaces", return_value=[])
    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    def test_qmi_raw_ip_warn_when_no_interfaces(self, _qmi_devs, _ports, _ifaces):
        result = run_doctor(Config())
        check = _by_check(result, "qmi_raw_ip")
        self.assertEqual(check["status"], "warn")

    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    @patch("euiccbridge.core.doctor.discover_devices")
    def test_device_ambiguity_fails_when_multiple_devices_unpinned(self, mock_discover, _qmi_devs, _ports):
        mock_discover.return_value = [
            {"label": "5-2", "serial": None, "usb_path": "5-2", "at_ports": [], "qmi_devices": [], "interfaces": []},
            {"label": "5-3", "serial": None, "usb_path": "5-3", "at_ports": [], "qmi_devices": [], "interfaces": []},
        ]
        result = run_doctor(Config())
        check = _by_check(result, "device_ambiguity")
        self.assertEqual(check["status"], "fail")
        self.assertIn("5-2", check["detail"])
        self.assertIn("5-3", check["detail"])
        self.assertFalse(result["ok"])

    @patch("euiccbridge.core.doctor.discover_devices")
    def test_device_ambiguity_passes_when_pinned(self, mock_discover):
        mock_discover.return_value = [
            {"label": "5-2", "serial": None, "usb_path": "5-2", "at_ports": [], "qmi_devices": [], "interfaces": []},
            {"label": "5-3", "serial": None, "usb_path": "5-3", "at_ports": [], "qmi_devices": [], "interfaces": []},
        ]
        config = Config(at_port="/dev/ttyUSB3", qmi_device="/dev/cdc-wdm0")
        result = run_doctor(config)
        check = _by_check(result, "device_ambiguity")
        self.assertEqual(check["status"], "pass")
        # pinned means discover_devices shouldn't even need to be consulted
        mock_discover.assert_not_called()

    @patch("euiccbridge.core.doctor.discover_at_ports", return_value=[])
    @patch("euiccbridge.core.doctor.discover_qmi_devices", return_value=[])
    @patch("euiccbridge.core.doctor.discover_devices", return_value=[])
    def test_device_ambiguity_passes_when_no_devices_found(self, _discover, _qmi_devs, _ports):
        result = run_doctor(Config())
        check = _by_check(result, "device_ambiguity")
        self.assertEqual(check["status"], "pass")


if __name__ == "__main__":
    unittest.main()
