import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "sms_notify.py"
_spec = importlib.util.spec_from_file_location("sms_notify", SCRIPT_PATH)
sms_notify = importlib.util.module_from_spec(_spec)
sys.modules["sms_notify"] = sms_notify
_spec.loader.exec_module(sms_notify)


class CursorTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cursor_path = os.path.join(self.tmpdir, "cursor")

    def test_read_cursor_missing_file_defaults_to_zero(self):
        self.assertEqual(sms_notify._read_cursor(self.cursor_path), 0)

    def test_write_then_read_cursor(self):
        sms_notify._write_cursor(self.cursor_path, 42)
        self.assertEqual(sms_notify._read_cursor(self.cursor_path), 42)


class FetchNewMessagesTests(unittest.TestCase):
    @patch("sms_notify.subprocess.run")
    def test_fetch_parses_json_output(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"ok": True, "messages": [{"id": 5, "text": "hi"}]}),
            stderr="",
        )
        messages = sms_notify.fetch_new_messages(None, since_id=4)
        self.assertEqual(messages, [{"id": 5, "text": "hi"}])
        called_cmd = mock_run.call_args.args[0]
        self.assertIn("--since-id", called_cmd)
        self.assertIn("4", called_cmd)
        self.assertIn("--reveal", called_cmd)

    @patch("sms_notify.subprocess.run")
    def test_fetch_passes_euiccbridge_config(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps({"ok": True, "messages": []}), stderr="")
        sms_notify.fetch_new_messages("/opt/euiccbridge/config.json", since_id=0)
        called_cmd = mock_run.call_args.args[0]
        self.assertIn("--config", called_cmd)
        self.assertIn("/opt/euiccbridge/config.json", called_cmd)

    @patch("sms_notify.subprocess.run")
    def test_fetch_passes_device(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps({"ok": True, "messages": []}), stderr="")
        sms_notify.fetch_new_messages(None, since_id=0, device="5-3")
        called_cmd = mock_run.call_args.args[0]
        self.assertIn("--device", called_cmd)
        self.assertIn("5-3", called_cmd)

    @patch("sms_notify.subprocess.run")
    def test_fetch_omits_device_flag_when_not_given(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps({"ok": True, "messages": []}), stderr="")
        sms_notify.fetch_new_messages(None, since_id=0)
        called_cmd = mock_run.call_args.args[0]
        self.assertNotIn("--device", called_cmd)

    @patch("sms_notify.subprocess.run")
    def test_fetch_raises_on_nonzero_exit(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="boom")
        with self.assertRaises(RuntimeError):
            sms_notify.fetch_new_messages(None, since_id=0)

    @patch("sms_notify.subprocess.run")
    def test_fetch_raises_when_ok_false(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps({"ok": False, "error": "no AT port"}), stderr="")
        with self.assertRaises(RuntimeError):
            sms_notify.fetch_new_messages(None, since_id=0)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.cursor_path = os.path.join(self.tmpdir, "cursor")
        self.notify_config_path = os.path.join(self.tmpdir, "notify.config.json")

    def _write_notify_config(self, **overrides):
        config = {"cursor_path": self.cursor_path}
        config.update(overrides)
        with open(self.notify_config_path, "w", encoding="utf-8") as fh:
            json.dump(config, fh)

    @patch("sms_notify.dispatch_message")
    @patch("sms_notify.fetch_new_messages")
    def test_run_dispatches_and_advances_cursor(self, mock_fetch, mock_dispatch):
        self._write_notify_config(webhook_url="https://example.com/hook")
        mock_fetch.return_value = [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}]
        result = sms_notify.run(self.notify_config_path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["dispatched"], 2)
        self.assertEqual(sms_notify._read_cursor(self.cursor_path), 2)
        self.assertEqual(mock_dispatch.call_count, 2)

    @patch("sms_notify.dispatch_message")
    @patch("sms_notify.fetch_new_messages")
    def test_run_stops_and_does_not_advance_cursor_past_failure(self, mock_fetch, mock_dispatch):
        self._write_notify_config(webhook_url="https://example.com/hook")
        mock_fetch.return_value = [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}, {"id": 3, "text": "c"}]
        mock_dispatch.side_effect = [None, RuntimeError("boom"), None]
        result = sms_notify.run(self.notify_config_path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stopped_at_id"], 2)
        self.assertEqual(sms_notify._read_cursor(self.cursor_path), 1)

    @patch("sms_notify.fetch_new_messages", return_value=[])
    def test_run_no_new_messages(self, _mock_fetch):
        self._write_notify_config()
        result = sms_notify.run(self.notify_config_path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["dispatched"], 0)

    @patch("sms_notify.fetch_new_messages")
    def test_run_passes_cursor_from_disk_as_since_id(self, mock_fetch):
        sms_notify._write_cursor(self.cursor_path, 7)
        self._write_notify_config()
        mock_fetch.return_value = []
        sms_notify.run(self.notify_config_path)
        mock_fetch.assert_called_once_with(None, 7, device=None)

    @patch("sms_notify.fetch_new_messages")
    def test_run_passes_device_from_config(self, mock_fetch):
        self._write_notify_config(device="5-3")
        mock_fetch.return_value = []
        sms_notify.run(self.notify_config_path)
        mock_fetch.assert_called_once_with(None, 0, device="5-3")


class DispatchTests(unittest.TestCase):
    def test_dispatch_message_calls_both_hooks_when_configured(self):
        with patch("sms_notify.dispatch_webhook") as mock_webhook, patch("sms_notify.dispatch_command") as mock_command:
            sms_notify.dispatch_message({"id": 1}, {"webhook_url": "https://x", "hook_command": "echo hi"})
            mock_webhook.assert_called_once()
            mock_command.assert_called_once()

    def test_dispatch_message_skips_unconfigured_hooks(self):
        with patch("sms_notify.dispatch_webhook") as mock_webhook, patch("sms_notify.dispatch_command") as mock_command:
            sms_notify.dispatch_message({"id": 1}, {})
            mock_webhook.assert_not_called()
            mock_command.assert_not_called()

    def test_dispatch_command_raises_on_nonzero_exit(self):
        with self.assertRaises(RuntimeError):
            sms_notify.dispatch_command("exit 1", {"id": 1})

    def test_dispatch_command_succeeds_on_zero_exit(self):
        sms_notify.dispatch_command("cat", {"id": 1})  # should not raise


if __name__ == "__main__":
    unittest.main()
