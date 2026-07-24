# Troubleshooting

Hardware-level failure modes found and fixed during real-hardware validation
of this project, generalized for anyone hitting the same class of issue on
similar USB cellular modems (Quectel EC25/EG25-class and comparable QMI
devices).

## `device status`/`data diagnose` fails with "AT port opened but no AT responses were received"

**Symptom:** everything was working, then after a VM restart, host sleep/wake,
or any event that causes the USB modem to disconnect and reconnect, AT
commands stop getting any response at all -- not a permission error, not a
timeout with partial output, just nothing.

**Check this first:**

```bash
ls -l /dev/ttyUSB*
```

A healthy AT port looks like:

```
crw-rw---- 1 root dialout 188, 2 ... /dev/ttyUSB2
```

If instead you see a **regular file** (`-rw-r--r--` or similar, note the
leading `-` instead of `c`), the device node is corrupted -- something has
been writing to that path as if it were a plain file instead of talking to a
character device.

**Why this happens:** if a process keeps trying to open an AT port on a
fixed interval (a polling loop, a systemd timer, etc.) and the USB device
disconnects, some environments will let a write to the now-missing path
create a plain file instead of failing outright. When the device reconnects
and the kernel recreates the real character device, whatever kept polling
during the gap may have already left a regular file sitting at that path,
which can then shadow or get confused with the real device node depending on
exactly how/when it happened. The kernel itself usually recreates the device
correctly on reconnect (verify with `dmesg | tail -40` -- look for `GSM modem
... converter now attached to ttyUSBn` lines); the corruption is downstream
of that.

**Fix:**

```bash
# stop anything that polls the AT port on an interval first
rm -f /dev/ttyUSB2   # the corrupted path
cat /sys/class/tty/ttyUSB2/dev   # e.g. "188:2" -- major:minor
mknod /dev/ttyUSB2 c 188 2
chown root:dialout /dev/ttyUSB2
chmod 660 /dev/ttyUSB2
```

Plain `udevadm trigger` alone did **not** recreate the node in testing; you
may need `udevadm trigger --action=add /sys/class/tty/ttyUSB2` first, and if
that still doesn't work, `mknod` from the sysfs-reported major:minor is a
reliable fallback that doesn't depend on udev re-processing the device.

`euiccbridge doctor` checks for this directly (`device_node_types`) so you
don't have to notice the symptom and work backwards to this cause by hand.

## Data connection reports "healthy" but nothing actually routes

