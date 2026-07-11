import json
import os
import tempfile
import unittest

from euiccbridge.core.config import add_sms_allowlist_number, list_sms_allowlist, remove_sms_allowlist_number


class SmsAllowlistTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config_path = os.path.join(self.tmpdir, "euiccbridge.config.json")

    def test_list_on_missing_file_is_empty(self):
        result = list_sms_allowlist(self.config_path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["sms_allowed_numbers"], [])

    def test_add_creates_file_and_appends_number(self):
        result = add_sms_allowlist_number("+8613800138000", self.config_path)
        self.assertTrue(result["ok"])
        self.assertTrue(result["added"])
        self.assertEqual(result["sms_allowed_numbers"], ["+8613800138000"])
        with open(self.config_path, "r", encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["sms_allowed_numbers"], ["+8613800138000"])

    def test_add_is_idempotent(self):
        add_sms_allowlist_number("+8613800138000", self.config_path)
        result = add_sms_allowlist_number("+8613800138000", self.config_path)
        self.assertFalse(result["added"])
        self.assertEqual(result["sms_allowed_numbers"], ["+8613800138000"])

    def test_add_preserves_other_config_fields(self):
        with open(self.config_path, "w", encoding="utf-8") as fh:
            json.dump({"lpac_path": "/opt/euiccbridge/bin/lpac"}, fh)
        add_sms_allowlist_number("10086", self.config_path)
        with open(self.config_path, "r", encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["lpac_path"], "/opt/euiccbridge/bin/lpac")
        self.assertEqual(on_disk["sms_allowed_numbers"], ["10086"])

    def test_remove_deletes_number(self):
        add_sms_allowlist_number("+8613800138000", self.config_path)
        add_sms_allowlist_number("10086", self.config_path)
        result = remove_sms_allowlist_number("10086", self.config_path)
        self.assertTrue(result["removed"])
        self.assertEqual(result["sms_allowed_numbers"], ["+8613800138000"])

    def test_remove_is_idempotent_when_absent(self):
        result = remove_sms_allowlist_number("+not-there", self.config_path)
        self.assertFalse(result["removed"])
        self.assertEqual(result["sms_allowed_numbers"], [])

    def test_list_reflects_current_state(self):
        add_sms_allowlist_number("a", self.config_path)
        add_sms_allowlist_number("b", self.config_path)
        result = list_sms_allowlist(self.config_path)
        self.assertEqual(result["sms_allowed_numbers"], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
