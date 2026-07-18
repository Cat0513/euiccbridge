#!/bin/sh
# Container entrypoint: euiccbridge itself is a CLI, not a daemon, so this
# just loops `sms sync` (and optionally sms_notify.py) on an interval --
# the in-container equivalent of the host systemd timers in
# scripts/euiccbridge-sms-sync[@.]timer, for setups where running systemd
# units on the host isn't wanted (e.g. OpenWrt has no systemd).
#
# Multi-device: EUICCBRIDGE_DEVICES is a space-separated list of device
# labels (see `device list`), one `sms sync` loop per label -- the
# in-container equivalent of running euiccbridge-sms-sync@<label>.timer once
# per device. Leave it unset for the single-device case (auto-resolves,
# same as before). EUICCBRIDGE_NOTIFY_CONFIG is likewise a space-separated
# list of notify-config paths -- one per device, each with its own
# cursor_path/device set inside that json (same "one instance per device"
# rule documented in TROUBLESHOOTING.md for sms_notify.py).
#
# One-off commands (device status, esim list, sms send, ...) don't go
# through this script -- run them with:
#   docker compose exec euiccbridge python3 -m euiccbridge --config "$EUICCBRIDGE_CONFIG" --device <label> <args>
set -eu

CONFIG="${EUICCBRIDGE_CONFIG:-/opt/euiccbridge/config.json}"
SYNC_INTERVAL="${EUICCBRIDGE_SYNC_INTERVAL:-30}"
NOTIFY_INTERVAL="${EUICCBRIDGE_NOTIFY_INTERVAL:-30}"
DEVICES="${EUICCBRIDGE_DEVICES:-}"
NOTIFY_CONFIGS="${EUICCBRIDGE_NOTIFY_CONFIG:-}"

echo "[entrypoint] pre-flight doctor check (informational, not fatal):"
python3 -m euiccbridge --config "$CONFIG" doctor --json || true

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
        python3 -m euiccbridge --config "$CONFIG" $device_args sms sync --json || true
        sleep "$SYNC_INTERVAL"
    done
}

notify_loop() {
    while true; do
        python3 /app/scripts/sms_notify.py "$1" || true
        sleep "$NOTIFY_INTERVAL"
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

trap 'kill $pids 2>/dev/null' TERM INT
wait $pids