**Symptom:** `AT+CGACT`/`AT+CGPADDR` (or `device status`'s `data` section)
show a PDP session as active with an assigned IP, but pinging even the
assigned gateway fails with `Destination Host Unreachable`, and no real
traffic gets through.

**Check this:**

```bash
cat /sys/class/net/<your-wwan-iface>/qmi/raw_ip
```

`N` means the interface is in **Ethernet/802.3 mode**: the `qmi_wwan`
kernel driver is faking a MAC address and ARP responses for what is
actually a point-to-point IP link over the air. That faking doesn't work
reliably on all hardware/firmware combinations -- when it fails, the
symptom is exactly "gateway unreachable," an L2 failure, not an APN or
routing problem.

**Fix:**

```bash
ip link set <iface> down
echo Y > /sys/class/net/<iface>/qmi/raw_ip
ip link set <iface> up
ip addr add <assigned-ip>/32 dev <iface>
ip route add default dev <iface> metric <something-lower-priority-than-your-primary-route>
```

Raw-ip mode is point-to-point, so unlike Ethernet mode you don't add a
gateway IP to the route -- just `dev <iface>`.

**This setting does not persist.** `raw_ip` is a runtime-only sysfs
attribute; it resets to the driver default on every USB re-enumeration
(unplug/replug, VM restart, a host sleep/wake that drops the passthrough).
To make it stick, add a udev rule scoped to your modem's exact USB
VID:PID (so a different modem you plug in later isn't affected):

```
SUBSYSTEM=="net", ACTION=="add", ENV{ID_NET_DRIVER}=="qmi_wwan", ENV{ID_VENDOR_ID}=="<vid>", ENV{ID_MODEL_ID}=="<pid>", ATTR{qmi/raw_ip}="Y"
```

A working example, scoped to a Quectel EC25/EG25-class modem
(`2c7c:0125`), ships at `scripts/80-euiccbridge-qmi-rawip.rules`.

Note on matching: an earlier attempt at this rule used
`DRIVERS=="qmi_wwan"` + `ATTRS{idVendor}`/`ATTRS{idProduct}` and **did not
match**. `DRIVERS==` walks parent devices looking for a sysfs `driver`
symlink, which isn't reliable for `net`-subsystem devices. Use
`ENV{ID_NET_DRIVER}`/`ENV{ID_VENDOR_ID}`/`ENV{ID_MODEL_ID}` instead -- these
are the properties udev actually populates for network devices (inspect
them yourself with `udevadm test /sys/class/net/<iface>`).

**Also worth knowing:** point-to-point raw-ip interfaces frequently never
drive `/sys/class/net/<iface>/operstate` to `"up"` even when fully
connected -- they leave it at the default `"unknown"` because the driver
doesn't implement `netif_carrier` tracking the way Ethernet drivers do. If
you're writing your own health check against `operstate`, also check
`/sys/class/net/<iface>/carrier` (`1` = actually up) rather than requiring
a literal `"up"` string -- `euiccbridge`'s own `data diagnose` had exactly
this bug (see `core/data.py`'s `_interface_is_up`).

`euiccbridge doctor` checks raw-ip mode directly (`qmi_raw_ip`, a `warn`
since some hardware may genuinely be fine in Ethernet mode -- this is a
heuristic based on what broke on the hardware this project was validated
against, not a universal rule).

## DNS resolution returns a bogus IP for a specific domain, everything else works

**Symptom:** `curl`/`getent hosts` for one specific domain returns an IP in
the `198.18.0.0/15` range (RFC 2544 -- reserved exclusively for network
benchmarking, never a real public service), and connecting to that IP times
out or gives a certificate mismatch. Other domains resolve and connect
fine.

**What this means:** this is DNS injection on the network path -- some
middlebox is answering DNS queries for that domain with a deliberately
non-routable address, regardless of which resolver you actually asked
(confirmed by querying a public resolver directly and still getting the
bogus answer). This is not a local misconfiguration and not fixable by
changing `/etc/resolv.conf`.

**Diagnose the real IP** via DNS-over-HTTPS, which uses a different
transport (port 443, not plain UDP/53) and is less commonly subject to the
same injection:

```bash
curl -s 'https://1.1.1.1/dns-query?name=<domain>&type=A' -H 'accept: application/dns-json'
curl -s 'https://8.8.8.8/resolve?name=<domain>&type=A'
```

If both agree on a real (non-`198.18.0.0/15`) IP, that's very likely the
genuine address. You can then verify it's not a MITM by checking the
certificate the server actually presents for that IP with the right SNI:

```bash
echo | openssl s_client -connect <real-ip>:443 -servername <domain> 2>/dev/null | openssl x509 -noout -subject -issuer
```

A subject/issuer that matches what you'd expect for that service (not some
unrelated or clearly-fake certificate) is good evidence the real IP is
genuine.

**Workaround for testing:** `curl --resolve <domain>:443:<real-ip>` bypasses
the poisoned DNS answer for a single request without touching system
config. For something that needs to work unattended (not just a one-off
manual test), an `/etc/hosts` entry or a properly-scoped local DNS override
is the equivalent persistent fix -- but note this only helps tools that do
their own DNS resolution through the normal system resolver path; a program
linked directly against a networking library (see below) may not even go
through that path the way you'd expect.

**Gotcha if the failing tool is `lpac` (or anything else statically/dynamically
linked against `libcurl`, not shelling out to the `curl` CLI binary):**
environment variables like `CURL_CA_BUNDLE` are read by the **`curl` CLI
tool's own argument-parsing code**, not by `libcurl` itself. A program that
links `libcurl.so` directly (check with `ldd <binary> | grep curl`) will
ignore `CURL_CA_BUNDLE` entirely. If you need to inject trust for such a
program, look at OpenSSL-layer environment variables instead (`SSL_CERT_FILE`,
`SSL_CERT_DIR`) which are read at the TLS-library level and are more likely
to apply regardless of whether the calling program is the `curl` CLI tool or
a different program linked against the same TLS stack -- though this isn't
guaranteed either; the reliable fix is still resolving the DNS-injection
problem upstream (different network path) rather than working around it
downstream.

## A USB cellular module isn't recognized by any generic Linux driver

**Symptom:** `lsusb` shows the module under a vendor-specific USB ID instead
of its actual chipset's ID (for example, a DJI-branded 4G module built
around a Quectel EC25 shows up as `2ca3:4006`, DJI's own private ID,
instead of `2c7c:0125`). The kernel's generic `option`/`qmi_wwan` drivers
don't bind to it automatically, so no `/dev/ttyUSB*` or `/dev/cdc-wdm*`
nodes appear at all.

**Why:** some OEMs rebrand a standard modem chipset under their own USB
VID:PID so it only binds to their own (often closed-source) driver/app.
The underlying chipset is unchanged and still understands the same AT
command set as the genuine part.

**Fix:** force the kernel's `option` driver to bind to the vendor-specific
ID, then use a chipset-specific AT command to rewrite the module's own USB
identity in its persistent config -- after that it enumerates as the real
chipset on every future boot, no special driver binding needed again.

```bash
modprobe option
echo <raw-vid> <raw-pid> | tee /sys/bus/usb-serial/drivers/option1/new_id
# find the resulting /dev/ttyUSB<N> that answers plain "AT" with "OK",
# then on a Quectel-chipset module:
echo 'AT+QCFG="usbcfg",0x2C7C,0x0125,<flags>' | socat - /dev/ttyUSB<N>,crnl
echo 'AT+CFUN=1,1' | socat - /dev/ttyUSB<N>,crnl   # reboot the module to apply
```

**This is a permanent NVM write on the module**, not undone by unplugging
or a reboot -- but it's not one-way either: the same command run again
with the VID:PID swapped back reverts it, provided you know the module's
exact original `<flags>` value. Always read the current config with a
plain, argument-less query *before* writing anything new
(`AT+QCFG="usbcfg"`, no parameters) and save the output -- that's what you'd
replay to convert back later.

`scripts/dji-ec25-convert.sh` automates this end to end for the DJI/EC25
case: it discovers the raw device, finds the right AT port itself (no
hardcoded `ttyUSB<N>`), always backs up the current config to a file
before touching anything, shows exactly what it's about to write and
requires confirmation, then performs the write and reboot. Run it with
`--help` for the full flag list; it defaults to DJI's ID (`2ca3:4006`) as
the source and Quectel EC25 (`0x2C7C:0x0125`) as the target, but both are
overridable for other rebranded-chipset devices.

If this is a VM with USB passthrough, expect the passthrough to drop when
the module reboots and re-enumerates under its new identity -- you'll
likely need to re-attach it in your hypervisor's USB panel afterward.

## `device status` returns fields that don't match each other (mixed data from two modems)

**Symptom:** with more than one physical modem attached, `device status`
returns internally inconsistent output -- for example `sim.iccid` matching
one SIM while `qmi.home_network` matches a different SIM's carrier, or
`radio` registration info from a network neither SIM's home carrier is on.
Nothing errors; the response just doesn't hold together under
cross-referencing.

**Why:** AT port and QMI device were discovered and selected
*independently* -- each picked "whichever candidate responds first," with
no guarantee both picks were the same physical device. With two modems
attached, `/dev/ttyUSB*` numbering interleaves between them (not grouped
by device), so the two independent picks landing on different physical
units is a real, reproducible outcome, not an edge case.

**Fix:** `euiccbridge device list` groups discovered AT ports/QMI devices/
network interfaces by physical device, correlating them via Linux USB
topology (sysfs) rather than treating them as flat independent lists. Pass
`--device <label>` (or set `default_device` in config) to pin every
subcommand to one specific physical device; running any command with more
than one device attached and no selection now fails explicitly instead of
guessing.

**Correlation key note:** the ideal key is the device's USB serial number
(`/sys/bus/usb/devices/<bus-port>/serial`), which survives being replugged
into a different port. Several rebranded/OEM modules (including the
DJI-rebranded Quectel EC25 units this was validated against) report no
serial at all -- `euiccbridge` falls back to the USB bus-port path (e.g.
`5-3`) in that case, which is stable across reboots but **not** across
physically moving the device to a different USB port. If you rely on
`default_device` in config, check `device list` again after replugging
anything.

## `lpac`'s official release binary fails with "libpcsclite.so.1: cannot open shared object file"

**Symptom:** `lpac` (any subcommand, even `lpac version`) exits immediately
with this error on a minimal Debian base image (e.g. `python:3.11-slim`,
used by this project's `Dockerfile`) that has `libqmi-utils` installed but
nothing else. `ldd /path/to/lpac` shows every other shared library
resolving fine, with `libpcsclite.so.1 => not found` as the only failure --
easy to dismiss as an unrelated PC/SC-smartcard-reader dependency (this
project only uses lpac's QMI APDU backend, not a physical smartcard reader),
but it's a hard link-time dependency of the official release binary, not an
optional/dlopen'd one: the binary refuses to run at all until it's
satisfied, regardless of which APDU backend you actually use.

**Fix:** install `libpcsclite1` (Debian/Ubuntu package name) even though
nothing in this project talks to a smartcard reader. Confirmed by building
and running the container end-to-end: `ldd` alone is not a reliable
build-time gate here -- it can exit 0 (build "succeeds") on a binary with a
missing library, so a real invocation (e.g. `lpac version`) is the only way
to confirm a build is actually usable, which is why `Dockerfile` chains a
`grep -q "not found"` check onto the `ldd` output instead of trusting its
exit code alone.

## `qmicli` fails with "Cannot automatically select QMI/MBIM mode" on every device

**Symptom:** `qmicli -d /dev/cdc-wdmN --device-open-proxy --dms-get-ids`
fails with `error: couldn't open the QmiDevice: Cannot automatically select
QMI/MBIM mode` (preceded by a warning: `couldn't detect transport type of
port: unexpected usb driver detected: qmi_wwan_q`) -- **for every /dev/
cdc-wdm* device on the host**, not just one. Confirmed on real two-device
hardware, this silently broke QMI-device selection for *both* physical
modems identically: `device status`'s `qmi` section came back with every
field `null` and `device` always pinned to whichever `/dev/cdc-wdm*` node
happened to be first in system-enumeration order, regardless of which
`--device` was actually requested -- and `esim list`/`esim info` reported
"no eUICC" for a card that genuinely had one, because the eSIM check was
silently always querying the wrong physical device's QMI channel.

**Why:** these DJI-rebranded Quectel EC25 units report driver `qmi_wwan_q`
(a Quectel-specific driver variant) rather than the generic `qmi_wwan`
libqmi's automatic transport-type detection expects. `qmicli` refuses to
proceed at all without knowing the transport type, so *every* probe fails
identically -- `find_working_qmi_device_among()` (`core/qmi.py`) then
returns `None` for every device, and `resolve_device_config()` /
`get_qmi_status()` fall back to a naive "first device found system-wide"
default instead of the one actually selected, silently mixing up which
physical modem's QMI data gets reported (the same class of bug that
motivated `device_topology.py`'s AT-port device grouping in the first
place, except this specific QMI code path still had the gap).

**Fix (two parts):**

1. Pass `--device-open-qmi` to force QMI mode explicitly, skipping the
   failing auto-detection (`core/qmi.py`'s `_qmicli()`). Verified on real
   hardware: each device then reports its own distinct IMEI via `qmicli`.

2. `resolve_device_config()` no longer probes QMI at all for a device with
   a single `/dev/cdc-wdm*` node -- it pins that node directly. A physical
   device has exactly one QMI node, so the probe (which exists only to pick
   among *multiple* candidates) added no information but cost a `qmicli`
   QMI transaction on *every* call. That was actively harmful for two
   reasons found on real hardware:
   - **Continuous CID leak → the modem QMI wedges over time.** These
     `qmi_wwan_q` units have a firmware bug where `qmicli`'s *client
     release* hangs (`error: couldn't release client: ... Transaction
     timed out` / `endpoint hangup`), leaking one QMI CID per probe.
     `resolve_device_config()` runs at the *start of every operation* --
     including the background **sms-sync and sms-notify loops**, which are
     otherwise pure AT and need no QMI at all. A 30s loop probing QMI every
     cycle slowly exhausts the modem's small CID pool until *all* QMI on
     that device fails (`CID allocation failed`) and only a **USB
     power-cycle** recovers it. This presented as "eSIM/QMI works right
     after a reboot, then wedges again after a few minutes." Skipping the
     pointless probe removes the leak: the AT-only background loops no
     longer touch QMI.
   - **Cross-device fallback masking the failure.** Before, any probe
     failure left `qmi_device` unset, and `get_device_status`/
     `get_qmi_status` fell back to a *system-wide* QMI scan that could land
     on a different physical device's node -- silently reporting the wrong
     SIM's QMI data. Pinning the chosen device's own node (single
     candidate) or falling back to its own first node (multiple candidates)
     means a failure at worst reports *that* device's honest error, never
     another device's data.

   The AT side deliberately keeps its probe: a device exposes several
   `ttyUSB*` and only one answers AT, so there the probe is the only way to
   identify the right port -- and AT is stateless (no CID/client to leak).

**If eSIM fails with `open logical channel ... QMI protocol error (3)
Internal` or UIM `voltage-mismatch`:** the card slot is in a bad power/
protocol state. This is **not** fixed by only restarting the container.
Recovery is **manual** (never auto-run by euiccbridge):

```bash
# CLI (pick the device label from `device list`)
python3 -m euiccbridge --device 2-1.2.3 modem cfun-reset --confirm --json

# API
curl -X POST -H "Authorization: Bearer $EUICCBRIDGE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"confirm":true}' \
  "http://<host>:8000/api/modem/cfun-reset?device=2-1.2.3"
```

WebUI: Diagnostics → **CFUN radio reset**, or the recovery button shown on
eSIM errors that include a `recovery.suggested: cfun_reset` field. Soft
reset drops cellular briefly on that modem. If CFUN does not clear it,
physically unplug/replug USB.

**Hardware access is serialized per device (P3):** interactive eSIM and
background `sms sync --skip-if-busy` share a per-device job gate plus
cross-process flock, so SMS ticks skip while eSIM/CFUN holds the device
instead of racing AT/QMI.

**If a modem's QMI is already wedged** (CID pool exhausted from before this
fix, or from a crashed host `ModemManager` that grabbed the channel), no
software reset recovers it -- not a container restart, not `AT+CFUN=1,1`,
not a `sysfs` `authorized` toggle (none cut VBUS power). Physically
unplug/replug that modem's USB (full power cycle), then
`./scripts/detect-devices.sh` + `docker compose up -d --force-recreate`.
Also stop/disable any host-side modem manager (OpenWrt: `ModemManager`,
`luci-app-modem`, `luci-app-hypermodem`) -- they contend for the same QMI
control channel; euiccbridge is AT/QMI-direct and needs sole ownership.

**The definitive fix when `qmicli` client-release genuinely hangs on your
hardware (AT-only mode):** the mitigations above reduce QMI churn but the
`couldn't release client` leak is a firmware/driver defect -- *any* QMI use
still leaks, so the modem re-wedges eventually. If your modem's AT channel
is reliable (SMS/status/data work) but its QMI isn't, stop using QMI
entirely: set **`EUICCBRIDGE_QMI=off`** in `.env` (AT-only mode). This:
- routes eSIM APDUs over AT (`LPAC_APDU=at`, `AT+CSIM`/`AT+CCHO`/`AT+CGLA`)
  instead of QMI, and
- skips every supplementary QMI query (the `qmi` section of `device status`,
  doctor's QMI check) -- these are redundant with the AT-derived
  signal/registration/data fields, which is why `data diagnose` never read
  them.

With `EUICCBRIDGE_QMI=off`, no code path touches the QMI driver, so nothing
leaks and nothing wedges -- SMS, status, data, and the WebUI stay solid.
Whether *eSIM* also works then depends on your modem supporting the eUICC
APDU AT commands; verify once with:
`docker compose exec euiccbridge sh -c 'LPAC_APDU=at LPAC_APDU_AT_DEVICE=/dev/ttyUSBn lpac chip info'`
(use the device's responsive AT port). If that returns chip/EID info, eSIM
works over AT; if it errors, that modem simply can't do eSIM (use a
different eUICC reader for the card) -- but the rest of the system is still
stable, which QMI mode on this hardware never was.

**Important gotcha when testing the lpac AT backend:** run it in a
*contention-free* container, or the background sms-sync loops (which open
the same AT port every cycle) will interrupt lpac's eUICC session mid-init
and give a misleading `euicc_init` failure. Stop the main container first
and use a throwaway one:
`docker compose stop euiccbridge && docker compose run --rm --entrypoint sh euiccbridge -c 'LPAC_APDU=at LPAC_APDU_AT_DEVICE=/dev/ttyUSBn lpac chip info' && docker compose start euiccbridge`.

**On the DJI-rebranded EC25 units specifically, eSIM is not possible at
all** -- confirmed in a clean isolated test: `AT+CSIM=?` returns `OK` but
lpac reports **`Device missing AT+CCHO support`**, i.e. the firmware lacks
the logical-channel-open command needed to reach the eUICC's ISD-R applet.
Combined with the unusable `qmi_wwan_q` QMI path, *neither* backend can talk
to a eUICC on these units. That's a firmware limitation of the modem, not a
euiccbridge issue -- use a dedicated eUICC/smartcard reader (PC/SC, lpac's
`pcsc` backend) or a modem with working QMI or AT+CCHO for eSIM management.
AT-only mode is still the right setting for these units: it makes SMS,
status, data, and the WebUI permanently stable (no QMI wedging).
