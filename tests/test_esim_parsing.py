import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.esim import esim_info, esim_list
from euiccbridge.core.runner import CommandResult


# Captured verbatim from `lpac chip info` / `lpac profile list` on the
# validated Eastcompeace eUICC (giffgaff + one disabled travel-data profile).
CHIP_INFO_STDOUT = (
    '{"type":"lpa","payload":{"code":0,"message":"success","data":'
    '{"eidValue":"89000000000000000000000000003333",'
    '"EuiccConfiguredAddresses":{"defaultDpAddress":null,"rootDsAddress":"lpa.ds.gsma.com"},'
    '"EUICCInfo2":{"profileVersion":"2.3.1","svn":"2.2.2","euiccFirmwareVer":"4.2.0",'
    '"extCardResource":{"installedApplication":0,"freeNonVolatileMemory":420371,"freeVolatileMemory":13813},'
    '"uiccCapability":["usimSupport"],"ts102241Version":"9.2.0","globalplatformVersion":"2.3.0",'
    '"rspCapability":["additionalProfile","testProfileSupport"],'
    '"euiccCiPKIdListForVerification":["81370f5125d0b1d408d4c3b232e6d25e795bebfb"],'
    '"euiccCiPKIdListForSigning":["81370f5125d0b1d408d4c3b232e6d25e795bebfb"],'
    '"euiccCategory":null,"forbiddenProfilePolicyRules":["ppr1"],"ppVersion":"1.0.0",'
    '"sasAcreditationNumber":"ED-ZI-UP-0826","certificationDataObject":{"platformLabel":null,"discoveryBaseURL":null}},'
    '"rulesAuthorisationTable":[{"pprIds":["ppr1","ppr2"],'
    '"allowedOperators":[{"plmn":"eeeeee","gid1":null,"gid2":null}],"pprFlags":["consentRequired"]}]}}}\n'
)

PROFILE_LIST_STDOUT = (
    '{"type":"lpa","payload":{"code":0,"message":"success","data":['
    '{"iccid":"8900000000000001111","isdpAid":"a0000005591010ffffffff8900001200","profileState":"disabled",'
    '"profileNickname":null,"serviceProviderName":"Carrier","profileName":"ESIM_ACCESS_CARRIER","iconType":null,'
    '"icon":null,"profileClass":"operational"},'
    '{"iccid":"8900000000000002222","isdpAid":"a0000005591010ffffffff8900001300","profileState":"enabled",'
    '"profileNickname":null,"serviceProviderName":"giffgaff","profileName":"giffgaff","iconType":null,'
    '"icon":null,"profileClass":"operational"}]}}\n'
)


def _ok_result(stdout: str) -> CommandResult:
    return CommandResult(args=["lpac"], returncode=0, stdout=stdout, stderr="")


class EsimInfoParsingTests(unittest.TestCase):
    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_info_returns_structured_fields(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(CHIP_INFO_STDOUT)
        result = esim_info(Config())
        self.assertEqual(
            result,
            {
                "ok": True,
                "eid": "****************************3333",
                "root_ds": "lpa.ds.gsma.com",
                "firmware": "4.2.0",
                "profile_version": "2.3.1",
                "svn": "2.2.2",
                "sas": "ED-ZI-UP-0826",
                "free_nvram_bytes": 420371,
                "free_volatile_bytes": 13813,
                "installed_applications": 0,
            },
        )
        self.assertNotIn("stdout", result)

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_info_falls_back_on_command_failure(self, mock_run_lpac):
        mock_run_lpac.return_value = CommandResult(
            args=["lpac"], returncode=1, stdout="", stderr="no reader"
        )
        result = esim_info(Config())
        self.assertFalse(result["ok"])
        self.assertIn("stderr", result)

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_info_falls_back_on_unparseable_output(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result("not json\n")
        result = esim_info(Config())
        self.assertFalse(result["ok"])
        self.assertIn("stdout", result)

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_info_reveal_shows_unmasked_eid(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(CHIP_INFO_STDOUT)
        result = esim_info(Config(), reveal=True)
        self.assertEqual(result["eid"], "89000000000000000000000000003333")

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_info_default_still_masks_eid(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(CHIP_INFO_STDOUT)
        result = esim_info(Config())
        self.assertEqual(result["eid"], "****************************3333")


class EsimListParsingTests(unittest.TestCase):
    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_returns_structured_profiles(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(PROFILE_LIST_STDOUT)
        result = esim_list(Config())
        self.assertEqual(
            result,
            {
                "ok": True,
                "profiles": [
                    {
                        "iccid": "***************1111",
                        "name": "ESIM_ACCESS_CARRIER",
                        "provider": "Carrier",
                        "state": "disabled",
                        "class": "operational",
                    },
                    {
                        "iccid": "***************2222",
                        "name": "giffgaff",
                        "provider": "giffgaff",
                        "state": "enabled",
                        "class": "operational",
                    },
                ],
            },
        )
        self.assertNotIn("stdout", result)

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_prefers_profile_nickname_when_set(self, mock_run_lpac):
        stdout = (
            '{"type":"lpa","payload":{"code":0,"message":"success","data":['
            '{"iccid":"8900000000000002222","profileState":"enabled","profileNickname":"My Line",'
            '"serviceProviderName":"giffgaff","profileName":"giffgaff","profileClass":"operational"}]}}\n'
        )
        mock_run_lpac.return_value = _ok_result(stdout)
        result = esim_list(Config())
        self.assertEqual(result["profiles"][0]["name"], "My Line")

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_falls_back_on_lpac_error_code(self, mock_run_lpac):
        stdout = '{"type":"lpa","payload":{"code":-1,"message":"no eUICC found","data":null}}\n'
        mock_run_lpac.return_value = _ok_result(stdout)
        result = esim_list(Config())
        self.assertFalse(result["ok"])
        self.assertEqual(result["lpac_message"], "no eUICC found")

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_ignores_leading_notification_lines(self, mock_run_lpac):
        stdout = (
            '{"type":"lpa","payload":{"code":0,"message":"success","data":{"seq":1}}}\n'
            + PROFILE_LIST_STDOUT
        )
        mock_run_lpac.return_value = _ok_result(stdout)
        result = esim_list(Config())
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["profiles"]), 2)

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_reveal_shows_unmasked_iccid(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(PROFILE_LIST_STDOUT)
        result = esim_list(Config(), reveal=True)
        self.assertEqual(result["profiles"][0]["iccid"], "8900000000000001111")
        self.assertEqual(result["profiles"][1]["iccid"], "8900000000000002222")

    @patch("euiccbridge.core.esim._run_lpac")
    def test_esim_list_default_still_masks_iccid(self, mock_run_lpac):
        mock_run_lpac.return_value = _ok_result(PROFILE_LIST_STDOUT)
        result = esim_list(Config())
        self.assertEqual(result["profiles"][0]["iccid"], "***************1111")


if __name__ == "__main__":
    unittest.main()
