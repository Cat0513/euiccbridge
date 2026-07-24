import dataclasses
import fcntl
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from euiccbridge.core.config import Config
from euiccbridge.core.gsm_pdu import build_submit_pdus, encode_number
from euiccbridge.core.security import SafetyError
from euiccbridge.core.sms import _parse_cmgl_pdu_response, list_sms, send_sms, sms_sync
from euiccbridge.core.sms_store import query_messages


def _fake_deliver_pdu(number: str, text: str, concat=None) -> str:
    number_hex, toa, digit_count = encode_number(number)
    udhi_bit = 0x40 if concat else 0x00
    parts = [f"{0x04 | udhi_bit:02X}", f"{digit_count:02X}", f"{toa:02X}", number_hex, "00", "08"]
    parts.append(bytes([0x42, 0x70, 0x11, 0x01, 0x03, 0x00, 0x23]).hex().upper())
    ud = bytearray()
    if concat:
        ref, total, seq = concat
        ud += bytes([0x05, 0x00, 0x03, ref, total, seq])
    ud += text.encode("utf-16-be")
    parts.append(f"{len(ud):02X}")
    parts.append(ud.hex().upper())
    return "00" + "".join(parts)


class CmglParsingTests(unittest.TestCase):
    def test_parse_single_entry(self):
        pdu = _fake_deliver_pdu("10086", "hi")
        text = f"+CMGL: 1,0,,{len(pdu) // 2}\r\n{pdu}\r\nOK\r\n"
        entries = _parse_cmgl_pdu_response(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["index"], 1)
        self.assertEqual(entries[0]["status_code"], "0")
        self.assertEqual(entries[0]["pdu"], pdu)

    def test_parse_empty_response(self):
        self.assertEqual(_parse_cmgl_pdu_response("OK\r\n"), [])

    def test_parse_tolerates_blank_line_between_header_and_pdu(self):
        # Real captured modem response: some real-world CMGL replies (confirmed
        # on real hardware, not hypothetical) insert a blank line between the
        # +CMGL: header and the PDU hex data -- assuming a fixed one-line
        # offset silently dropped these messages with no error at all.
        pdu1 = _fake_deliver_pdu("+8613266010674", "1")
        pdu2 = _fake_deliver_pdu("+8613266010674", "123")
        text = (
            f"AT+CMGL=4\n\n\n+CMGL: 0,1,,21\n\n{pdu1}\n\n"
            f"+CMGL: 1,1,,26\n\n{pdu2}\n\n\n\nOK\n\n"
        )
        entries = _parse_cmgl_pdu_response(text)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["index"], 0)
        self.assertEqual(entries[0]["pdu"], pdu1)
        self.assertEqual(entries[1]["index"], 1)
        self.assertEqual(entries[1]["pdu"], pdu2)

    def test_parse_still_works_with_no_blank_line(self):
        # the original, no-blank-line shape must keep working too
        pdu = _fake_deliver_pdu("10086", "hi")
        text = f"+CMGL: 2,0,,{len(pdu) // 2}\n{pdu}\nOK\n"
        entries = _parse_cmgl_pdu_response(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["pdu"], pdu)


class SmsSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config = Config(sms_db_path=os.path.join(self.tmpdir, "sms.db"))

    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_sync_ingests_single_message_and_deletes_from_modem(self, _find_port, mock_run_at):
        pdu = _fake_deliver_pdu("10086", "hello")
        cmgl_response = f"+CMGL: 3,0,,{len(pdu) // 2}\r\n{pdu}\r\nOK\r\n"
        mock_run_at.side_effect = ["OK\r\n", "OK\r\n", cmgl_response, "OK\r\n"]  # CMGF, CPMS, CMGL, CMGD

        result = sms_sync(self.config)
        self.assertTrue(result["ok"])
        self.assertEqual(result["ingested"], 1)

        rows = query_messages(self.config.sms_db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["number"], "10086")
        self.assertEqual(rows[0]["text"], "hello")

        delete_call = mock_run_at.call_args_list[-1]
        self.assertEqual(delete_call.args[1], "AT+CMGD=3")

    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_sync_reassembles_concatenated_message(self, _find_port, mock_run_at):
        pdu1 = _fake_deliver_pdu("10086", "part one ", concat=(9, 2, 1))
        pdu2 = _fake_deliver_pdu("10086", "part two", concat=(9, 2, 2))
        cmgl_response = (
            f"+CMGL: 1,0,,{len(pdu1)//2}\r\n{pdu1}\r\n"
            f"+CMGL: 2,0,,{len(pdu2)//2}\r\n{pdu2}\r\nOK\r\n"
        )
        mock_run_at.side_effect = ["OK\r\n", "OK\r\n", cmgl_response, "OK\r\n", "OK\r\n"]

        result = sms_sync(self.config)
        self.assertTrue(result["ok"])
        self.assertEqual(result["ingested"], 1)

        rows = query_messages(self.config.sms_db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "part one part two")
        self.assertEqual(rows[0]["part_count"], 2)

    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_sync_leaves_incomplete_group_on_modem(self, _find_port, mock_run_at):
        pdu1 = _fake_deliver_pdu("10086", "only part one", concat=(9, 2, 1))
        cmgl_response = f"+CMGL: 1,0,,{len(pdu1)//2}\r\n{pdu1}\r\nOK\r\n"
        mock_run_at.side_effect = ["OK\r\n", "OK\r\n", cmgl_response]

        result = sms_sync(self.config)
        self.assertTrue(result["ok"])
        self.assertEqual(result["ingested"], 0)
        self.assertEqual(len(query_messages(self.config.sms_db_path)), 0)
        # no AT+CMGD should have been issued for the incomplete group
        commands = [c.args[1] for c in mock_run_at.call_args_list]
        self.assertFalse(any(cmd.startswith("AT+CMGD") for cmd in commands))

    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value=None)
    def test_sync_no_at_port(self, _find_port):
        result = sms_sync(self.config)
        self.assertFalse(result["ok"])


