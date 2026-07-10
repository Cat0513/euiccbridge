import unittest

from euiccbridge.core.qmi import parse_home_network, parse_serving_system, parse_signal_info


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


if __name__ == "__main__":
    unittest.main()
