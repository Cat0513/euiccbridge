import unittest
from unittest.mock import patch

from euiccbridge.core.data import _interface_is_up, diagnose_data_connection, test_interface_connectivity
from euiccbridge.core.runner import CommandResult


def _fake_status(
    ok: bool = True,
    eps_label: str = "registered_roaming",
    apn: str = "internet",
    pdp_active: bool = True,
    pdp_address: str = "10.1.2.3",
    interfaces=("wwp0s3u3i4",),
) -> dict:
    return {
        "ok": ok,
        "radio": {"eps_registration": {"label": eps_label}},
        "data": {"apn": apn, "pdp_active": pdp_active, "pdp_address": pdp_address},
        "interfaces": list(interfaces),
    }


class DiagnoseDataConnectionTests(unittest.TestCase):
    @patch("euiccbridge.core.data.get_device_status")
    def test_modem_not_available(self, mock_status):
        mock_status.return_value = {"ok": False}
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertEqual(result["findings"], ["modem_not_available"])
        self.assertIsNotNone(result["recommended_next_step"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_healthy_connection_no_apn_requested(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status()
        result = diagnose_data_connection()
        self.assertTrue(result["ok"])
        self.assertEqual(result["findings"], [])
        self.assertIsNone(result["recommended_next_step"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_healthy_connection_matching_apn_requested(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(apn="mobile.o2.co.uk")
        result = diagnose_data_connection(apn="mobile.o2.co.uk")
        self.assertTrue(result["ok"])
        self.assertEqual(result["findings"], [])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_not_registered(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(eps_label="searching")
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("not_registered:searching", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_registered_home_counts_as_registered(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(eps_label="registered_home")
        result = diagnose_data_connection()
        self.assertNotIn("not_registered:registered_home", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_apn_mismatch(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(apn="wrong.apn")
        result = diagnose_data_connection(apn="mobile.o2.co.uk")
        self.assertFalse(result["ok"])
        self.assertIn("apn_mismatch", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_apn_empty(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(apn=None)
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("apn_empty", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_pdp_inactive(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(pdp_active=False)
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("pdp_inactive", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_no_pdp_ip(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(pdp_address=None)
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("no_pdp_ip", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up", return_value=True)
    @patch("euiccbridge.core.data.get_device_status")
    def test_multiple_findings_all_reported(self, mock_status, _mock_is_up):
        mock_status.return_value = _fake_status(eps_label="not_registered", apn=None, pdp_active=False, pdp_address=None)
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("not_registered:not_registered", result["findings"])
        self.assertIn("apn_empty", result["findings"])
        self.assertIn("pdp_inactive", result["findings"])
        self.assertIn("no_pdp_ip", result["findings"])
        self.assertEqual(result["recommended_next_step"], "fix registration/APN/PDP before public IP test")

    @patch("euiccbridge.core.data._interface_is_up", return_value=False)
    @patch("euiccbridge.core.data.get_device_status")
    def test_interface_down_even_when_modem_reports_pdp_active(self, mock_status, _mock_is_up):
        """The real-world case this check exists for: modem says PDP is
        active with an IP, but the OS network interface was never brought
        up. Without this check diagnose_data_connection would say ok=true."""
        mock_status.return_value = _fake_status()  # pdp_active=True, pdp_address set
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("interface_down", result["findings"])
        self.assertNotIn("pdp_inactive", result["findings"])  # modem-side check still separately correct
        self.assertNotIn("no_pdp_ip", result["findings"])

    @patch("euiccbridge.core.data.get_device_status")
    def test_no_interface_found(self, mock_status):
        mock_status.return_value = _fake_status(interfaces=())
        result = diagnose_data_connection()
        self.assertFalse(result["ok"])
        self.assertIn("no_interface_found", result["findings"])

    @patch("euiccbridge.core.data._interface_is_up")
    @patch("euiccbridge.core.data.get_device_status")
    def test_healthy_if_any_of_multiple_interfaces_is_up(self, mock_status, mock_is_up):
        mock_status.return_value = _fake_status(interfaces=("wwan0", "wwp0s3u3i4"))
        mock_is_up.side_effect = lambda iface: iface == "wwp0s3u3i4"
        result = diagnose_data_connection()
        self.assertTrue(result["ok"])
        self.assertNotIn("interface_down", result["findings"])


class InterfaceIsUpTests(unittest.TestCase):
    """_interface_is_up exists because point-to-point WWAN interfaces (raw-ip
    QMI in particular) commonly report operstate=unknown even when fully
    connected -- confirmed on real hardware, where a raw-ip wwp0s3u3i4 with a
    working connection (ping succeeded) had operstate=unknown, carrier=1."""

    @patch("euiccbridge.core.data._interface_operstate", return_value="up")
    def test_operstate_up_is_up(self, _mock_operstate):
        self.assertTrue(_interface_is_up("wwp0s3u3i4"))

    @patch("euiccbridge.core.data._interface_carrier", return_value="1")
    @patch("euiccbridge.core.data._interface_operstate", return_value="unknown")
    def test_operstate_unknown_with_carrier_is_up(self, _mock_operstate, _mock_carrier):
        self.assertTrue(_interface_is_up("wwp0s3u3i4"))

    @patch("euiccbridge.core.data._interface_carrier", return_value="0")
    @patch("euiccbridge.core.data._interface_operstate", return_value="unknown")
    def test_operstate_unknown_without_carrier_is_down(self, _mock_operstate, _mock_carrier):
        self.assertFalse(_interface_is_up("wwp0s3u3i4"))

    @patch("euiccbridge.core.data._interface_operstate", return_value="down")
    def test_operstate_down_is_down(self, _mock_operstate):
        self.assertFalse(_interface_is_up("wwp0s3u3i4"))

    @patch("euiccbridge.core.data._interface_operstate", return_value=None)
    def test_unreadable_operstate_is_down(self, _mock_operstate):
        self.assertFalse(_interface_is_up("wwp0s3u3i4"))


class TestInterfaceConnectivityTests(unittest.TestCase):
    @patch("euiccbridge.core.data.run_command")
    def test_success_returns_public_ip(self, mock_run):
        mock_run.return_value = CommandResult(args=["curl"], returncode=0, stdout="1.2.3.4\n", stderr="")
        result = test_interface_connectivity("wwp0s3u3i4")
        self.assertTrue(result["ok"])
        self.assertEqual(result["public_ip_or_body"], "1.2.3.4")
        self.assertEqual(result["error"], "")
        self.assertEqual(result["interface"], "wwp0s3u3i4")

    @patch("euiccbridge.core.data.run_command")
    def test_failure_returns_error(self, mock_run):
        mock_run.return_value = CommandResult(args=["curl"], returncode=6, stdout="", stderr="Could not resolve host")
        result = test_interface_connectivity("wwp0s3u3i4")
        self.assertFalse(result["ok"])
        self.assertEqual(result["public_ip_or_body"], "")
        self.assertIn("Could not resolve host", result["error"])

    @patch("euiccbridge.core.data.run_command")
    def test_binds_to_requested_interface_and_url(self, mock_run):
        mock_run.return_value = CommandResult(args=["curl"], returncode=0, stdout="ok", stderr="")
        test_interface_connectivity("wwp0s3u3i4", url="https://example.com/ip")
        called_args = mock_run.call_args.args[0]
        self.assertIn("--interface", called_args)
        self.assertIn("wwp0s3u3i4", called_args)
        self.assertIn("https://example.com/ip", called_args)


if __name__ == "__main__":
    unittest.main()
