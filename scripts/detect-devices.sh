#!/bin/sh
# Regenerates the auto-managed device-passthrough block in compose.yaml
# from whatever AT/QMI character devices are currently attached to this
# host -- replaces hand-counting `/dev/ttyUSB*`/`/dev/cdc-wdm*` nodes and
# hand-editing the `devices:` list every time a physical modem is plugged
# in or removed.
#
# Usage: ./scripts/detect-devices.sh [path/to/compose.yaml]
#
# Run this on the HOST (not inside the container -- a container can only
# see devices already passed through to it, which is exactly the chicken-
# and-egg problem this script solves). After it runs, apply with:
#   docker compose up -d --force-recreate
# (a plain `docker compose up -d` without --force-recreate will not pick up
# a changed `devices:` list on an already-running container).
set -eu

COMPOSE_FILE="${1:-compose.yaml}"
BEGIN_MARK="# BEGIN device-passthrough (managed by scripts/detect-devices.sh -- do not hand-edit, regenerate instead)"
END_MARK="# END device-passthrough"

if [ ! -f "$COMPOSE_FILE" ]; then
    echo "compose file not found: $COMPOSE_FILE" >&2
    exit 1
fi

if ! grep -qF "$BEGIN_MARK" "$COMPOSE_FILE" || ! grep -qF "$END_MARK" "$COMPOSE_FILE"; then
    echo "compose file is missing the device-passthrough markers -- see compose.yaml's devices: block" >&2
    exit 1
fi

devices=$(ls /dev/ttyUSB* /dev/cdc-wdm* 2>/dev/null || true)
if [ -z "$devices" ]; then
    echo "no /dev/ttyUSB*/cdc-wdm* character devices found -- is a modem attached?" >&2
    exit 1
fi

tmp=$(mktemp)
in_block=0
while IFS= read -r line; do
    case "$line" in
        *"$BEGIN_MARK"*)
            echo "$line" >> "$tmp"
            for dev in $devices; do
                echo "      - $dev:$dev" >> "$tmp"
            done
            in_block=1
            continue
            ;;
        *"$END_MARK"*)
            in_block=0
            ;;
    esac
    if [ "$in_block" -eq 0 ]; then
        echo "$line" >> "$tmp"
    fi
done < "$COMPOSE_FILE"

mv "$tmp" "$COMPOSE_FILE"

echo "updated $COMPOSE_FILE with:"
for dev in $devices; do
    echo "  $dev"
done
echo "apply with: docker compose up -d --force-recreate"
