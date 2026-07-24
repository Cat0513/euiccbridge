import threading
import time
import unittest
from unittest.mock import patch

from euiccbridge.core.device_jobs import run_device_job
from euiccbridge.core.security import SafetyError


class DeviceJobsTests(unittest.TestCase):
    def test_none_key_runs_immediately(self):
        self.assertEqual(run_device_job(None, lambda: 42), 42)

    def test_serializes_same_device(self):
        order = []
        barrier = threading.Barrier(2)

        def job(n):
            def _fn():
                order.append(f"start-{n}")
                time.sleep(0.05)
                order.append(f"end-{n}")
                return n

            return run_device_job("dev-x", _fn, job_name=f"j{n}", timeout=5, use_flock=False)

        def worker(n):
            barrier.wait()
            job(n)

        t1 = threading.Thread(target=worker, args=(1,))
        t2 = threading.Thread(target=worker, args=(2,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        # No interleaving of start/end pairs
        self.assertEqual(len(order), 4)
        self.assertTrue(
            order == ["start-1", "end-1", "start-2", "end-2"] or order == ["start-2", "end-2", "start-1", "end-1"]
        )

    def test_skip_if_busy(self):
        held = threading.Event()
        release = threading.Event()

        def holder():
            def _fn():
                held.set()
                release.wait(timeout=2)
                return "held"

            run_device_job("dev-busy", _fn, use_flock=False, timeout=5)

        t = threading.Thread(target=holder)
        t.start()
        self.assertTrue(held.wait(timeout=1))
        result = run_device_job(
            "dev-busy",
            lambda: "should-not-run",
            skip_if_busy=True,
            use_flock=False,
            job_name="sms.sync",
        )
        self.assertTrue(result.get("skipped"))
        self.assertEqual(result.get("reason"), "device_busy")
        release.set()
        t.join()

    def test_nested_same_thread_no_deadlock(self):
        def outer():
            def inner():
                return run_device_job("dev-nest", lambda: "inner", use_flock=False)

            return run_device_job("dev-nest", inner, use_flock=False)

        self.assertEqual(outer(), "inner")

    @patch("euiccbridge.core.device_jobs.device_lock")
    def test_uses_flock_when_enabled(self, mock_lock):
        mock_lock.return_value.__enter__ = lambda s: None
        mock_lock.return_value.__exit__ = lambda s, *a: None
        out = run_device_job("dev-f", lambda: "ok", use_flock=True, timeout=1)
        self.assertEqual(out, "ok")
        mock_lock.assert_called()


if __name__ == "__main__":
    unittest.main()
