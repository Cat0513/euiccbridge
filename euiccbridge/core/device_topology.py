from __future__ import annotations

import os
import re
from typing import Dict, List, Optional

from .device_paths import discover_at_ports, discover_cellular_interfaces, discover_qmi_devices

_USB_DEVICE_DIR_RE = re.compile(r"^\d+-[\d.]+$")


def _resolve_device_symlink(class_dir: str, name: str) -> Optional[str]:
    try:
        return os.path.realpath(f"/sys/class/{class_dir}/{name}/device")
    except OSError:
        return None


def _usb_device_root(sysfs_path: Optional[str]) -> Optional[str]:
    """Walk up from a tty/usbmisc/net sysfs `device` symlink target to the
    USB *device* directory (e.g. "5-3"), not one of its interfaces (e.g.
    "5-3:1.2") -- interface dirs have a colon, device dirs don't."""
    d = sysfs_path
    while d and d != "/":
        if _USB_DEVICE_DIR_RE.fullmatch(os.path.basename(d)):
            return d
        d = os.path.dirname(d)
    return None


def _usb_identity(usb_root: str) -> Dict[str, Optional[str]]:
    def _read(name: str) -> Optional[str]:
        try:
            with open(os.path.join(usb_root, name), "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return None

    return {"usb_path": os.path.basename(usb_root), "serial": _read("serial")}


def discover_devices() -> List[dict]:
    """Group discovered AT ports, QMI devices, and cellular interfaces by the
    physical USB device they belong to, using sysfs USB topology -- rather
    than treating them as independent flat lists. Independent discovery is
    what let `device status`/SMS silently mix fields from two different
    physical modems together when more than one was attached (each layer
    picked "whichever candidate responds first" with no guarantee they
    picked the same physical device; see docs/TROUBLESHOOTING.md).

    Correlation key is the USB serial number when the hardware reports one,
    falling back to the USB bus-port path (stable across reboots, but not
    across being physically replugged into a different port) -- some
    rebranded/OEM modules (including the ones this was validated against)
    don't report a serial at all.
    """
    groups: Dict[str, Dict[str, List[str]]] = {}

    def _add(kind: str, name: str, class_dir: str, dev_prefix: str = "") -> None:
        target = _resolve_device_symlink(class_dir, name)
        root = _usb_device_root(target) if target else None
        if not root:
            return
        group = groups.setdefault(root, {"at_ports": [], "qmi_devices": [], "interfaces": []})
        group[kind].append(f"{dev_prefix}{name}" if dev_prefix else name)

    for port in discover_at_ports():
        _add("at_ports", os.path.basename(port), "tty", dev_prefix="/dev/")
    for dev in discover_qmi_devices():
        _add("qmi_devices", os.path.basename(dev), "usbmisc", dev_prefix="/dev/")
    for iface in discover_cellular_interfaces():
        _add("interfaces", iface, "net")

    devices = []
    for root, parts in groups.items():
        identity = _usb_identity(root)
        label = identity["serial"] or identity["usb_path"]
        devices.append(
            {
                "label": label,
                "serial": identity["serial"],
                "usb_path": identity["usb_path"],
                "at_ports": sorted(parts["at_ports"]),
                "qmi_devices": sorted(parts["qmi_devices"]),
                "interfaces": sorted(parts["interfaces"]),
            }
        )
    return sorted(devices, key=lambda d: d["usb_path"])
