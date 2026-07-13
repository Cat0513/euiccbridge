#!/usr/bin/env python3
"""Reference SMS notification dispatcher.

Deliberately NOT part of the `euiccbridge` package. This is a policy/consumer
script: it reads new messages through the CLI's stable JSON contract
(`euiccbridge sms list --since-id ...`) and fans them out to generic hooks
(a webhook POST and/or a shell command). It knows nothing about AT/PDU/SQLite
internals -- that's the whole point of the decoupling.

Run this on its own timer (see euiccbridge-sms-notify.timer), separate from
the euiccbridge-sms-sync.timer that actually pulls messages off the modem.
`sms_notify` only ever reads the already-synced local store via the CLI; it
never touches the modem itself.

Usage:
    python3 sms_notify.py /path/to/notify.config.json

notify.config.json fields:
    cursor_path         (required) where to persist "last dispatched id"
    euiccbridge_config  (optional) --config path to pass to `euiccbridge`
    device              (optional) --device label to pass to `euiccbridge`;
                         required if more than one physical device is
                         attached (run one sms_notify.py instance, with its
                         own cursor_path, per device you want notifications
                         for -- same pattern as euiccbridge-sms-sync@.timer)
    webhook_url         (optional) POST each new message here as JSON
    hook_command        (optional) shell command; each new message's JSON is
                         piped to its stdin

On a hook failure, dispatch stops for this run and the cursor is NOT
advanced past the failed message -- it will be retried (and nothing after it
skipped) on the next run.
"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import List, Optional


def _load_notify_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _read_cursor(cursor_path: str) -> int:
    p = Path(cursor_path)
    if not p.exists():
        return 0
    try:
        return int(p.read_text().strip() or "0")
    except ValueError:
        return 0


def _write_cursor(cursor_path: str, value: int) -> None:
    p = Path(cursor_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(value))


def fetch_new_messages(euiccbridge_config: Optional[str], since_id: int, device: Optional[str] = None) -> List[dict]:
    cmd = [sys.executable, "-m", "euiccbridge"]
    if euiccbridge_config:
        cmd += ["--config", euiccbridge_config]
    if device:
        cmd += ["--device", device]
    cmd += ["sms", "list", "--no-sync", "--reveal", "--since-id", str(since_id), "--json"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"euiccbridge sms list failed: {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if not payload.get("ok"):
        raise RuntimeError(f"euiccbridge sms list returned ok=false: {payload}")
    return payload.get("messages", [])


def dispatch_webhook(url: str, message: dict, timeout: int = 10) -> None:
    body = json.dumps(message).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"webhook returned status {resp.status}")


def dispatch_command(command: str, message: dict, timeout: int = 10) -> None:
    result = subprocess.run(command, input=json.dumps(message), capture_output=True, text=True, shell=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f"hook_command failed (exit {result.returncode}): {result.stderr.strip()}")


def dispatch_message(message: dict, config: dict) -> None:
    if config.get("webhook_url"):
        dispatch_webhook(config["webhook_url"], message)
    if config.get("hook_command"):
        dispatch_command(config["hook_command"], message)


def run(notify_config_path: str) -> dict:
    config = _load_notify_config(notify_config_path)
    cursor_path = config["cursor_path"]
    cursor = _read_cursor(cursor_path)

    messages = fetch_new_messages(config.get("euiccbridge_config"), cursor, device=config.get("device"))
    dispatched = 0
    for message in messages:
        try:
            dispatch_message(message, config)
        except Exception as exc:
            # System boundary: any hook failure must become a structured
            # result, not an unhandled crash, and must not advance the
            # cursor past the failed message.
            return {"ok": False, "dispatched": dispatched, "stopped_at_id": message["id"], "error": str(exc)}
        cursor = message["id"]
        _write_cursor(cursor_path, cursor)
        dispatched += 1

    return {"ok": True, "dispatched": dispatched, "cursor": cursor}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: sms_notify.py <notify_config.json>", file=sys.stderr)
        return 2
    result = run(sys.argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
