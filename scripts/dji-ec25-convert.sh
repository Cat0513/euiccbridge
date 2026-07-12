#!/usr/bin/env bash
set -euo pipefail

# Rewrites a DJI 4G module's USB VID:PID identity to Quectel EC25 (or any
# other target) by sending AT+QCFG="usbcfg" over the AT port exposed once
# the kernel's generic `option` serial driver is force-bound to the
# module's raw (unconverted) USB ID. Same technique documented at
# https://github.com/wlzh/dji-4g-vohive-mac.
#
# The write is a permanent NVM change on the module -- not undone by
# unplugging or rebooting. It IS reversible (send the same command again
# with the VID:PID swapped back), which is why this script always reads
# and backs up the module's current usbcfg before writing anything: that
# backup is what you'd need to convert it back later.
#
# Must run as root, on Linux, with the module's raw-mode USB ID currently
# enumerated (passed through, if this is a VM) and not yet claimed by any
# other driver.

SRC_VID="${SRC_VID:-2ca3}"
SRC_PID="${SRC_PID:-4006}"
DST_VID="${DST_VID:-0x2C7C}"
DST_PID="${DST_PID:-0x0125}"
BACKUP_DIR="${BACKUP_DIR:-/var/tmp}"
ASSUME_YES=0

usage() {
  cat <<EOF
Usage: $0 [--yes] [--src-vid VID] [--src-pid PID] [--dst-vid VID] [--dst-pid PID] [--backup-dir DIR]

Rewrites a DJI 4G module's USB identity to Quectel EC25 (or another target
VID:PID) via AT+QCFG="usbcfg". Always backs up the module's current usbcfg
before writing anything. Requires root.

  --yes             skip the interactive confirmation before writing
  --src-vid/pid     raw (unconverted) USB ID to look for, no "0x" prefix
                     (default 2ca3 4006 -- DJI's private ID)
  --dst-vid/pid     target USB ID to write, with "0x" prefix
                     (default 0x2C7C 0x0125 -- Quectel EC25)
  --backup-dir DIR  where to save the pre-conversion usbcfg backup
                     (default /var/tmp)
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --yes) ASSUME_YES=1; shift ;;
    --src-vid) SRC_VID="$2"; shift 2 ;;
    --src-pid) SRC_PID="$2"; shift 2 ;;
    --dst-vid) DST_VID="$2"; shift 2 ;;
    --dst-pid) DST_PID="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "must run as root" >&2
  exit 1
fi

if ! command -v socat >/dev/null 2>&1; then
  echo "socat is required (apt install socat)" >&2
  exit 1
fi

echo "==> checking for raw device ${SRC_VID}:${SRC_PID} on the USB bus"
if ! lsusb -d "${SRC_VID}:${SRC_PID}" >/dev/null 2>&1; then
  echo "no device matching ${SRC_VID}:${SRC_PID} found -- is it plugged in and passed through?" >&2
  exit 1
fi
lsusb -d "${SRC_VID}:${SRC_PID}"

echo "==> loading the generic 'option' serial driver"
modprobe option

NEW_ID_PATH=""
for candidate in /sys/bus/usb-serial/drivers/option1/new_id /sys/bus/usb-serial/drivers/option/new_id; do
  if [ -e "$candidate" ]; then
    NEW_ID_PATH="$candidate"
    break
  fi
done
if [ -z "$NEW_ID_PATH" ]; then
  echo "could not find option driver's new_id sysfs path" >&2
  exit 1
fi

echo "==> snapshotting /dev/ttyUSB* before registering the raw ID"
before=$(ls /dev/ttyUSB* 2>/dev/null | sort -u || true)

echo "==> registering ${SRC_VID} ${SRC_PID} with $NEW_ID_PATH"
echo "${SRC_VID} ${SRC_PID}" > "$NEW_ID_PATH" || true
sleep 2

after=$(ls /dev/ttyUSB* 2>/dev/null | sort -u || true)
new_ports=$(comm -13 <(echo "$before") <(echo "$after"))

