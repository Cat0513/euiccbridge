import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "sms_email_notify.py"
_spec = importlib.util.spec_from_file_location("sms_email_notify", SCRIPT_PATH)
sms_email_notify = importlib.util.module_from_spec(_spec)
sys.modules["sms_email_notify"] = sms_email_notify
_spec.loader.exec_module(sms_email_notify)


class FormatEmailTests(unittest.TestCase):
    def test_incoming_message_subject_and_body(self):
        email = sms_email_notify.format_email(
            {"direction": "in", "number": "+8613800138000", "text": "hello", "timestamp": "2026-07-13T10:00:00+08:00", "device_label": "5-3"}
        )
        self.assertEqual(email["Subject"], "New SMS from +8613800138000")
        body = email.get_content()
        self.assertIn("hello", body)
        self.assertIn("5-3", body)
        self.assertIn("2026-07-13T10:00:00+08:00", body)

    def test_outgoing_message_subject(self):
        email = sms_email_notify.format_email({"direction": "out", "number": "10086", "text": "hi"})
        self.assertEqual(email["Subject"], "Sent SMS to 10086")

    def test_missing_optional_fields_do_not_crash(self):
        email = sms_email_notify.format_email({"direction": "in", "number": "10086", "text": "hi"})
        self.assertIn("hi", email.get_content())


class SendEmailTests(unittest.TestCase):
    def _config(self, **overrides):
        config = {
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_user": "user",
            "smtp_password": "pass",
            "from_addr": "from@example.com",
            "to_addr": "to@example.com",
        }
        config.update(overrides)
        return config

    @patch("sms_email_notify.smtplib.SMTP")
    def test_starttls_used_on_587(self, mock_smtp_cls):
        mock_server = MagicMock()
        mock_smtp_cls.return_value = mock_server
        sms_email_notify.send_email({"direction": "in", "number": "10086", "text": "hi"}, self._config())
        mock_smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=15)
        mock_server.starttls.assert_called_once()
        mock_server.login.assert_called_once_with("user", "pass")
        mock_server.send_message.assert_called_once()
        mock_server.quit.assert_called_once()

    @patch("sms_email_notify.smtplib.SMTP_SSL")
    def test_implicit_tls_used_on_465(self, mock_smtp_ssl_cls):
        mock_server = MagicMock()
        mock_smtp_ssl_cls.return_value = mock_server
        sms_email_notify.send_email({"direction": "in", "number": "10086", "text": "hi"}, self._config(smtp_port=465))
        mock_smtp_ssl_cls.assert_called_once()
        mock_server.starttls.assert_not_called()
        mock_server.login.assert_called_once_with("user", "pass")

    @patch("sms_email_notify.smtplib.SMTP")
    def test_use_tls_false_skips_starttls(self, mock_smtp_cls):
        mock_server = MagicMock()
        mock_smtp_cls.return_value = mock_server
        sms_email_notify.send_email({"direction": "in", "number": "10086", "text": "hi"}, self._config(use_tls=False))
        mock_server.starttls.assert_not_called()

    @patch("sms_email_notify.smtplib.SMTP")
    def test_quit_called_even_if_send_fails(self, mock_smtp_cls):
        mock_server = MagicMock()
        mock_server.send_message.side_effect = RuntimeError("boom")
        mock_smtp_cls.return_value = mock_server
        with self.assertRaises(RuntimeError):
            sms_email_notify.send_email({"direction": "in", "number": "10086", "text": "hi"}, self._config())
        mock_server.quit.assert_called_once()


class MainTests(unittest.TestCase):
    def test_main_requires_config_arg(self):
        with patch.object(sys, "argv", ["sms_email_notify.py"]):
            self.assertEqual(sms_email_notify.main(), 2)

    @patch("sms_email_notify.send_email")
    @patch("sms_email_notify._load_config", return_value={"smtp_host": "x"})
    def test_main_exits_nonzero_on_bad_stdin_json(self, _load, mock_send):
        with patch.object(sys, "argv", ["sms_email_notify.py", "config.json"]), patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(sms_email_notify.main(), 1)
        mock_send.assert_not_called()

    @patch("sms_email_notify.send_email", side_effect=RuntimeError("smtp down"))
    @patch("sms_email_notify._load_config", return_value={"smtp_host": "x"})
    def test_main_exits_nonzero_when_send_fails(self, _load, _send):
        message = json.dumps({"direction": "in", "number": "10086", "text": "hi"})
        with patch.object(sys, "argv", ["sms_email_notify.py", "config.json"]), patch("sys.stdin", io.StringIO(message)):
            self.assertEqual(sms_email_notify.main(), 1)

    @patch("sms_email_notify.send_email")
    @patch("sms_email_notify._load_config", return_value={"smtp_host": "x"})
    def test_main_returns_zero_on_success(self, _load, mock_send):
        message = json.dumps({"direction": "in", "number": "10086", "text": "hi"})
        with patch.object(sys, "argv", ["sms_email_notify.py", "config.json"]), patch("sys.stdin", io.StringIO(message)):
            self.assertEqual(sms_email_notify.main(), 0)
        mock_send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
