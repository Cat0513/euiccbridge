# OpenWrt Reinstall And Recovery Runbook

This runbook restores the x86_64 OpenWrt host used by euiccbridge after a
reflash or failed package installation. Follow it in order. Do not restore
OpenClash until the base host is stable.

## What a reflash does and does not erase

Reflashing replaces the OpenWrt disk image and therefore removes the writable
overlay: installed APK packages, LuCI/UCI configuration, Docker images and
containers, `/opt/euiccbridge-src3`, Compose state, firewall rules, and
euiccbridge's local SMS/audit data.

It does **not** erase either physical eUICC. Downloaded eSIM profiles and the
active profile live on the eUICC chip, not in OpenWrt or Docker.

Before flashing, save these if the old system is reachable:

```sh
sysupgrade -b /tmp/openwrt-backup.tar.gz
tar czf /tmp/euiccbridge-data.tar.gz /opt/euiccbridge-src3/.env /opt/euiccbridge-src3/deploy/data
uci export network > /tmp/network.uci
uci export firewall > /tmp/firewall.uci
```

Copy the archives off the router. Do not publish `.env`: it contains API and
SMTP credentials.

## Firmware to flash

Use the UEFI squashfs image documented in [openwrt/README.md](../openwrt/README.md).
Verify its SHA-256 before writing it to the system disk. Use the ext4 image
only if you deliberately require an ext4 rootfs workflow.

On the Mac, verify the intended compressed UEFI image with:

```sh
./scripts/verify-openwrt-image.sh \
  /private/tmp/immortalwrt-rootfix-final/immortalwrt-x86-64-generic-squashfs-combined-efi.img.gz
```

After the first boot, set a root password, establish LAN access, and confirm
that the machine stays up for at least ten minutes before installing any
additional package.

## Base-host acceptance checks

Run on OpenWrt:

```sh
uname -r
apk update
apk add docker dockerd docker-compose ca-bundle kmod-usb-net-qmi-wwan libqmi qmi-utils uqmi
/etc/init.d/dockerd enable
/etc/init.d/dockerd start
docker-compose version
```

The expected kernel family is `6.18.38`, and the host must bind both modems to
the generic `qmi_wwan` driver, not `qmi_wwan_q`:

```sh
readlink /sys/class/net/wwan0/device/driver
readlink /sys/class/net/wwan1/device/driver
qmicli -d /dev/cdc-wdm0 --device-open-qmi --dms-get-ids
qmicli -d /dev/cdc-wdm1 --device-open-qmi --dms-get-ids
```

Do not continue with euiccbridge until both QMI commands return the distinct
device IDs and the router is stable.

## Restore euiccbridge

On the Mac, build the deploy archive from this repository:

```sh
./scripts/package-deploy.sh /private/tmp/euiccbridge-deploy.tar.gz
```

Copy it to the router, then extract it to `/opt/euiccbridge-src3`. Create
`/opt/euiccbridge-src3/.env` from `.env.example`; restore private values only
from your local backup. If an earlier `deploy/data` archive exists, restore it
after extracting the project, not before.

```sh
cd /opt/euiccbridge-src3
./scripts/detect-devices.sh
docker-compose build
docker-compose up -d
docker-compose ps
```

Verify the host-to-container contract before any eSIM write operation:

```sh
docker-compose exec euiccbridge python3 -m euiccbridge --config /opt/euiccbridge/config.json device list --json
docker-compose exec euiccbridge python3 -m euiccbridge --config /opt/euiccbridge/config.json doctor --json
```

The WebUI should be available at `http://<router-lan-ip>:8080/`; the API is at
port `8000`. `docker-compose` is required here because it keeps webui and the
API in one named Docker network. Do not recreate the API container manually
with bare `docker run`.

## eSIM and modem guardrails

- A physical USB replug is required if the QMI CID pool is exhausted.
- Background SMS work must use `--skip-if-busy`; notification reads use
  `--no-sync` and must not probe hardware.
- eSIM switching is serialized per physical device and verifies the resulting
  profile list. The current LPAC/eUICC combination still rejects all tested
  ES10c enable encodings for one profile; this is an eUICC/LPAC limitation,
  not a reason to bypass device locking.
- The AT backend is unavailable on this modem because it lacks `AT+CCHO`.

## OpenClash quarantine

Do not install OpenClash from an arbitrary APK after a snapshot reflash. The
previous installation attempted to use a package requiring `kmod-tun`, which
was unavailable for the running snapshot kernel, and enabled its init script.
The result was a boot loop.

Only install an OpenClash build explicitly matching the exact OpenWrt release
and kernel ABI. Before enabling it, run it manually and leave automatic start
disabled:

```sh
/etc/init.d/openclash stop
/etc/init.d/openclash disable
```

Keep a local console attached during the first test. If it causes a reboot,
enter failsafe and remove only its startup link:

```sh
mount_root
/etc/init.d/openclash disable
rm -f /etc/rc.d/S99openclash
reboot -f
```

## Publication boundary

This repository can remain the `euiccbridge` application repository. Create a
related `vohive-openwrt` repository for the OpenWrt build configuration,
firmware release checksums, release assets, the recovery runbook, and CI
builds. Keep the following private: `.env`, router backups, eSIM activation
codes, API keys, SMS database, audit logs, and any image containing them.
