#!/usr/bin/env python3
"""SMS-to-email hook for sms_notify.py's hook_command.

Reads one message's JSON off stdin (the shape sms_notify.py's
dispatch_command sends -- a single message dict, unmasked since
sms_notify.py always calls `sms list --reveal`) and emails it via SMTP.
Deliberately not part of the euiccbridge package, matching sms_notify.py's
own decoupling: this only knows the message JSON shape, not AT/PDU/SQLite.

Wire it in via sms_notify.config.json:
    "hook_command": "python3 /path/to/sms_email_notify.py /path/to/email_notify.config.json"

email_notify.config.json fields:
    smtp_host      (required)
    smtp_port      (required) 587 for STARTTLS, 465 for implicit TLS
    smtp_user      (required)
    smtp_password  (required) use an app-specific password, not your real
                   account password -- this file should be root-readable
                   only (chmod 600), same expectation as euiccbridge's own
                   config.json
    use_tls        (optional, default true) ignored for port 465, which is
                   always implicit TLS; set false to send unencrypted on
                   another port (only for a trusted local relay)
    from_addr      (required)
    to_addr        (required)
"""

from __future__ import annotations

import json
import smtplib
import ssl
import sys
from email.message import EmailMessage


def _load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def format_email(message: dict) -> EmailMessage:
    direction = message.get("direction")
    number = message.get("number", "unknown")
    text = message.get("text", "")
    timestamp = message.get("timestamp") or ""
    device_label = message.get("device_label")

    subject = f"New SMS from {number}" if direction == "in" else f"Sent SMS to {number}"

    body_lines = [f"Number: {number}", f"Direction: {direction}"]
    if device_label:
        body_lines.append(f"Device: {device_label}")
    if timestamp:
        body_lines.append(f"Timestamp: {timestamp}")
    body_lines.append("")
    body_lines.append(text)

    email = EmailMessage()
    email["Subject"] = subject
    email.set_content("\n".join(body_lines))
    return email


def send_email(message: dict, config: dict) -> None:
    email = format_email(message)
    email["From"] = config["from_addr"]
    email["To"] = config["to_addr"]

    host = config["smtp_host"]
    port = int(config["smtp_port"])
    use_tls = config.get("use_tls", True)

    if port == 465:
        server = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=15)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
    try:
        if port != 465 and use_tls:
            server.starttls(context=ssl.create_default_context())
        server.login(config["smtp_user"], config["smtp_password"])
        server.send_message(email)
    finally:
        server.quit()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: sms_email_notify.py <email_notify.config.json>", file=sys.stderr)
        return 2
    config = _load_config(sys.argv[1])
    try:
        message = json.load(sys.stdin)
    except ValueError as exc:
        print(f"failed to parse message JSON from stdin: {exc}", file=sys.stderr)
        return 1
    try:
        send_email(message, config)
    except Exception as exc:
        print(f"failed to send email: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
