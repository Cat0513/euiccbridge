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

notify.config.json fields (single-device shape):
    cursor_path         (required) where to persist "last dispatched id"
    euiccbridge_config  (optional) --config path to pass to `euiccbridge`
    device              (optional) --device label to pass to `euiccbridge`;
                         required if more than one physical device is
                         attached
    webhook_url         (optional) POST each new message here as JSON
    hook_command        (optional) shell command; each new message's JSON is
                         piped to its stdin

Auto-discover shape (recommended default, and what deploy/
notify.config.example.json ships): omit device/cursor_path/devices
entirely and this discovers every attached device the same way the
container entrypoint's sync loop does (a `device list` call), deriving
each device's cursor path automatically -- adding or removing a physical
device needs no config change here at all:
    {
      "euiccbridge_config": "/opt/euiccbridge/config.json",
      "hook_command": "..."
    }
Optional "cursor_dir" overrides where auto-derived cursor files live
(default "/var/lib/euiccbridge").

Multi-device shape: an explicit "devices" list, one {"device": ...,
"cursor_path": ...} per physical device -- an override for when you want
fixed cursor paths or to notify for only a subset of attached devices,
the way EUICCBRIDGE_DEVICES overrides the sync loop's auto-discovery:
    {
      "euiccbridge_config": "/opt/euiccbridge/config.json",
      "hook_command": "...",
      "devices": [
        {"device": "1-1", "cursor_path": "/var/lib/euiccbridge/notify-1-1.cursor"},
        {"device": "2-1.2.3", "cursor_path": "/var/lib/euiccbridge/notify-2-1.2.3.cursor"}
      ]
    }

In both the auto-discover and explicit "devices" shapes, webhook_url/
hook_command are shared/top-level, applied to every device's messages, and
each device's messages dispatch and advance its own cursor independently
-- one device's hook failure doesn't block another's.

On a hook failure, dispatch stops for that device's run and its cursor is
NOT advanced past the failed message -- it will be retried (and nothing
after it skipped) on the next run.
"""

from __future__ import annotations

import json
import re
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


def discover_device_labels(euiccbridge_config: Optional[str]) -> List[str]:
    """Same mechanism the container entrypoint's sync loop uses to
    auto-discover devices -- lets notify auto-derive its device list too,
    instead of requiring it hand-written and kept in sync with whatever
    physical devices happen to be attached."""
    cmd = [sys.executable, "-m", "euiccbridge"]
    if euiccbridge_config:
        cmd += ["--config", euiccbridge_config]
    cmd += ["device", "list", "--json"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"euiccbridge device list failed: {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if not payload.get("ok"):
        raise RuntimeError(f"euiccbridge device list returned ok=false: {payload}")
    return [d["label"] for d in payload.get("devices", [])]


def _default_cursor_path(cursor_dir: str, label: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", label)
    return f"{cursor_dir.rstrip('/')}/notify-{safe}.cursor"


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


def _run_one(euiccbridge_config: Optional[str], cursor_path: str, device: Optional[str], hook_config: dict) -> dict:
    cursor = _read_cursor(cursor_path)
    messages = fetch_new_messages(euiccbridge_config, cursor, device=device)
    dispatched = 0
    for message in messages:
        try:
            dispatch_message(message, hook_config)
        except Exception as exc:
            # System boundary: any hook failure must become a structured
            # result, not an unhandled crash, and must not advance the
            # cursor past the failed message.
            return {"ok": False, "dispatched": dispatched, "stopped_at_id": message["id"], "error": str(exc)}
        cursor = message["id"]
        _write_cursor(cursor_path, cursor)
        dispatched += 1

    return {"ok": True, "dispatched": dispatched, "cursor": cursor}


def run(notify_config_path: str) -> dict:
    config = _load_notify_config(notify_config_path)
    euiccbridge_config = config.get("euiccbridge_config")

    if "cursor_path" in config and "devices" not in config:
        # Legacy single-device shape: cursor_path/device at the top level,
        # flat result -- unchanged from before "devices"/auto-discovery
        # existed.
        return _run_one(euiccbridge_config, config["cursor_path"], config.get("device"), config)

    if "devices" in config:
        entries = config["devices"]
    else:
        # Neither "devices" nor "cursor_path" given -- auto-discover every
        # attached device and derive each one's cursor path, instead of
        # requiring the device list to be hand-written and kept in sync.
        cursor_dir = config.get("cursor_dir", "/var/lib/euiccbridge")
        labels = discover_device_labels(euiccbridge_config)
        if labels:
            entries = [{"device": label, "cursor_path": _default_cursor_path(cursor_dir, label)} for label in labels]
        else:
            entries = [{"device": None, "cursor_path": _default_cursor_path(cursor_dir, "default")}]

    # Dispatch and advance each device's cursor independently, so one
    # device's hook failure doesn't block another's.
    results = []
    for entry in entries:
        result = _run_one(euiccbridge_config, entry["cursor_path"], entry.get("device"), config)
        result["device"] = entry.get("device")
        results.append(result)
    return {"ok": all(r["ok"] for r in results), "results": results}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: sms_notify.py <notify_config.json>", file=sys.stderr)
        return 2
    result = run(sys.argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
