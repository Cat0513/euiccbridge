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
    elif not any(_interface_operstate(iface) == "up" for iface in interfaces):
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

