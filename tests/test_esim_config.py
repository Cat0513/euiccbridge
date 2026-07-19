import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.esim import _lpac_args, _lpac_env


class EsimConfigTests(unittest.TestCase):
    def test_default_lpac_args(self):
        self.assertEqual(
            list(_lpac_args(Config(), "enable", iccid="891234")),
            ["profile", "enable", "891234"],
        )

    def test_lpac_args_can_be_overridden(self):
        config = Config(lpac_commands={"enable": ["profile", "set-nickname", "{iccid}", "x"]})
        self.assertEqual(
            list(_lpac_args(config, "enable", iccid="891234")),
            ["profile", "set-nickname", "891234", "x"],
        )


class LpacEnvTests(unittest.TestCase):
    @patch("euiccbridge.core.esim.find_responsive_at_port", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.esim.discover_working_qmi_device", return_value="/dev/cdc-wdm1")
    def test_qmi_backend_resolves_qmi_device(self, mock_qmi, _at):
        env = _lpac_env(Config(lpac_apdu="qmi"))
        self.assertEqual(env["LPAC_APDU"], "qmi")
        self.assertEqual(env["LPAC_APDU_QMI_DEVICE"], "/dev/cdc-wdm1")
        self.assertEqual(env["LPAC_APDU_AT_DEVICE"], "/dev/ttyUSB7")
        mock_qmi.assert_called_once()

    @patch("euiccbridge.core.esim.find_responsive_at_port", return_value="/dev/ttyUSB7")
    @patch("euiccbridge.core.esim.discover_working_qmi_device")
    def test_at_backend_never_probes_qmi(self, mock_qmi, _at):
        # AT-only mode: the QMI probe (discover_working_qmi_device) leaks a
        # CID on the qmi_wwan_q driver -- it must not run when the backend is
        # AT, and no QMI device should be put in the lpac env.
        env = _lpac_env(Config(lpac_apdu="at"))
        self.assertEqual(env["LPAC_APDU"], "at")
        self.assertNotIn("LPAC_APDU_QMI_DEVICE", env)
        self.assertEqual(env["LPAC_APDU_AT_DEVICE"], "/dev/ttyUSB7")
        mock_qmi.assert_not_called()


if __name__ == "__main__":
    unittest.main()
