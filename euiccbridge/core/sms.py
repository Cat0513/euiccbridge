from __future__ import annotations

import os
import re
import time
from typing import Dict, List, Optional

from . import sms_store
from .config import Config
from .device import find_responsive_at_port, open_at_serial, read_serial_until, run_at
from .device_jobs import run_for_config
from .gsm_pdu import DecodedPdu, build_submit_pdus, decode_deliver_pdu
from .security import SafetyError, audit_event, ensure_allowlisted_number, mask_identifier, require_confirm


# AT+CMGL PDU-mode status codes (3GPP TS 27.005).
CMGL_STATUS_LABELS = {
    "0": "received_unread",
    "1": "received_read",
    "2": "stored_unsent",
    "3": "stored_sent",
    "4": "all",
}

_CMGL_HEADER_RE = re.compile(r"\+CMGL:\s*(\d+),(\d+),,(\d+)")


def _select_storage(at_port: str, config: Config) -> None:
    run_at(at_port, f'AT+CPMS="{config.sms_storage}","{config.sms_storage}","{config.sms_storage}"', timeout=5)


def _enter_pdu_mode(at_port: str) -> None:
    run_at(at_port, "AT+CMGF=0", timeout=5)


def _parse_cmgl_pdu_response(text: str) -> List[Dict]:
    """Return a list of {index, status, pdu} for each message in a PDU-mode CMGL reply.

    The PDU hex data isn't always on the line immediately after the +CMGL:
    header -- some real modem responses (confirmed on real hardware, not
    just a hypothetical) insert a blank line between them, apparently
    depending on message timing/buffering, not consistently. Assuming a
    fixed one-line offset silently dropped real, successfully-registered
    messages: the header matched fine, but `lines[i+1]` landed on the blank
    line instead of the PDU, so `pdu_line` was empty and the whole entry
    got skipped without any error. Skip blank lines instead of assuming a
    fixed offset."""
    lines = text.splitlines()
    entries = []
    i = 0
    while i < len(lines):
        match = _CMGL_HEADER_RE.search(lines[i])
        if match:
            index, status_code, _length = match.groups()
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            pdu_line = lines[j].strip() if j < len(lines) else ""
            if pdu_line:
                entries.append({"index": int(index), "status_code": status_code, "pdu": pdu_line})
            i = j + 1
            continue
        i += 1
    return entries


def _group_and_decode(entries: List[Dict]) -> List[Dict]:
    """Decode PDUs and group multi-part (concatenated) messages.

    Returns a list of {indexes: [...], status, decoded: DecodedPdu, part_count}
    for messages that are complete and ready to persist+delete. Incomplete
    concatenated groups are omitted (left for the next sync).
    """
    singles: List[Dict] = []
    groups: Dict[tuple, Dict] = {}

    for entry in entries:
        try:
            decoded = decode_deliver_pdu(entry["pdu"])
        except (ValueError, IndexError):
            continue
        status = CMGL_STATUS_LABELS.get(entry["status_code"], entry["status_code"])
        if decoded.concat_total and decoded.concat_total > 1:
            key = (decoded.number, decoded.concat_ref)
            group = groups.setdefault(key, {"parts": {}, "total": decoded.concat_total, "status": status})
            group["parts"][decoded.concat_seq] = (entry["index"], decoded)
        else:
            singles.append({"indexes": [entry["index"]], "status": status, "decoded": decoded, "part_count": 1})

    ready = list(singles)
    for group in groups.values():
        if len(group["parts"]) < group["total"]:
            continue  # incomplete; wait for remaining parts on a future sync
        ordered = [group["parts"][seq] for seq in sorted(group["parts"])]
        text = "".join(decoded.text for _, decoded in ordered)
        first_decoded = ordered[0][1]
        merged = DecodedPdu(
            number=first_decoded.number,
            text=text,
            timestamp=first_decoded.timestamp,
            alphabet=first_decoded.alphabet,
        )
        ready.append(
            {
                "indexes": [index for index, _ in ordered],
                "status": group["status"],
                "decoded": merged,
                "part_count": len(ordered),
            }
        )
    return ready


