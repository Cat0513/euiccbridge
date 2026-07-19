import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "generate-config.py"
_spec = importlib.util.spec_from_file_location("generate_config", SCRIPT_PATH)
generate_config = importlib.util.module_from_spec(_spec)
sys.modules["generate_config"] = generate_config
_spec.loader.exec_module(generate_config)


class GenerateConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def _config_path(self, name):
        return os.path.join(self.tmpdir, name)

    def test_writes_config_json_with_defaults_when_env_empty(self):
        with patch.dict(os.environ, {}, clear=True):
            result = generate_config.generate(self.tmpdir)
        with open(self._config_path("config.json")) as fh:
            config = json.load(fh)
        self.assertEqual(config["sms_allowed_numbers"], [])
        self.assertEqual(config["sms_daily_limit"], 5)
        self.assertEqual(config["lpac_apdu"], "qmi")
        self.assertTrue(config["qmi_status_enabled"])
        self.assertFalse(result["notify_enabled"])

    def test_qmi_off_enables_at_only_mode(self):
        with patch.dict(os.environ, {"EUICCBRIDGE_QMI": "off"}, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("config.json")) as fh:
            config = json.load(fh)
        self.assertEqual(config["lpac_apdu"], "at")
        self.assertFalse(config["qmi_status_enabled"])

    def test_explicit_lpac_apdu_overrides_qmi_default(self):
        with patch.dict(os.environ, {"EUICCBRIDGE_QMI": "off", "EUICCBRIDGE_LPAC_APDU": "qmi"}, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("config.json")) as fh:
            config = json.load(fh)
        self.assertEqual(config["lpac_apdu"], "qmi")  # explicit override
        self.assertFalse(config["qmi_status_enabled"])  # but status still off

    def test_parses_comma_separated_allowlist(self):
        env = {"EUICCBRIDGE_SMS_ALLOWED_NUMBERS": " 10086, 10010 ,, 95588 "}
        with patch.dict(os.environ, env, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("config.json")) as fh:
            config = json.load(fh)
        self.assertEqual(config["sms_allowed_numbers"], ["10086", "10010", "95588"])

    def test_no_smtp_host_skips_notify_files(self):
        with patch.dict(os.environ, {}, clear=True):
            generate_config.generate(self.tmpdir)
        self.assertFalse(os.path.exists(self._config_path("notify.config.json")))
        self.assertFalse(os.path.exists(self._config_path("email_notify.config.json")))

    def test_smtp_host_generates_notify_and_email_files(self):
        env = {
            "EUICCBRIDGE_SMTP_HOST": "smtp.gmail.com",
            "EUICCBRIDGE_SMTP_USER": "me@gmail.com",
            "EUICCBRIDGE_SMTP_PASSWORD": "secret",
            "EUICCBRIDGE_SMTP_TO": "you@example.com",
        }
        with patch.dict(os.environ, env, clear=True):
            result = generate_config.generate(self.tmpdir)
        self.assertTrue(result["notify_enabled"])

        with open(self._config_path("email_notify.config.json")) as fh:
            email_config = json.load(fh)
        self.assertEqual(email_config["smtp_host"], "smtp.gmail.com")
        self.assertEqual(email_config["smtp_password"], "secret")
        self.assertEqual(email_config["from_addr"], "me@gmail.com")  # defaults to smtp_user
        self.assertEqual(email_config["to_addr"], "you@example.com")
        self.assertTrue(email_config["use_tls"])

        with open(self._config_path("notify.config.json")) as fh:
            notify_config = json.load(fh)
        self.assertIn("email_notify.config.json", notify_config["hook_command"])
        self.assertNotIn("device", notify_config)
        self.assertNotIn("cursor_path", notify_config)
        self.assertNotIn("devices", notify_config)

    def test_explicit_from_addr_overrides_smtp_user_default(self):
        env = {
            "EUICCBRIDGE_SMTP_HOST": "smtp.gmail.com",
            "EUICCBRIDGE_SMTP_USER": "me@gmail.com",
            "EUICCBRIDGE_SMTP_FROM": "alerts@example.com",
        }
        with patch.dict(os.environ, env, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("email_notify.config.json")) as fh:
            email_config = json.load(fh)
        self.assertEqual(email_config["from_addr"], "alerts@example.com")

    def test_use_tls_false_is_respected(self):
        env = {"EUICCBRIDGE_SMTP_HOST": "smtp.example.com", "EUICCBRIDGE_SMTP_USE_TLS": "false"}
        with patch.dict(os.environ, env, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("email_notify.config.json")) as fh:
            email_config = json.load(fh)
        self.assertFalse(email_config["use_tls"])

    def test_email_config_file_is_not_world_readable(self):
        env = {"EUICCBRIDGE_SMTP_HOST": "smtp.example.com"}
        with patch.dict(os.environ, env, clear=True):
            generate_config.generate(self.tmpdir)
        mode = os.stat(self._config_path("email_notify.config.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_removing_smtp_host_cleans_up_stale_notify_files(self):
        # Regression: if SMTP was configured, then EUICCBRIDGE_SMTP_HOST is
        # unset and the container restarts, the old notify/email files must
        # not linger and get picked up as if notify were still enabled.
        env = {"EUICCBRIDGE_SMTP_HOST": "smtp.example.com", "EUICCBRIDGE_SMTP_TO": "you@example.com"}
        with patch.dict(os.environ, env, clear=True):
            generate_config.generate(self.tmpdir)
        self.assertTrue(os.path.exists(self._config_path("notify.config.json")))

        with patch.dict(os.environ, {}, clear=True):
            result = generate_config.generate(self.tmpdir)
        self.assertFalse(result["notify_enabled"])
        self.assertFalse(os.path.exists(self._config_path("notify.config.json")))
        self.assertFalse(os.path.exists(self._config_path("email_notify.config.json")))

    def test_invalid_daily_limit_falls_back_to_default(self):
        with patch.dict(os.environ, {"EUICCBRIDGE_SMS_DAILY_LIMIT": ""}, clear=True):
            generate_config.generate(self.tmpdir)
        with open(self._config_path("config.json")) as fh:
            config = json.load(fh)
        self.assertEqual(config["sms_daily_limit"], 5)


if __name__ == "__main__":
    unittest.main()
