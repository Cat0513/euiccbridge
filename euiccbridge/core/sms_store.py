"""Local SMS message store.

This is the decoupling boundary between the code that owns the modem/AT port
and anything that wants to consume SMS data (CLI, MCP, a future push
notifier, a WebUI). Consumers only need to read this SQLite file; they never
need to touch the serial port or understand AT/PDU.

Numbers and text are stored in full (not masked) because that's what makes
the store useful. Redaction is applied at the CLI/API output layer, not at
rest, matching how `esim`/`device status` already behave.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS sms_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    direction TEXT NOT NULL CHECK(direction IN ('in', 'out')),
    number TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT,
    device_timestamp TEXT,
    ingested_at INTEGER NOT NULL,
    part_count INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_sms_messages_number ON sms_messages(number);
CREATE INDEX IF NOT EXISTS idx_sms_messages_ingested_at ON sms_messages(ingested_at);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive schema changes that CREATE TABLE IF NOT EXISTS won't apply
    to a pre-existing table. Guarded by checking column presence first so
    this is safe to run against both a fresh DB and an already-migrated
    one."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(sms_messages)")}
    if "device_label" not in columns:
        # existing rows predate multi-device support and can't be
        # retroactively attributed to a physical device -- they get NULL.
        conn.execute("ALTER TABLE sms_messages ADD COLUMN device_label TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sms_messages_device_label ON sms_messages(device_label)")
        conn.commit()


def _connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # WAL: one writer (sms_sync) and multiple readers (CLI, sms_notify, and
    # any future direct-SQLite consumer) shouldn't block each other.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def insert_incoming(
    db_path: str,
    number: str,
    text: str,
    status: str,
    device_timestamp: Optional[str],
    part_count: int = 1,
    device_label: Optional[str] = None,
) -> int:
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO sms_messages (direction, number, text, status, device_timestamp, ingested_at, part_count, device_label) "
            "VALUES ('in', ?, ?, ?, ?, ?, ?, ?)",
            (number, text, status, device_timestamp, int(time.time()), part_count, device_label),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def insert_outgoing(
    db_path: str,
    number: str,
    text: str,
    status: str,
    part_count: int = 1,
    device_label: Optional[str] = None,
) -> int:
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO sms_messages (direction, number, text, status, device_timestamp, ingested_at, part_count, device_label) "
            "VALUES ('out', ?, ?, ?, NULL, ?, ?, ?)",
            (number, text, status, int(time.time()), part_count, device_label),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def query_messages(
    db_path: str,
    *,
    limit: int = 50,
    direction: Optional[str] = None,
    since_id: Optional[int] = None,
    device_label: Optional[str] = None,
) -> List[dict]:
    """List messages.

    Plain calls (since_id=None) return newest-first, for humans reading
    `sms list`. Cursor calls (since_id set) return oldest-first starting
    right after the cursor, so a caller can process them in order and safely
    advance its cursor to the last id it actually handled -- never skipping
    one, even if more than `limit` are pending.
    """
    conn = _connect(db_path)
    try:
        sql = "SELECT * FROM sms_messages"
        conditions = []
        params: list = []
        if direction:
            conditions.append("direction = ?")
            params.append(direction)
        if since_id is not None:
            conditions.append("id > ?")
            params.append(since_id)
        if device_label is not None:
            # include untagged (NULL) rows too -- messages synced before
            # multi-device support existed have no device_label and would
            # otherwise become permanently invisible once a device filter
            # is applied (a strict `=` never matches NULL), even though
            # they're real history, not something belonging to some other
            # device.
            conditions.append("(device_label = ? OR device_label IS NULL)")
            params.append(device_label)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        if since_id is not None:
            sql += " ORDER BY id ASC LIMIT ?"
        else:
            sql += " ORDER BY ingested_at DESC, id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def count_sent_since(db_path: str, since_ts: int, device_label: Optional[str] = None) -> int:
    """Daily send-limit counter, scoped per physical device when
    device_label is given -- two modems sending SMS independently
    shouldn't share (and contend for) one global limit. Untagged (NULL)
    historical sends count toward every device's budget -- safer to
    slightly overcount a limit meant to prevent runaway sending than to
    silently ignore pre-multi-device history."""
    conn = _connect(db_path)
    try:
        sql = "SELECT COUNT(*) AS n FROM sms_messages WHERE direction = 'out' AND status = 'sent' AND ingested_at >= ?"
        params: list = [since_ts]
        if device_label is not None:
            sql += " AND (device_label = ? OR device_label IS NULL)"
            params.append(device_label)
        row = conn.execute(sql, params).fetchone()
        return row["n"] if row else 0
    finally:
        conn.close()
