from __future__ import annotations

import re
from typing import Optional

from .config import Config
from .device_paths import discover_qmi_devices
from .runner import command_exists, run_command
from .security import mask_identifier


def _qmicli(device: str, arg: str, timeout: int = 20) -> str:
    # --device-open-qmi: this hardware's /dev/cdc-wdm* nodes report driver
    # "qmi_wwan_q" (a Quectel-specific variant), which qmicli's automatic
    # transport-type detection doesn't recognize -- without this flag it
    # fails outright with "Cannot automatically select QMI/MBIM mode" for
    # every device, not just some, which meant callers upstream of here
    # (find_working_qmi_device_among, resolve_device_config) always failed
    # to resolve a device-specific QMI channel and silently fell back to
    # whichever device happened to be first in the system-wide list --
    # confirmed on real two-device hardware to report the wrong physical
    # SIM's data (or "no eSIM" for a card that actually has one) regardless
    # of which device was requested. Forcing QMI mode explicitly restores
    # correct per-device selection.
    result = run_command(["qmicli", "-d", device, "--device-open-proxy", "--device-open-qmi", arg], timeout=timeout)
    return result.stdout + result.stderr


def _match(pattern: str, text: str) -> Optional[str]:
    found = re.search(pattern, text, re.MULTILINE)
    return found.group(1).strip() if found else None


def parse_serving_system(text: str) -> dict:
    return {
        "registration_state": _match(r"Registration state:\s*'([^']+)'", text),
        "cs": _match(r"\bCS:\s*'([^']+)'", text),
        "ps": _match(r"\bPS:\s*'([^']+)'", text),
        "selected_network": _match(r"Selected network:\s*'([^']+)'", text),
        "radio_interface": _match(r"\[0\]:\s*'([^']+)'", text),
        "roaming_status": _match(r"Roaming status:\s*'([^']+)'", text),
        "current_mcc": _match(r"Current PLMN:\n\s*MCC:\s*'([^']+)'", text),
        "current_mnc": _match(r"Current PLMN:\n\s*MCC:\s*'[^']+'\n\s*MNC:\s*'([^']+)'", text),
        "current_operator": _match(r"Current PLMN:\n(?:.*\n){2}\s*Description:\s*'([^']+)'", text),
        "cell_id": _match(r"3GPP cell ID:\s*'([^']+)'", text),
        "tac": _match(r"LTE tracking area code:\s*'([^']+)'", text),
    }


def parse_signal_info(text: str) -> dict:
    values = {}
    for key, output_key in (("RSSI", "rssi_dbm"), ("RSRQ", "rsrq_db"), ("RSRP", "rsrp_dbm"), ("SNR", "snr_db")):
        value = _match(rf"{key}:\s*'([^']+)'", text)
        values[output_key] = value
    return values


def parse_home_network(text: str) -> dict:
    return {
        "home_mcc": _match(r"Home network:\n\s*MCC:\s*'([^']+)'", text),
        "home_mnc": _match(r"Home network:\n\s*MCC:\s*'[^']+'\n\s*MNC:\s*'([^']+)'", text),
        "home_operator": _match(r"Home network:\n(?:.*\n){2}\s*Description:\s*'([^']+)'", text),
    }


def find_working_qmi_device_among(candidates) -> Optional[str]:
    """Probe a specific list of QMI device candidates (e.g. one physical
    device's own /dev/cdc-wdm*, from `device_topology.discover_devices()`)
    rather than every QMI device on the system."""
    for device in [candidate for candidate in candidates if candidate]:
        output = _qmicli(device, "--dms-get-ids", timeout=8)
        if "IMEI:" in output:
            return device
    return None


def discover_working_qmi_device(config: Optional[Config] = None) -> Optional[str]:
    config = config or Config()
    candidates = [config.qmi_device] if config.qmi_device else discover_qmi_devices()
    return find_working_qmi_device_among(candidates) or (candidates[0] if candidates else None)


def get_qmi_status(config: Optional[Config] = None, *, redact: bool = True) -> dict:
    config = config or Config()
    device = discover_working_qmi_device(config) or "/dev/cdc-wdm0"
    status = {"ok": False, "device": device, "available": command_exists("qmicli")}
    if not status["available"]:
        status["error"] = "qmicli not found"
        return status

    ids = _qmicli(device, "--dms-get-ids")
    serving = _qmicli(device, "--nas-get-serving-system")
    signal = _qmicli(device, "--nas-get-signal-info")
    home = _qmicli(device, "--nas-get-home-network")
    packet = _qmicli(device, "--wds-get-packet-service-status")

    combined = "\n".join([ids, serving, signal, home, packet])
    if "CID allocation failed" in combined or "endpoint hangup" in combined or "Transaction timed out" in combined:
        status["error"] = "qmi query failed, likely because another manager owns the QMI control channel"
        status["raw_error"] = combined
        return status

    imei = _match(r"IMEI:\s*'([^']+)'", ids)
    status.update(
        {
            "ok": True,
            "ids": {"imei": mask_identifier(imei) if redact else imei},
            "serving_system": parse_serving_system(serving),
            "signal": parse_signal_info(signal),
            "home_network": parse_home_network(home),
            "packet_service": _match(r"Connection status:\s*'([^']+)'", packet),
        }
    )
    return status
