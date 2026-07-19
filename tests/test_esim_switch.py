import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.esim import esim_switch
from euiccbridge.core.runner import CommandResult
from euiccbridge.core.security import SafetyError


def _list_stdout(profiles):
    import json

    return json.dumps({"type": "lpa", "payload": {"code": 0, "message": "success", "data": profiles}}) + "\n"


def _ok(stdout):
    return CommandResult(args=["lpac"], returncode=0, stdout=stdout, stderr="")


GIFFGAFF = {"iccid": "8900000000000002222", "profileState": "enabled", "profileClass": "operational", "profileNickname": None, "profileName": "giffgaff", "serviceProviderName": "giffgaff"}
TRAVEL = {"iccid": "8900000000000001111", "profileState": "disabled", "profileClass": "operational", "profileNickname": None, "profileName": "ESIM_ACCESS_CARRIER", "serviceProviderName": "Carrier"}


class EsimSwitchTests(unittest.TestCase):
    def setUp(self):
        self.config = Config(auto_process_notifications=False)

    def test_requires_confirm(self):
        with self.assertRaises(SafetyError):
            esim_switch(TRAVEL["iccid"], self.config, confirm=False)

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_enables_target_and_verifies_transition(self, mock_run_lpac, _mock_vohive):
        mock_run_lpac.side_effect = [
            _ok(_list_stdout([GIFFGAFF, TRAVEL])),  # list
            _ok('{"type":"lpa","payload":{"code":0,"message":"success","data":null}}\n'),  # enable travel
            _ok(_list_stdout([dict(GIFFGAFF, profileState="disabled"), dict(TRAVEL, profileState="enabled")])),  # verify
        ]
        result = esim_switch(TRAVEL["iccid"], self.config, confirm=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["disabled"], "***************2222")
        self.assertEqual(result["enabled"], "***************1111")

        enable_call_args = mock_run_lpac.call_args_list[1].args[1]
        self.assertEqual(list(enable_call_args), ["profile", "enable", TRAVEL["iccid"]])

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_to_already_enabled_is_a_noop(self, mock_run_lpac, _mock_vohive):
        mock_run_lpac.return_value = _ok(_list_stdout([GIFFGAFF, TRAVEL]))
        result = esim_switch(GIFFGAFF["iccid"], self.config, confirm=True)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["disabled"])
        self.assertEqual(result["enabled"], "***************2222")
        self.assertEqual(result["note"], "already enabled")
        mock_run_lpac.assert_called_once()  # only the list call, no disable/enable

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_to_unknown_iccid_fails_cleanly(self, mock_run_lpac, _mock_vohive):
        mock_run_lpac.return_value = _ok(_list_stdout([GIFFGAFF, TRAVEL]))
        result = esim_switch("0000000000000000000", self.config, confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"])

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_stops_if_enable_fails(self, mock_run_lpac, _mock_vohive):
        mock_run_lpac.side_effect = [
            _ok(_list_stdout([GIFFGAFF, TRAVEL])),  # list
            CommandResult(args=["lpac"], returncode=1, stdout="", stderr="enable failed"),  # enable fails
        ]
        result = esim_switch(TRAVEL["iccid"], self.config, confirm=True)
        self.assertFalse(result["ok"])
        # only two calls happened: list + the failed enable, no verification
        self.assertEqual(mock_run_lpac.call_count, 2)

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_retries_unknown_enable_with_isdp_aid(self, mock_run_lpac, _mock_vohive):
        target = dict(TRAVEL, isdpAid="a0000005591010ffffffff8900001200")
        current = dict(GIFFGAFF, isdpAid="a0000005591010ffffffff8900001400")
        mock_run_lpac.side_effect = [
            _ok(_list_stdout([current, target])),
            CommandResult(
                args=["lpac"],
                returncode=255,
                stdout='{"type":"lpa","payload":{"code":-1,"message":"es10c_enable_profile","data":"unknown"}}\n',
                stderr="",
            ),
            _ok('{"type":"lpa","payload":{"code":0,"message":"success","data":null}}\n'),
            _ok(_list_stdout([dict(current, profileState="disabled"), dict(target, profileState="enabled")])),
        ]

        result = esim_switch(target["iccid"], self.config, confirm=True)

        self.assertTrue(result["ok"])
        self.assertEqual(result["enable_attempts"][0]["method"], "iccid")
        self.assertEqual(result["enable_attempts"][1]["method"], "aid")
        aid_enable_args = mock_run_lpac.call_args_list[2].args[1]
        self.assertEqual(list(aid_enable_args), ["profile", "enable", target["isdpAid"]])

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_when_list_fails(self, mock_run_lpac, _mock_vohive):
        mock_run_lpac.return_value = CommandResult(args=["lpac"], returncode=1, stdout="", stderr="no reader")
        result = esim_switch(TRAVEL["iccid"], self.config, confirm=True)
        self.assertFalse(result["ok"])
        self.assertIn("could not read", result["error"])

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac")
    def test_switch_with_no_currently_enabled_profile(self, mock_run_lpac, _mock_vohive):
        both_disabled = [dict(GIFFGAFF, profileState="disabled"), TRAVEL]
        mock_run_lpac.side_effect = [
            _ok(_list_stdout(both_disabled)),
            _ok('{"type":"lpa","payload":{"code":0,"message":"success","data":null}}\n'),  # enable travel, no disable needed
            _ok(_list_stdout([dict(GIFFGAFF, profileState="disabled"), dict(TRAVEL, profileState="enabled")])),  # verify
        ]
        result = esim_switch(TRAVEL["iccid"], self.config, confirm=True)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["disabled"])
        self.assertEqual(result["enabled"], "***************1111")
        self.assertEqual(mock_run_lpac.call_count, 3)  # list + enable + verification, no disable call


if __name__ == "__main__":
    unittest.main()
