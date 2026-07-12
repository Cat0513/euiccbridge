from __future__ import annotations

import os
import stat
from typing import Optional

from .config import Config
from .device import find_responsive_at_port
from .device_paths import discover_at_ports, discover_cellular_interfaces, discover_qmi_devices
from .qmi import discover_working_qmi_device
from .runner import command_exists, run_command


def _check(name: str, status: str, detail: str, hint: Optional[str] = None) -> dict:
    return {"check": name, "status": status, "detail": detail, "hint": hint}


def _check_at_port(config: Config) -> dict:
    ports = discover_at_ports()
    if not ports:
        return _check("at_port", "fail", "no AT-capable serial ports found", "check USB passthrough / device connection")
    at_port = find_responsive_at_port(config)
    if not at_port:
        return _check(
            "at_port", "fail", f"found ports {ports} but none responded to AT", "check permissions, or pin at_port in config"
        )
    if not (os.access(at_port, os.R_OK) and os.access(at_port, os.W_OK)):
        return _check(
            "at_port", "warn", f"{at_port} responded but is not fully read/write accessible",
            "run as root or add the user to the dialout group",
        )
    return _check("at_port", "pass", f"{at_port} responded to AT")


def _check_qmi(config: Config) -> dict:
    devices = discover_qmi_devices()
    if not devices:
        return _check("qmi_device", "fail", "no /dev/cdc-wdm* devices found", "check USB passthrough / QMI kernel driver")
    working = config.qmi_device or discover_working_qmi_device(config)
    if not working:
        return _check(
            "qmi_device", "fail", f"found {devices} but none responded via qmicli",
            "check permissions, or pin qmi_device in config",
        )
    return _check("qmi_device", "pass", f"{working} responded via qmicli")


def _check_qmicli() -> dict:
    if not command_exists("qmicli"):
        return _check("qmicli", "fail", "qmicli not found on PATH", "install libqmi-utils (Debian) or the equivalent package")
    return _check("qmicli", "pass", "qmicli present")


def _check_lpac(config: Config) -> dict:
    if not command_exists(config.lpac_path):
        return _check(
            "lpac", "fail", f"lpac not found at '{config.lpac_path}'", "install lpac or set lpac_path in config"
        )
    return _check("lpac", "pass", f"lpac present at '{config.lpac_path}'")


def _check_lpac_backend(config: Config, lpac_present: bool) -> dict:
    if not lpac_present:
        return _check("lpac_backend", "warn", "skipped: lpac not found", "fix the lpac check above first")
    from .esim import _lpac_args, _run_lpac  # local import: avoid a hard dependency for callers that only want device/QMI checks

    result = _run_lpac(config, _lpac_args(config, "info"))
    if not result.ok:
        stderr = result.stderr.strip()
        if "SimFileNotFound" in stderr:
            return _check(
                "lpac_backend", "warn",
                "no eUICC detected (SIM has no ISD-R applet) -- this is a plain SIM, not an eSIM card",
                "eSIM commands are unavailable with this SIM; AT/QMI/data/SMS are unaffected and don't need an eUICC",
            )
        detail = f"lpac chip info failed: {stderr[:200] or result.stdout.strip()[:200]}"
        return _check("lpac_backend", "fail", detail, "check LPAC_APDU/QMI device config, or permissions")
    return _check("lpac_backend", "pass", "lpac chip info succeeded (read-only)")


def _check_permissions() -> dict:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return _check("permissions", "pass", "running as root")
    return _check(
        "permissions", "warn", "not running as root",
        "AT/QMI device access commonly requires root or dialout group membership",
    )


def _check_vohive() -> dict:
    result = run_command(["systemctl", "is-active", "vohive"], timeout=5)
    if result.stdout.strip() == "active":
        return _check("vohive", "warn", "vohive.service is active", "stop it before eSIM write operations (systemctl stop vohive)")
    return _check("vohive", "pass", "vohive.service is not active")


def _check_device_node_types() -> dict:
    """USB re-enumeration can, in rare cases, corrupt AT/QMI device paths
    into plain regular files instead of character devices -- every command
    against them then silently "succeeds" against a file instead of talking
    to hardware. This check would have caught that immediately instead of
    requiring a multi-step manual investigation."""
    candidates = discover_at_ports() + discover_qmi_devices()
    if not candidates:
        return _check("device_node_types", "warn", "no AT/QMI device paths found to check")
    bad = []
    for path in candidates:
        try:
            mode = os.stat(path).st_mode
        except OSError:
            continue
        if not stat.S_ISCHR(mode):
            bad.append(path)
    if bad:
        return _check(
            "device_node_types", "fail",
            f"not character devices (likely corrupted): {bad}",
            "recreate with mknod using the major:minor from /sys/class/tty/<name>/dev "
            "(e.g. `mknod /dev/ttyUSB2 c 188 2`), then fix ownership/permissions to match a working port",
        )
    return _check("device_node_types", "pass", f"checked {len(candidates)} device path(s), all are proper character devices")


def _read_raw_ip(interface: str) -> Optional[str]:
    try:
        with open(f"/sys/class/net/{interface}/qmi/raw_ip", "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _check_qmi_raw_ip() -> dict:
    """Ethernet-mode QMI WWAN interfaces rely on the driver faking ARP for
    what's actually a point-to-point link; that faking isn't reliable on all
    hardware and can silently break routing (gateway becomes unreachable)
    with no error at the AT/QMI control layer. raw-ip mode also doesn't
    persist across USB re-enumeration by itself."""
    interfaces = discover_cellular_interfaces()
    if not interfaces:
        return _check("qmi_raw_ip", "warn", "no cellular interfaces found to check")
    results = [(iface, _read_raw_ip(iface)) for iface in interfaces]
    results = [(iface, value) for iface, value in results if value is not None]
    if not results:
        return _check("qmi_raw_ip", "warn", "no QMI raw-ip-capable interfaces found")
    not_raw_ip = [iface for iface, value in results if value != "Y"]
    if not_raw_ip:
        return _check(
            "qmi_raw_ip", "warn", f"not in raw-ip mode: {not_raw_ip}",
            "switch with: ip link set <iface> down; echo Y > /sys/class/net/<iface>/qmi/raw_ip; "
            "ip link set <iface> up -- consider a udev rule (ENV{ID_NET_DRIVER}==\"qmi_wwan\", "
            "ATTR{qmi/raw_ip}=\"Y\") scoped to your modem's VID:PID so it survives reconnects",
        )
    return _check("qmi_raw_ip", "pass", f"raw-ip mode confirmed: {[i for i, _ in results]}")


def run_doctor(config: Optional[Config] = None) -> dict:
    config = config or Config()
    lpac_check = _check_lpac(config)
    checks = [
        _check_at_port(config),
        _check_qmi(config),
        _check_qmicli(),
        lpac_check,
        _check_lpac_backend(config, lpac_present=lpac_check["status"] == "pass"),
        _check_permissions(),
        _check_vohive(),
        _check_device_node_types(),
        _check_qmi_raw_ip(),
    ]
    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}