if [ -z "$new_ports" ]; then
  echo "no new /dev/ttyUSB* nodes appeared -- registration may have failed," >&2
  echo "or this device was already registered by an earlier run" >&2
  exit 1
fi

echo "==> new candidate ports:"
echo "$new_ports"

at_port=""
for port in $new_ports; do
  [ -c "$port" ] || { echo "==> skipping $port (not a character device -- corrupted node)"; continue; }
  echo "==> probing $port"
  response=$(printf 'AT\r\n' | timeout 3 socat - "${port},crnl" 2>/dev/null || true)
  if echo "$response" | grep -q "OK"; then
    at_port="$port"
    echo "==> $port responds to AT, using it"
    break
  fi
done

if [ -z "$at_port" ]; then
  echo "none of the new ports responded to AT -- try again or pick a port manually" >&2
  exit 1
fi

echo "==> reading current usbcfg (this is your backup -- read before write, always)"
mkdir -p "$BACKUP_DIR"
backup_file="${BACKUP_DIR}/usbcfg-backup-$(date +%Y%m%d-%H%M%S).txt"
query_raw=$( { printf 'AT+QCFG="usbcfg"\r\n'; sleep 3; } | timeout 6 socat - "${at_port},crnl" 2>/dev/null || true)
echo "$query_raw" | tee "$backup_file"

current_line=$(echo "$query_raw" | grep '+QCFG: "usbcfg"' || true)
if [ -z "$current_line" ]; then
  echo "could not read current usbcfg -- aborting without writing anything" >&2
  exit 1
fi
echo "==> backed up to $backup_file"

# Expected line shape: +QCFG: "usbcfg",0x2CA3,0x4006,1,1,1,1,1,0,0
flags=$(echo "$current_line" | sed -E 's/.*"usbcfg",0x[0-9A-Fa-f]+,0x[0-9A-Fa-f]+,(.*)/\1/' | tr -d '\r')
if [ -z "$flags" ]; then
  echo "could not parse mode flags out of usbcfg response -- aborting" >&2
  exit 1
fi

src_vid_upper=$(echo "$SRC_VID" | tr '[:lower:]' '[:upper:]')
src_pid_upper=$(echo "$SRC_PID" | tr '[:lower:]' '[:upper:]')

echo "==> current config: $current_line"
echo "==> will write:     +QCFG: \"usbcfg\",${DST_VID},${DST_PID},${flags}"
echo "==> to revert later: AT+QCFG=\"usbcfg\",0x${src_vid_upper},0x${src_pid_upper},${flags}"
echo "    (send it over the AT port this device exposes AFTER conversion, then AT+CFUN=1,1)"

if [ "$ASSUME_YES" -ne 1 ]; then
  read -r -p "This permanently rewrites the module's USB identity (NVM write). Continue? [y/N] " confirm
  case "$confirm" in
    y|Y) ;;
    *) echo "aborted, nothing written"; exit 0 ;;
  esac
fi

echo "==> writing new usbcfg"
write_response=$( { printf 'AT+QCFG="usbcfg",%s,%s,%s\r\n' "$DST_VID" "$DST_PID" "$flags"; sleep 3; } | timeout 6 socat - "${at_port},crnl" 2>/dev/null || true)
echo "$write_response"
if ! echo "$write_response" | grep -q "OK"; then
  echo "write did not return OK -- check the module manually before rebooting it" >&2
  exit 1
fi

echo "==> rebooting the module to apply (AT+CFUN=1,1)"
reboot_response=$( { printf 'AT+CFUN=1,1\r\n'; sleep 2; } | timeout 5 socat - "${at_port},crnl" 2>/dev/null || true)
echo "$reboot_response"

echo "==> done. The module will re-enumerate as ${DST_VID}:${DST_PID}."
echo "==> if this is a VM with USB passthrough, you likely need to re-attach"
echo "    the device in your hypervisor's USB panel after it re-enumerates."
echo "==> backup of the pre-conversion config is saved at: $backup_file"
