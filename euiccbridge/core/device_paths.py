from __future__ import annotations

from glob import glob
from typing import List


def discover_at_ports() -> List[str]:
    candidates = (
        glob("/dev/ttyUSB*")
        + glob("/dev/ttyACM*")
        + glob("/dev/cu.usbmodem*")
        + glob("/dev/tty.usbmodem*")
        + glob("/dev/cu.usbserial*")
        + glob("/dev/tty.usbserial*")
    )
    return sorted([p for p in candidates if "Bluetooth" not in p])


def discover_qmi_devices() -> List[str]:
    return sorted(glob("/dev/cdc-wdm*"))


def discover_cellular_interfaces() -> List[str]:
    return sorted([p.rsplit("/", 1)[-1] for p in glob("/sys/class/net/ww*")])
