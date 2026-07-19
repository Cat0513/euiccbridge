import unittest
from unittest.mock import MagicMock, patch

from euiccbridge.core.qmi import _qmicli, parse_home_network, parse_serving_system, parse_signal_info


SERVING = """[/dev/cdc-wdm0] Successfully got serving system:
\tRegistration state: 'registered'
\tCS: 'attached'
\tPS: 'attached'
\tSelected network: '3gpp'
\tRadio interfaces: '1'
\t\t[0]: 'lte'
\tRoaming status: 'on'
\tCurrent PLMN:
\t\tMCC: '460'
\t\tMNC: '0'
\t\tDescription: 'CMCC'
\t3GPP cell ID: '231798345'
\tLTE tracking area code: '10318'
"""


class QmiParserTests(unittest.TestCase):
    def test_parse_serving_system(self):
        parsed = parse_serving_system(SERVING)
        self.assertEqual(parsed["registration_state"], "registered")
        self.assertEqual(parsed["ps"], "attached")
        self.assertEqual(parsed["radio_interface"], "lte")
        self.assertEqual(parsed["current_operator"], "CMCC")

    def test_parse_signal_info(self):
        parsed = parse_signal_info("RSSI: '-54 dBm'\nRSRQ: '-14 dB'\nRSRP: '-88 dBm'\nSNR: '6.6 dB'")
        self.assertEqual(parsed["rsrp_dbm"], "-88 dBm")

    def test_parse_home_network(self):
        parsed = parse_home_network("Home network:\n\tMCC: '234'\n\tMNC: '10'\n\tDescription: 'O2 - UK'")
        self.assertEqual(parsed["home_operator"], "O2 - UK")


class QmicliCommandTests(unittest.TestCase):
    @patch("euiccbridge.core.qmi.run_command")
    def test_forces_qmi_mode(self, mock_run):
        # Regression: this hardware's /dev/cdc-wdm* report driver
        # "qmi_wwan_q", which qmicli's automatic transport-type detection
        # doesn't recognize -- without --device-open-qmi, qmicli fails
        # outright ("Cannot automatically select QMI/MBIM mode") for every
        # device, which meant find_working_qmi_device_among/
        # resolve_device_config never resolved a device-specific QMI
        # channel and silently fell back to the same device regardless of
        # which one was requested. Confirmed fixed on real two-device
        # hardware (each device now reports its own distinct IMEI).
        mock_run.return_value = MagicMock(stdout="IMEI: '123'", stderr="")
        _qmicli("/dev/cdc-wdm1", "--dms-get-ids")
        called_args = mock_run.call_args.args[0]
        self.assertIn("--device-open-qmi", called_args)
        self.assertIn("/dev/cdc-wdm1", called_args)


if __name__ == "__main__":
    unittest.main()
