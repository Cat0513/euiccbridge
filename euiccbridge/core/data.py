from __future__ import annotations

from typing import Optional

from .config import Config
from .device import get_device_status
from .runner import run_command


def _interface_operstate(interface: str) -> Optional[str]:
    """Read the OS-level link state for `interface`, or None if unreadable.

    This exists because the modem can report a PDP session as active with an
    IP (AT+CGACT/AT+CGPADDR) while the Linux network interface itself was
    never brought up -- the modem-side and OS-side states can disagree, and
    only checking the modem side gives a false "healthy" reading.
    """
    try:
        with open(f"/sys/class/net/{interface}/operstate", "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _interface_carrier(interface: str) -> Optional[str]:
    try:
        with open(f"/sys/class/net/{interface}/carrier", "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _interface_is_up(interface: str) -> bool:
    """True if the interface is actually usable.

    Many point-to-point WWAN drivers (raw-ip QMI interfaces in particular)
    never drive operstate to "up" even when fully connected -- they leave it
    at the RFC 2863 default of "unknown" because they don't implement
    netif_carrier tracking the way Ethernet drivers do. `carrier` is the
    lower-level signal that's actually reliable for this interface class, so
    treat "unknown" + carrier=1 as up too, not just a literal "up".
    """
    state = _interface_operstate(interface)
    if state == "up":
        return True
    if state == "unknown":
        return _interface_carrier(interface) == "1"
    return False


def diagnose_data_connection(config: Optional[Config] = None, apn: Optional[str] = None) -> dict:
    status = get_device_status(config)
    diagnosis = {
        "ok": False,
        "status": status,
        "findings": [],
        "recommended_next_step": None,
    }
    if not status.get("ok"):
        diagnosis["findings"].append("modem_not_available")
        diagnosis["recommended_next_step"] = "check USB passthrough and AT port"
        return diagnosis

    eps = status["radio"]["eps_registration"]["label"]
    current_apn = status["data"].get("apn")
    if eps not in ("registered_home", "registered_roaming"):
        diagnosis["findings"].append(f"not_registered:{eps}")
    if apn and current_apn != apn:
        diagnosis["findings"].append("apn_mismatch")
    if not current_apn:
        diagnosis["findings"].append("apn_empty")
    if not status["data"].get("pdp_active"):
        diagnosis["findings"].append("pdp_inactive")
    if not status["data"].get("pdp_address"):
        diagnosis["findings"].append("no_pdp_ip")

    interfaces = status.get("interfaces") or []
    if not interfaces:
        diagnosis["findings"].append("no_interface_found")
    elif not any(_interface_is_up(iface) for iface in interfaces):
        diagnosis["findings"].append("interface_down")

    diagnosis["ok"] = not diagnosis["findings"]
    if diagnosis["findings"]:
        diagnosis["recommended_next_step"] = "fix registration/APN/PDP before public IP test"
    return diagnosis


def test_interface_connectivity(interface: str, url: str = "https://ifconfig.me") -> dict:
    result = run_command(["curl", "--interface", interface, "--max-time", "15", "-sS", url], timeout=20)
    return {
        "ok": result.ok,
        "interface": interface,
        "url": url,
        "public_ip_or_body": result.stdout.strip() if result.ok else "",
        "error": result.stderr.strip() if not result.ok else "",
    }