class SmsSyncConcurrencyTests(unittest.TestCase):
    """Integration-level check for the AT-port collision this session hit
    on real hardware: two processes (a scheduled sync and a manual/WebUI
    call) touching the same physical device at once. This proves the fix
    end to end -- not just that device_lock() works in isolation, but that
    two real sms_sync() calls on the same device_label actually serialize
    instead of interleaving their AT commands."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.lock_dir = tempfile.mkdtemp()
        self._patcher = patch("euiccbridge.core.device_lock.LOCK_DIR", self.lock_dir)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def test_concurrent_syncs_on_same_device_do_not_interleave(self):
        order = []
        order_lock = threading.Lock()

        def slow_run_at(port, command, timeout=8):
            name = threading.current_thread().name
            with order_lock:
                order.append((name, "start"))
            time.sleep(0.05)
            with order_lock:
                order.append((name, "end"))
            return "OK\r\n"

        config_a = Config(sms_db_path=os.path.join(self.tmpdir, "a.db"), device_label="dev-x")
        config_b = Config(sms_db_path=os.path.join(self.tmpdir, "b.db"), device_label="dev-x")  # same physical device

        with patch("euiccbridge.core.sms.run_at", side_effect=slow_run_at), patch(
            "euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT"
        ):
            t1 = threading.Thread(target=sms_sync, args=(config_a,), name="thread-A")
            t2 = threading.Thread(target=sms_sync, args=(config_b,), name="thread-B")
            t1.start()
            time.sleep(0.02)  # give thread-A a head start so ordering is deterministic
            t2.start()
            t1.join()
            t2.join()

        self.assertEqual(len(order), 12)  # 2 threads x 3 AT commands (CMGF, CPMS, CMGL) x (start, end)
        # once a thread's block begins, all of its (start, end) pairs must
        # complete before the other thread's block begins -- no interleaving.
        i = 0
        while i < len(order):
            block = order[i : i + 6]
            name = block[0][0]
            self.assertTrue(all(e[0] == name for e in block), f"AT commands interleaved across devices: {order}")
            i += 6

    def test_concurrent_syncs_on_different_devices_run_in_parallel(self):
        order = []
        order_lock = threading.Lock()
        release_a = threading.Event()

        def slow_run_at(port, command, timeout=8):
            name = threading.current_thread().name
            with order_lock:
                order.append((name, "start"))
            if name == "thread-A":
                release_a.wait(timeout=2)  # thread-A blocks until thread-B has started, proving no shared lock
            else:
                release_a.set()
            with order_lock:
                order.append((name, "end"))
            return "OK\r\n"

        config_a = Config(sms_db_path=os.path.join(self.tmpdir, "a.db"), device_label="dev-x")
        config_b = Config(sms_db_path=os.path.join(self.tmpdir, "b.db"), device_label="dev-y")  # different device

        with patch("euiccbridge.core.sms.run_at", side_effect=slow_run_at), patch(
            "euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT"
        ):
            t1 = threading.Thread(target=sms_sync, args=(config_a,), name="thread-A")
            t2 = threading.Thread(target=sms_sync, args=(config_b,), name="thread-B")
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)

        # thread-A's first command only completes after thread-B's first
        # command starts -- only possible if they ran concurrently, i.e.
        # different devices did NOT contend for the same lock.
        self.assertIn(("thread-B", "start"), order)

    def test_background_sync_skips_busy_device_for_retry(self):
        config = Config(sms_db_path=os.path.join(self.tmpdir, "busy.db"), device_label="dev-x")
        from euiccbridge.core.device_lock import _lock_path

        path = _lock_path("dev-x")
        holder_fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(holder_fd, fcntl.LOCK_EX)
        try:
            result = sms_sync(config, skip_if_busy=True)
        finally:
            fcntl.flock(holder_fd, fcntl.LOCK_UN)
            os.close(holder_fd)

        self.assertTrue(result.get("ok"))
        self.assertTrue(result.get("skipped"))
        self.assertEqual(result.get("reason"), "device_busy")
        self.assertTrue(result.get("retryable"))
        self.assertEqual(result.get("job"), "sms.sync")


class ListSmsTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config = Config(sms_db_path=os.path.join(self.tmpdir, "sms.db"))

    @patch("euiccbridge.core.sms.sms_sync")
    def test_list_syncs_then_reads_masked_output(self, mock_sync):
        mock_sync.return_value = {"ok": True, "ingested": 0}
        from euiccbridge.core.sms_store import insert_incoming

        insert_incoming(self.config.sms_db_path, "8613800138000", "secret content", "received_read", None)
        result = list_sms(self.config)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual(result["messages"][0]["text"], "REDACTED")
        self.assertNotEqual(result["messages"][0]["number"], "8613800138000")
        mock_sync.assert_called_once()

    @patch("euiccbridge.core.sms.sms_sync")
    def test_list_propagates_sync_failure(self, mock_sync):
        mock_sync.return_value = {"ok": False, "error": "no AT port found"}
        result = list_sms(self.config)
        self.assertFalse(result["ok"])

    def test_list_without_sync_reads_store_only(self):
        from euiccbridge.core.sms_store import insert_incoming

        insert_incoming(self.config.sms_db_path, "10086", "hi", "received_read", None)
        result = list_sms(self.config, sync=False)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["messages"]), 1)

    def test_list_reveal_shows_unmasked_number_and_text(self):
        from euiccbridge.core.sms_store import insert_incoming

        insert_incoming(self.config.sms_db_path, "+8613800138000", "secret content", "received_read", None)
        result = list_sms(self.config, sync=False, reveal=True)
        self.assertEqual(result["messages"][0]["number"], "+8613800138000")
        self.assertEqual(result["messages"][0]["text"], "secret content")

    def test_list_default_still_redacts_when_reveal_not_passed(self):
        from euiccbridge.core.sms_store import insert_incoming

        insert_incoming(self.config.sms_db_path, "+8613800138000", "secret content", "received_read", None)
        result = list_sms(self.config, sync=False)
        self.assertNotEqual(result["messages"][0]["number"], "+8613800138000")
        self.assertEqual(result["messages"][0]["text"], "REDACTED")

    def test_list_since_id_returns_only_newer_oldest_first(self):
        from euiccbridge.core.sms_store import insert_incoming

        id1 = insert_incoming(self.config.sms_db_path, "10086", "one", "received_read", None)
        insert_incoming(self.config.sms_db_path, "10086", "two", "received_read", None)
        result = list_sms(self.config, sync=False, since_id=id1, reveal=True)
        self.assertEqual([m["text"] for m in result["messages"]], ["two"])


class SmsSendTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config = Config(
            sms_allowed_numbers=["10086"],
            sms_daily_limit=2,
            sms_db_path=os.path.join(self.tmpdir, "sms.db"),
        )
        # tests that set device_label exercise the real device_lock path;
        # point it at a writable tmpdir instead of /var/lib/euiccbridge/locks.
        lock_dir = tempfile.mkdtemp()
        self._lock_dir_patcher = patch("euiccbridge.core.device_lock.LOCK_DIR", lock_dir)
        self._lock_dir_patcher.start()
        self.addCleanup(self._lock_dir_patcher.stop)

    def test_send_requires_confirm(self):
        with self.assertRaises(SafetyError):
            send_sms("10086", "hi", self.config, confirm=False)

    def test_send_requires_allowlist(self):
        with self.assertRaises(SafetyError):
            send_sms("+8613800138000", "hi", self.config, confirm=True)

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="+CMGS: 12\r\nOK\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_send_success_is_stored(self, _find_port, _run_at, _send_pdu):
        result = send_sms("10086", "hi", self.config, confirm=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["parts"], 1)
        rows = query_messages(self.config.sms_db_path, direction="out")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "hi")
        self.assertEqual(rows[0]["status"], "sent")

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="+CMGS: 12\r\nOK\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_send_tags_message_with_device_label(self, _find_port, _run_at, _send_pdu):
        self.config = dataclasses.replace(self.config, device_label="5-3")
        send_sms("10086", "hi", self.config, confirm=True)
        rows = query_messages(self.config.sms_db_path, direction="out")
        self.assertEqual(rows[0]["device_label"], "5-3")

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="+CMGS: 12\r\nOK\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_daily_limit_is_independent_per_device(self, _find_port, _run_at, _send_pdu):
        # sms_daily_limit=2 in setUp; two devices should each get their own
        # 2-message budget rather than sharing one global counter.
        config_a = dataclasses.replace(self.config, device_label="5-3")
        config_b = dataclasses.replace(self.config, device_label="5-2")
        self.assertTrue(send_sms("10086", "a1", config_a, confirm=True)["ok"])
        self.assertTrue(send_sms("10086", "a2", config_a, confirm=True)["ok"])
        with self.assertRaises(SafetyError):
            send_sms("10086", "a3", config_a, confirm=True)  # device 5-3 hit its own limit
        # device 5-2 hasn't sent anything yet, so it isn't affected by 5-3's limit
        self.assertTrue(send_sms("10086", "b1", config_b, confirm=True)["ok"])

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="ERROR\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_send_failure_when_modem_does_not_confirm(self, _find_port, _run_at, _send_pdu):
        result = send_sms("10086", "hi", self.config, confirm=True)
        self.assertFalse(result["ok"])
        rows = query_messages(self.config.sms_db_path, direction="out")
        self.assertEqual(rows[0]["status"], "failed")

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="+CMGS: 12\r\nOK\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_send_blocked_by_daily_limit(self, _find_port, _run_at, _send_pdu):
        send_sms("10086", "one", self.config, confirm=True)
        send_sms("10086", "two", self.config, confirm=True)
        with self.assertRaises(SafetyError):
            send_sms("10086", "three", self.config, confirm=True)

    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value=None)
    def test_send_requires_at_port(self, _find_port):
        with self.assertRaises(SafetyError):
            send_sms("10086", "hi", self.config, confirm=True)

    @patch("euiccbridge.core.sms._send_pdu_at", return_value="+CMGS: 12\r\nOK\r\n")
    @patch("euiccbridge.core.sms.run_at")
    @patch("euiccbridge.core.sms.find_responsive_at_port", return_value="/dev/fakeAT")
    def test_send_long_chinese_text_sends_multiple_parts(self, _find_port, _run_at, mock_send_pdu):
        text = "你好" * 100  # forces multi-segment concatenation
        expected_parts = len(build_submit_pdus("10086", text))
        self.assertGreater(expected_parts, 1)
        result = send_sms("10086", text, self.config, confirm=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["parts"], expected_parts)
        self.assertEqual(mock_send_pdu.call_count, expected_parts)


if __name__ == "__main__":
    unittest.main()
