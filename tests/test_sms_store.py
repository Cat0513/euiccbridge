import os
import sqlite3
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

    def test_since_id_returns_oldest_first_after_cursor(self):
        id1 = insert_incoming(self.db_path, "10086", "one", "received_read", None)
        id2 = insert_incoming(self.db_path, "10086", "two", "received_read", None)
        id3 = insert_incoming(self.db_path, "10086", "three", "received_read", None)
        messages = query_messages(self.db_path, since_id=id1)
        self.assertEqual([m["id"] for m in messages], [id2, id3])
        self.assertEqual([m["text"] for m in messages], ["two", "three"])

    def test_since_id_zero_returns_everything_oldest_first(self):
        insert_incoming(self.db_path, "10086", "one", "received_read", None)
        insert_incoming(self.db_path, "10086", "two", "received_read", None)
        messages = query_messages(self.db_path, since_id=0)
        self.assertEqual([m["text"] for m in messages], ["one", "two"])

    def test_since_id_respects_limit_without_skipping(self):
        ids = [insert_incoming(self.db_path, "10086", str(i), "received_read", None) for i in range(5)]
        messages = query_messages(self.db_path, since_id=0, limit=2)
        self.assertEqual([m["id"] for m in messages], ids[:2])

    def test_since_id_no_new_messages(self):
        last_id = insert_incoming(self.db_path, "10086", "one", "received_read", None)
        self.assertEqual(query_messages(self.db_path, since_id=last_id), [])

    def test_wal_mode_enabled(self):
        insert_incoming(self.db_path, "10086", "one", "received_read", None)
        conn = sqlite3.connect(self.db_path)
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
        finally:
            conn.close()

    def test_writer_and_reader_do_not_block_each_other_under_wal(self):
        insert_incoming(self.db_path, "10086", "one", "received_read", None)
        writer = sqlite3.connect(self.db_path, timeout=0)
        reader = sqlite3.connect(self.db_path, timeout=0)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(
                "INSERT INTO sms_messages (direction, number, text, status, device_timestamp, ingested_at, part_count) "
                "VALUES ('in', '10086', 'two', 'received_read', NULL, 0, 1)"
            )
            # Under WAL, a concurrent read should succeed without waiting for
            # the writer's transaction to commit.
            row = reader.execute("SELECT COUNT(*) FROM sms_messages").fetchone()
            self.assertEqual(row[0], 1)  # writer's uncommitted insert isn't visible yet, but the read itself doesn't block/error
            writer.commit()
        finally:
            writer.close()
            reader.close()


if __name__ == "__main__":
    unittest.main()
