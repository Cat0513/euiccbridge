import os
import tempfile
import time
import unittest

from euiccbridge.core.sms_store import count_sent_since, insert_incoming, insert_outgoing, query_messages


class SmsStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "sms.db")

    def test_insert_and_query_incoming(self):
        insert_incoming(self.db_path, "10086", "hello", "received_unread", "2024-07-11T10:00:00+08:00")
        messages = query_messages(self.db_path)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["number"], "10086")
        self.assertEqual(messages[0]["text"], "hello")
        self.assertEqual(messages[0]["direction"], "in")

    def test_insert_and_query_outgoing(self):
        insert_outgoing(self.db_path, "10086", "hi there", "sent")
        messages = query_messages(self.db_path, direction="out")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["direction"], "out")
        self.assertIsNone(messages[0]["device_timestamp"])

    def test_query_orders_newest_first(self):
        insert_incoming(self.db_path, "10086", "first", "received_read", None)
        insert_incoming(self.db_path, "10086", "second", "received_read", None)
        messages = query_messages(self.db_path)
        self.assertEqual(messages[0]["text"], "second")
        self.assertEqual(messages[1]["text"], "first")

    def test_query_direction_filter(self):
        insert_incoming(self.db_path, "10086", "in msg", "received_read", None)
        insert_outgoing(self.db_path, "10086", "out msg", "sent")
        self.assertEqual(len(query_messages(self.db_path, direction="in")), 1)
        self.assertEqual(len(query_messages(self.db_path, direction="out")), 1)
        self.assertEqual(len(query_messages(self.db_path)), 2)

    def test_count_sent_since(self):
        now = int(time.time())
        insert_outgoing(self.db_path, "10086", "a", "sent")
        insert_outgoing(self.db_path, "10086", "b", "failed")
        self.assertEqual(count_sent_since(self.db_path, now - 10), 1)
        self.assertEqual(count_sent_since(self.db_path, now + 10_000), 0)


if __name__ == "__main__":
    unittest.main()
