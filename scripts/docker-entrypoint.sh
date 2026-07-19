#!/bin/sh
# Container entrypoint: euiccbridge itself is a CLI, not a daemon, so this
# just loops `sms sync` (and optionally sms_notify.py) on an interval --
# the in-container equivalent of the host systemd timers in
# scripts/euiccbridge-sms-sync[@.]timer, for setups where running systemd
# units on the host isn't wanted (e.g. OpenWrt has no systemd).
#
# Every JSON config file this needs (config.json, notify.config.json,
# email_notify.config.json) is generated from environment variables on
# every start -- see scripts/generate-config.py and .env.example. Edit
# .env, not those JSON files directly; they get overwritten.
#
# Multi-device: by default this auto-discovers every physical device
# `device list` can see (as long as its character devices were passed
# through via `devices:` in compose.yaml -- see scripts/detect-devices.sh)
# and runs one `sms sync` loop per device, no manual configuration needed.
# Set EUICCBRIDGE_DEVICES (space-separated labels from `device list`) to
# override -- e.g. to run only a subset. sms_notify.py auto-discovers the
# same way, so the generated notify.config.json needs no per-device entries
# either.
#
# One-off commands (device status, esim list, sms send, ...) don't go
# through this script -- run them with:
#   docker compose exec euiccbridge python3 -m euiccbridge --config "$EUICCBRIDGE_CONFIG" --device <label> <args>
#
# Web API: started only if EUICCBRIDGE_API_KEY is set in .env (the API
# itself also refuses to start without a key -- this gate just avoids a
# pointless restart-loop when it's intentionally left unconfigured).
set -eu

python3 /app/scripts/generate-config.py

CONFIG="${EUICCBRIDGE_CONFIG:-/opt/euiccbridge/config.json}"
SYNC_INTERVAL="${EUICCBRIDGE_SYNC_INTERVAL:-30}"
NOTIFY_INTERVAL="${EUICCBRIDGE_NOTIFY_INTERVAL:-30}"
DEVICES="${EUICCBRIDGE_DEVICES:-}"
NOTIFY_CONFIGS="${EUICCBRIDGE_NOTIFY_CONFIG:-}"
if [ -z "$NOTIFY_CONFIGS" ] && [ -f /opt/euiccbridge/notify.config.json ]; then
    NOTIFY_CONFIGS="/opt/euiccbridge/notify.config.json"
fi

echo "[entrypoint] pre-flight doctor check (informational, not fatal):"
python3 -m euiccbridge --config "$CONFIG" doctor --json || true

if [ -z "$DEVICES" ]; then
    DEVICES=$(python3 -m euiccbridge --config "$CONFIG" device list --json 2>/dev/null | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
    print(" ".join(d["label"] for d in data.get("devices", [])))
except Exception:
    pass
' || true)
    if [ -n "$DEVICES" ]; then
        echo "[entrypoint] auto-discovered device(s): $DEVICES"
    fi
fi

sync_loop() {
    device_args=""
    if [ -n "$1" ]; then
        device_args="--device $1"
    fi
    while true; do
        # `|| true` is load-bearing under `set -e`: a fallible command
        # directly in a `while` loop body kills the whole loop (and this
        # background subshell) on its first non-zero exit, not just that
        # one iteration -- confirmed on real hardware, where one transient
        # failure on device A silently ended device A's sync loop forever
        # while device B's kept running untouched. Log and retry next
        # cycle instead.
        # Background polling must never compete with an interactive eSIM
        # transaction. The core lock remains authoritative; this flag makes
        # a busy device a successful, retryable skip for the next cycle.
        python3 -m euiccbridge --config "$CONFIG" $device_args sms sync --skip-if-busy --json || true
        sleep "$SYNC_INTERVAL"
    done
}

notify_loop() {
    while true; do
        python3 /app/scripts/sms_notify.py "$1" || true
        sleep "$NOTIFY_INTERVAL"
    done
}

web_loop() {
    while true; do
        # `|| true` here too: a uvicorn crash must restart, not silently
        # leave the API dead while `wait` blocks on the other loops' pids.
        python3 -m euiccbridge.web_api || true
        sleep 5
    done
}

pids=""

if [ -n "$DEVICES" ]; then
    for device in $DEVICES; do
        sync_loop "$device" &
        pids="$pids $!"
    done
else
    sync_loop "" &
    pids="$pids $!"
fi

for notify_config in $NOTIFY_CONFIGS; do
    notify_loop "$notify_config" &
    pids="$pids $!"
done

if [ -n "${EUICCBRIDGE_API_KEY:-}" ]; then
    web_loop &
    pids="$pids $!"
else
    echo "[entrypoint] EUICCBRIDGE_API_KEY not set -- web API disabled"
fi

trap 'kill $pids 2>/dev/null' TERM INT
wait $pids
