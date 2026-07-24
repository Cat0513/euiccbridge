import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.modem import cfun_reset
from euiccbridge.core.security import SafetyError


class CfunResetTests(unittest.TestCase):
    def setUp(self):
        self.config = Config(device_label="2-1.2.3", at_port="/dev/ttyUSB6")

    def test_requires_confirm(self):
        with self.assertRaises(SafetyError):
            cfun_reset(self.config, confirm=False)

    @patch("euiccbridge.core.device_jobs.device_lock")
    @patch("euiccbridge.core.modem.run_at")
    @patch("euiccbridge.core.modem.find_responsive_at_port", return_value="/dev/ttyUSB6")
    @patch("euiccbridge.core.modem.time.sleep")
    def test_cfun_cycle_success(self, _sleep, _port, mock_at, mock_lock):
        mock_lock.return_value.__enter__ = lambda s: None
        mock_lock.return_value.__exit__ = lambda s, *a: None
        mock_at.side_effect = [
            "AT+CFUN=0\r\nOK\r\n",
            "AT+CFUN=1\r\nOK\r\n",
            "+CPIN: READY\r\nOK\r\n",
        ]
        result = cfun_reset(self.config, confirm=True, off_seconds=0, settle_seconds=0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["at_port"], "/dev/ttyUSB6")
        self.assertEqual(mock_at.call_count, 3)
        self.assertEqual(mock_at.call_args_list[0][0][1], "AT+CFUN=0")
        self.assertEqual(mock_at.call_args_list[1][0][1], "AT+CFUN=1")

    @patch("euiccbridge.core.device_jobs.device_lock")
    @patch("euiccbridge.core.modem.find_responsive_at_port", return_value=None)
    def test_no_at_port(self, _port, mock_lock):
        mock_lock.return_value.__enter__ = lambda s: None
        mock_lock.return_value.__exit__ = lambda s, *a: None
        result = cfun_reset(self.config, confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_type"], "no_at_port")


if __name__ == "__main__":
    unittest.main()
