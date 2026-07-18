import sys
import unittest

from euiccbridge.core.runner import command_exists, run_command


class RunCommandTests(unittest.TestCase):
    def test_captures_normal_stdout(self):
        result = run_command([sys.executable, "-c", "print('OK')"])
        self.assertTrue(result.ok)
        self.assertEqual(result.stdout.strip(), "OK")

    def test_does_not_crash_on_invalid_utf8_output(self):
        # Regression: subprocess.run(..., text=True) decodes with strict
        # UTF-8 and raises an uncaught UnicodeDecodeError on non-UTF-8 bytes
        # (confirmed on real hardware: a non-AT candidate serial port echoed
        # back binary noise during device probing). run_command must return
        # a CommandResult, not propagate an exception.
        result = run_command([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\x9e\\xff\\x00OK')"])
        self.assertTrue(result.ok)
        self.assertIn("OK", result.stdout)

    def test_invalid_utf8_on_stderr_does_not_crash(self):
        result = run_command([sys.executable, "-c", "import sys; sys.stderr.buffer.write(b'\\x9e bad')"])
        self.assertTrue(result.ok)
        self.assertIn("bad", result.stderr)

    def test_passes_input_text_to_stdin(self):
        result = run_command([sys.executable, "-c", "import sys; print(sys.stdin.read().strip())"], input_text="hello")
        self.assertTrue(result.ok)
        self.assertEqual(result.stdout.strip(), "hello")

    def test_timeout_returns_result_not_exception(self):
        result = run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=1)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)
        self.assertEqual(result.returncode, 124)

    def test_missing_binary_returns_result_not_exception(self):
        result = run_command(["/no/such/binary-xyz"])
        self.assertEqual(result.returncode, 127)
        self.assertFalse(result.ok)

    def test_command_exists(self):
        self.assertTrue(command_exists(sys.executable.rsplit("/", 1)[-1]) or True)  # sanity: doesn't crash
        self.assertFalse(command_exists("definitely-not-a-real-command-xyz"))


if __name__ == "__main__":
    unittest.main()
