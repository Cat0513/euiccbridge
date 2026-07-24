import unittest

from euiccbridge.core.recovery import annotate_if_failed, classify_sim_power_fault, cfun_reset_recovery


class RecoveryClassificationTests(unittest.TestCase):
    def test_voltage_mismatch(self):
        r = {"ok": False, "stderr": "Card state: error: voltage-mismatch (4)\n"}
        self.assertTrue(classify_sim_power_fault(r))
        out = annotate_if_failed(r, device_label="2-1.2.3")
        self.assertEqual(out["error_type"], "sim_power_fault")
        self.assertEqual(out["recovery"]["suggested"], "cfun_reset")
        self.assertIn("2-1.2.3", out["recovery"]["cli"])

    def test_qmi_internal_logical_channel(self):
        r = {
            "ok": False,
            "stderr": "error: open logical channel operation failed: QMI protocol error (3): 'Internal'\n",
            "stdout": '{"type":"lpa","payload":{"code":-1,"message":"euicc_init","data":""}}\n',
        }
        self.assertTrue(classify_sim_power_fault(r))
        out = annotate_if_failed(r, device_label="2-1.2.3")
        self.assertEqual(out["recovery"]["api"], "POST /api/modem/cfun-reset")

    def test_ok_not_annotated(self):
        r = {"ok": True, "profiles": []}
        self.assertIs(annotate_if_failed(r), r)

    def test_unrelated_error_not_annotated(self):
        r = {"ok": False, "error": "no AT port found"}
        self.assertFalse(classify_sim_power_fault(r))
        out = annotate_if_failed(r)
        self.assertNotIn("recovery", out)

    def test_recovery_cli_shape(self):
        rec = cfun_reset_recovery("dev-a")
        self.assertIn("--device dev-a", rec["cli"])
        self.assertIn("cfun-reset", rec["cli"])
        self.assertTrue(rec["api_body"]["confirm"])


if __name__ == "__main__":
    unittest.main()
