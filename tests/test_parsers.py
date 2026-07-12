import unittest

from euiccbridge.core.device import (
    parse_apn,
    parse_csq,
    parse_iccid,
    parse_pdp_active,
    parse_pdp_address,
    parse_qnwinfo,
    parse_registration,
    parse_subscriber_number,
)
from euiccbridge.core.security import mask_identifier, redact_text


class ParserTests(unittest.TestCase):
    def test_parse_iccid_strips_f_padding(self):
        self.assertEqual(parse_iccid("+QCCID: 8900000000000001111F\nOK"), "8900000000000001111")

    def test_parse_subscriber_number(self):
        self.assertEqual(parse_subscriber_number('+CNUM: "","+8613800138000",145\nOK'), "+8613800138000")
        # many SIMs (data-only/IoT especially) never have this written -- OK with no +CNUM line is normal
        self.assertIsNone(parse_subscriber_number("OK"))

    def test_parse_registration_denied(self):
        self.assertEqual(parse_registration("+CEREG: 0,3", "CEREG")["label"], "registration_denied")

    def test_parse_signal_dbm(self):
        self.assertEqual(parse_csq("+CSQ: 19,99")["rssi_dbm"], -75)
        self.assertIsNone(parse_csq("+CSQ: 99,99")["rssi_dbm"])

    def test_parse_qnwinfo(self):
        parsed = parse_qnwinfo('+QNWINFO: "FDD LTE","46011","LTE BAND 5",1850')
        self.assertEqual(parsed["operator"], "46011")
        self.assertEqual(parsed["band"], "LTE BAND 5")

    def test_parse_apn_and_pdp(self):
        self.assertEqual(parse_apn('+CGDCONT: 1,"IPV4V6","cmnet","0.0.0.0"'), "cmnet")
        self.assertTrue(parse_pdp_active("+CGACT: 1,1"))
        self.assertFalse(parse_pdp_active("+CGACT: 1,0"))
        self.assertEqual(parse_pdp_address('+CGPADDR: 1,"10.1.2.3"'), "10.1.2.3")
        self.assertIsNone(parse_pdp_address('+CGPADDR: 1,"0.0.0.0"'))

    def test_redaction(self):
        self.assertEqual(mask_identifier("8900000000000001111"), "***************1111")
        self.assertIn("***REDACTED***", redact_text("LPA:1$example.com$secret"))
        self.assertIn("****************************3333", redact_text("eid=89000000000000000000000000003333"))


if __name__ == "__main__":
    unittest.main()
