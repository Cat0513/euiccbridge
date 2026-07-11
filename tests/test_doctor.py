import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.doctor import run_doctor
from euiccbridge.core.runner import CommandResult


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
    def test_all_checks_pass(
        self, _access, _ports, _at_port, _qmi_devs, _qmi_working, _cmd_exists, mock_run_lpac, _euid, _vohive
    ):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=0, stdout="{}", stderr="")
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
    def test_permission_denied_at_port(self, _access, _ports, _at_port, _qmi_devs, _qmi_working, mock_run_lpac, _cmd_exists):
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


if __name__ == "__main__":
    unittest.main()
