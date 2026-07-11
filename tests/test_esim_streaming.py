import subprocess
import unittest
from unittest.mock import MagicMock, patch

from euiccbridge.core.config import Config
from euiccbridge.core.esim import _run_lpac_streaming, esim_download


def _mock_popen(stdout_lines, returncode=0, raise_timeout=False):
    proc = MagicMock()
    proc.stdout = iter(line + "\n" for line in stdout_lines)
    proc.stdin = MagicMock()
    if raise_timeout:
        proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="lpac", timeout=1), None]
    else:
        proc.wait.return_value = 0
    proc.returncode = returncode
    return proc


class RunLpacStreamingTests(unittest.TestCase):
    @patch("euiccbridge.core.esim.subprocess.Popen")
    def test_calls_on_line_for_each_line_as_it_arrives(self, mock_popen_cls):
        mock_popen_cls.return_value = _mock_popen(['{"type":"progress","payload":{}}', '{"type":"lpa","payload":{"code":0}}'])
        seen = []
        result = _run_lpac_streaming(Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), ["profile", "download", "-a", "x"], on_line=seen.append)
        self.assertEqual(seen, ['{"type":"progress","payload":{}}', '{"type":"lpa","payload":{"code":0}}'])
        self.assertTrue(result.ok)
        self.assertIn("progress", result.stdout)

    @patch("euiccbridge.core.esim.subprocess.Popen")
    def test_works_without_on_line_callback(self, mock_popen_cls):
        mock_popen_cls.return_value = _mock_popen(['{"type":"lpa","payload":{"code":0}}'])
        result = _run_lpac_streaming(Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), ["chip", "info"])
        self.assertTrue(result.ok)

    @patch("euiccbridge.core.esim.subprocess.Popen")
    def test_writes_input_text_to_stdin(self, mock_popen_cls):
        proc = _mock_popen(['{"type":"lpa","payload":{"code":0}}'])
        mock_popen_cls.return_value = proc
        _run_lpac_streaming(Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), ["profile", "download"], input_text="LPA:1$foo$bar")
        proc.stdin.write.assert_called_once_with("LPA:1$foo$bar")
        proc.stdin.close.assert_called_once()

    @patch("euiccbridge.core.esim.subprocess.Popen")
    def test_timeout_kills_process_and_marks_timed_out(self, mock_popen_cls):
        mock_popen_cls.return_value = _mock_popen([], raise_timeout=True)
        result = _run_lpac_streaming(Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), ["chip", "info"], timeout=1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, 124)

    @patch("euiccbridge.core.esim.subprocess.Popen", side_effect=FileNotFoundError("no such file"))
    def test_missing_lpac_binary_returns_structured_failure(self, _mock_popen_cls):
        result = _run_lpac_streaming(Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), ["chip", "info"])
        self.assertFalse(result.ok)
        self.assertEqual(result.returncode, 127)


class EsimDownloadStreamingTests(unittest.TestCase):
    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._run_lpac_streaming")
    def test_on_progress_routes_through_streaming_runner(self, mock_streaming, _mock_vohive):
        from euiccbridge.core.runner import CommandResult

        mock_streaming.return_value = CommandResult(
            args=["lpac"], returncode=0, stdout='{"type":"lpa","payload":{"code":0,"message":"success","data":null}}\n', stderr=""
        )
        seen = []
        result = esim_download("LPA:1$foo$bar", Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), confirm=True, on_progress=seen.append)
        mock_streaming.assert_called_once()
        mock_streaming.call_args.kwargs["on_line"]("some progress line")
        self.assertEqual(seen, ["some progress line"])
        self.assertEqual(result["activation_code"], "REDACTED")

    @patch("euiccbridge.core.esim._ensure_vohive_not_active")
    @patch("euiccbridge.core.esim._lpac")
    def test_without_on_progress_uses_regular_lpac_call(self, mock_lpac, _mock_vohive):
        mock_lpac.return_value = {"ok": True}
        result = esim_download("LPA:1$foo$bar", Config(lpac_qmi_device="/dev/cdc-wdm0", lpac_at_device="/dev/ttyUSB0", auto_process_notifications=False), confirm=True)
        mock_lpac.assert_called_once()
        self.assertEqual(result["activation_code"], "REDACTED")


if __name__ == "__main__":
    unittest.main()