def sms_sync(config: Optional[Config] = None, *, skip_if_busy: bool = False) -> dict:
    """Pull messages off the modem, persist them to the local store, and
    clear modem storage so it never fills up. Safe to call repeatedly.

    Uses the per-device job gate (P3): background callers pass
    ``skip_if_busy=True`` so interactive eSIM/CFUN jobs are never blocked
    by a sync tick, and sync skips cleanly when the device is busy.
    """
    config = config or Config()

    def _body() -> dict:
        at_port = find_responsive_at_port(config)
        if not at_port:
            return {"ok": False, "error": "no AT port found"}
        try:
            _enter_pdu_mode(at_port)
            _select_storage(at_port, config)
            raw = run_at(at_port, "AT+CMGL=4", timeout=15)
        except OSError as exc:
            return {"ok": False, "error": f"failed to open {at_port}: {exc}"}
        if "Permission denied" in raw:
            return {
                "ok": False,
                "error": (
                    f"permission denied opening {at_port}; run as root or add the user "
                    "to the modem device group"
                ),
            }

        entries = _parse_cmgl_pdu_response(raw)
        ready = _group_and_decode(entries)

        ingested = 0
        for item in ready:
            decoded: DecodedPdu = item["decoded"]
            sms_store.insert_incoming(
                config.sms_db_path,
                decoded.number,
                decoded.text,
                item["status"],
                decoded.timestamp,
                part_count=item["part_count"],
                device_label=config.device_label,
            )
            for index in item["indexes"]:
                run_at(at_port, f"AT+CMGD={index}", timeout=5)
            ingested += 1

        return {
            "ok": True,
            "ingested": ingested,
            "pending_on_modem": len(entries) - sum(len(i["indexes"]) for i in ready),
        }

    return run_for_config(
        config,
        _body,
        job_name="sms.sync",
        timeout=20.0,
        skip_if_busy=skip_if_busy,
        flock_timeout=0.0 if skip_if_busy else 20.0,
    )


def list_sms(
    config: Optional[Config] = None,
    *,
    sync: bool = True,
    limit: int = 50,
    reveal: bool = False,
    since_id: Optional[int] = None,
) -> dict:
    config = config or Config()
    sync_result = None
    if sync:
        sync_result = sms_sync(config)
        if not sync_result.get("ok"):
            return sync_result

    rows = sms_store.query_messages(config.sms_db_path, limit=limit, since_id=since_id, device_label=config.device_label)
    if reveal:
        audit_event("sms.list", "revealed", {"count": len(rows)}, config.audit_path)
    messages = [
        {
            "id": row["id"],
            "direction": row["direction"],
            "number": row["number"] if reveal else mask_identifier(row["number"]),
            "status": row["status"],
            "timestamp": row["device_timestamp"],
            "text": row["text"] if reveal else "REDACTED",
            "text_length": len(row["text"]),
            "part_count": row["part_count"],
            "device_label": row["device_label"],
        }
        for row in rows
    ]
    return {"ok": True, "messages": messages}


def _send_pdu_at(at_port: str, pdu_hex: str, tpdu_len: int, timeout: int = 15) -> str:
    """Interactive AT+CMGS in PDU mode: send length, wait for '>' prompt,
    then write "00" (default SMSC) + PDU hex, terminated with Ctrl+Z."""
    fd = open_at_serial(at_port)
    try:
        os.write(fd, f"AT+CMGS={tpdu_len}\r".encode("ascii"))
        prompt = read_serial_until(fd, [">"], timeout=5)
        if ">" not in prompt:
            return prompt
        os.write(fd, ("00" + pdu_hex).encode("ascii") + b"\x1a")
        response = read_serial_until(fd, ["+CMGS", "ERROR", "+CMS ERROR"], timeout=timeout)
        return prompt + response
    finally:
        os.close(fd)


def _start_of_local_day(ts: Optional[float] = None) -> int:
    t = time.localtime(ts)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def send_sms(number: str, text: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    config = config or Config()
    require_confirm(confirm, "SMS send")
    ensure_allowlisted_number(number, config.sms_allowed_numbers)

    sent_today = sms_store.count_sent_since(config.sms_db_path, _start_of_local_day(), device_label=config.device_label)
    if sent_today >= config.sms_daily_limit:
        raise SafetyError(f"SMS daily limit reached ({sent_today}/{config.sms_daily_limit})")

    masked_number = mask_identifier(number)
    pdus = build_submit_pdus(number, text)

    def _body() -> dict:
        at_port = find_responsive_at_port(config)
        if not at_port:
            raise SafetyError("no AT port found; cannot send SMS")

        try:
            _enter_pdu_mode(at_port)
            _select_storage(at_port, config)
            for pdu_hex, tpdu_len in pdus:
                raw = _send_pdu_at(at_port, pdu_hex, tpdu_len)
                if not (re.search(r"\+CMGS:\s*\d+", raw) and "ERROR" not in raw):
                    audit_event("sms.send", "failed", {"number": masked_number}, config.audit_path)
                    sms_store.insert_outgoing(
                        config.sms_db_path,
                        number,
                        text,
                        "failed",
                        part_count=len(pdus),
                        device_label=config.device_label,
                    )
                    return {"ok": False, "number": masked_number, "error": "modem did not confirm delivery"}
        except OSError as exc:
            audit_event("sms.send", "port_error", {"number": masked_number}, config.audit_path)
            return {"ok": False, "error": f"failed to open {at_port}: {exc}"}

        audit_event("sms.send", "sent", {"number": masked_number}, config.audit_path)
        sms_store.insert_outgoing(
            config.sms_db_path, number, text, "sent", part_count=len(pdus), device_label=config.device_label
        )
        return {"ok": True, "number": masked_number, "parts": len(pdus)}

    return run_for_config(config, _body, job_name="sms.send", timeout=60.0, flock_timeout=60.0)
