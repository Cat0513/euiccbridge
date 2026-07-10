import unittest
from unittest.mock import patch

from euiccbridge.core.qmi import discover_working_qmi_device


class QmiDiscoveryTests(unittest.TestCase):
    @patch("euiccbridge.core.qmi.discover_qmi_devices", return_value=["/dev/cdc-wdm0", "/dev/cdc-wdm1"])
    @patch("euiccbridge.core.qmi._qmicli", side_effect=["error", "IMEI: '123456789012345'"])
    def test_discovers_first_device_with_imei(self, _qmicli, _discover):
        self.assertEqual(discover_working_qmi_device(), "/dev/cdc-wdm1")


if __name__ == "__main__":
    unittest.main()
