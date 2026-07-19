from __future__ import annotations

import dataclasses
import os
import re
import select
import termios
import time
from typing import Dict, List, Optional, Sequence

from .config import Config
from .device_lock import device_lock, lock_key_for_config
from .device_paths import discover_at_ports, discover_cellular_interfaces, discover_qmi_devices
from .device_topology import discover_devices
from .qmi import find_working_qmi_device_among, get_qmi_status
from .runner import command_exists, run_command
from .security import SafetyError, mask_identifier


REG_STATE = {
    "0": "not_registered",
    "1": "registered_home",
    "2": "searching",
    "3": "registration_denied",
    "4": "unknown",
    "5": "registered_roaming",
}


def choose_at_port(config: Config) -> Optional[str]:
    if config.at_port:
        return config.at_port
    ports = discover_at_ports()
    for prefix in ("/dev/cu.usbmodem", "/dev/cu.usbserial"):
        for port in ports:
            if port.startswith(prefix):
                return port
    return ports[2] if len(ports) >= 3 else (ports[0] if ports else None)


def open_at_serial(at_port: str) -> int:
    """Open and configure an AT serial port. Caller must os.close() the fd."""
    fd = os.open(at_port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = termios.IGNPAR
    attrs[1] = 0
    attrs[2] = termios.B115200 | termios.CS8 | termios.CLOCAL | termios.CREAD
    attrs[3] = 0
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def read_serial_until(fd: int, markers: Sequence[str], timeout: float) -> str:
    """Read from an open serial fd until one of `markers` appears or timeout."""
    deadline = time.time() + timeout
    chunks = []
    while time.time() < deadline:
        readable, _, _ = select.select([fd], [], [], 0.25)
        if not readable:
            continue
        try:
            data = os.read(fd, 4096)
        except BlockingIOError:
            continue
        if not data:
            continue
        chunks.append(data)
        text = b"".join(chunks).decode("utf-8", errors="replace")
        if any(marker in text for marker in markers):
            return text
    return b"".join(chunks).decode("utf-8", errors="replace")


def _native_serial_at(at_port: str, command: str, timeout: int = 8) -> str:
    fd = open_at_serial(at_port)
    try:
        os.write(fd, f"{command}\r".encode("ascii"))
        return read_serial_until(fd, ["\nOK", "\rOK", "ERROR"], timeout=timeout)
    finally:
        os.close(fd)


def run_at(at_port: str, command: str, timeout: int = 8) -> str:
    if command_exists("socat"):
        if command_exists("timeout"):
            result = run_command(
                ["timeout", f"{timeout}s", "socat", "-", f"{at_port},crnl"],
                input_text=f"{command}\r\n",
                timeout=timeout + 3,
            )
        else:
            result = run_command(["socat", "-", f"{at_port},crnl"], input_text=f"{command}\r\n", timeout=timeout)
        return result.stdout + result.stderr
    return _native_serial_at(at_port, command, timeout=timeout)


def find_responsive_port_among(candidates: Sequence[str]) -> Optional[str]:
    """Probe a specific list of AT-port candidates (e.g. one physical
    device's own ports, from `device_topology.discover_devices()`) rather
    than every port on the system -- used both by `find_responsive_at_port`
    (candidates = every port found) and by `resolve_device_config`
    (candidates = just the selected device's ports)."""
    for port in candidates:
        try:
            response = run_at(port, "AT", timeout=3)
        except OSError:
            continue
        if re.search(r"(^|\r|\n)OK(\r|\n|$)", response):
            return port
    return None


def find_responsive_at_port(config: Config) -> Optional[str]:
    if config.at_port:
        return config.at_port
    return find_responsive_port_among(discover_at_ports()) or choose_at_port(config)


def resolve_device_config(config: Config, device: Optional[str] = None) -> Config:
    """Resolve a --device selector (or config.default_device) against the
    physical devices currently attached, returning a Config with
    at_port/qmi_device/interface/lpac_qmi_device/lpac_at_device pinned to
    that one device.

    This is the fix for a confirmed real-hardware bug: with more than one
    physical modem attached, `find_responsive_at_port`/
    `discover_working_qmi_device` each independently picked "whichever
    candidate responds first," with no guarantee they picked the same
    physical device -- producing a `device status` response mixing SIM/
    ICCID from one modem with home_network from another. Raises
    SafetyError instead of guessing when the selection is ambiguous or
    doesn't match anything attached.
    """
    selector = device or config.default_device
    if config.at_port and config.qmi_device:
        return config  # fully pinned already, nothing to resolve
    devices = discover_devices()
    if selector:
        matches = [d for d in devices if selector in (d["label"], d["serial"], d["usb_path"])]
        if not matches:
            raise SafetyError(f"no attached device matches --device '{selector}' (see `device list`)")
        chosen = matches[0]
    elif not devices:
        return config  # nothing found at all; let the existing per-check errors report that
    elif len(devices) == 1:
        chosen = devices[0]
    else:
        labels = [d["label"] for d in devices]
        raise SafetyError(f"{len(devices)} devices found ({labels}) but none selected -- pass --device <label>")

    # the AT probing below sends real AT commands to find which of this
    # device's several ttyUSB* candidates actually answers -- exactly the
    # operation that collided with a concurrent sms-sync/notify run on real
    # hardware before at_port/qmi_device pinning removed the *repeated*
    # case; still needs protection for the first-resolution / unpinned case.
    qmi_candidates = chosen["qmi_devices"]
    with device_lock(chosen["label"]):
        at_port = config.at_port or find_responsive_port_among(chosen["at_ports"])
        if config.qmi_device:
            qmi_device = config.qmi_device
        elif len(qmi_candidates) == 1:
            # Exactly one QMI node for this device -> use it directly and do
            # NOT probe. The probe (find_working_qmi_device_among) exists only
            # to pick among *multiple* candidates; with a single one it adds
            # no information but costs a qmicli QMI transaction on every call.
            # That matters because resolve_device_config runs at the start of
            # every operation -- including the background sms-sync loop, which
            # is otherwise pure AT and needs no QMI at all. On firmware where
            # qmicli's client *release* hangs (these qmi_wwan_q EC25 units --
            # see TROUBLESHOOTING.md, the "couldn't release client" errors),
            # each such probe leaks a QMI CID; a 30s sms-sync loop then slowly
            # exhausts the modem's small CID pool until QMI wedges entirely
            # and only a USB power-cycle recovers it. Skipping the pointless
            # probe removes that continuous leak.
            qmi_device = qmi_candidates[0]
        else:
            # Multiple candidates: probe to pick a working one, but still fall
            # back to the chosen device's *own* first node rather than None --
            # None let get_device_status/get_qmi_status fall back to a
            # system-wide QMI scan that crosses into another physical device's
            # node, silently reporting the wrong SIM's QMI data. The AT side
            # deliberately has no such fallback: a device has several ttyUSB*
            # and only one answers AT, so there the probe is the only way to
            # know which.
            qmi_device = find_working_qmi_device_among(qmi_candidates) or (qmi_candidates[0] if qmi_candidates else None)
    interface = config.interface or (chosen["interfaces"][0] if chosen["interfaces"] else None)
    return dataclasses.replace(
        config,
        at_port=at_port,
        qmi_device=qmi_device,
        interface=interface,
        lpac_qmi_device=config.lpac_qmi_device or qmi_device,
        lpac_at_device=config.lpac_at_device or at_port,
        device_label=config.device_label or chosen["label"],
    )


def _first_match(pattern: str, text: str) -> Optional[str]:
    match = re.search(pattern, text, re.MULTILINE)
    return match.group(1).strip() if match else None


def parse_iccid(text: str) -> Optional[str]:
    value = _first_match(r"\+QCCID:\s*([0-9A-Fa-f]+)", text)
    return value.rstrip("Ff") if value else None


def parse_imsi(text: str) -> Optional[str]:
    for line in text.splitlines():
        line = line.strip()
        if re.fullmatch(r"\d{14,16}", line):
            return line
    return None


def parse_subscriber_number(text: str) -> Optional[str]:
    """Many SIMs (data-only/IoT SIMs especially) never have this written to
    them, so AT+CNUM returning OK with no +CNUM line is common and expected,
    not a failure -- there's simply no number to report for that SIM."""
    return _first_match(r'\+CNUM:\s*"[^"]*",\s*"([^"]+)"', text)


def parse_csq(text: str) -> dict:
    value = _first_match(r"\+CSQ:\s*(\d+),(\d+)", text)
    if not value:
        m = re.search(r"\+CSQ:\s*(\d+),(\d+)", text)
    else:
        m = re.search(r"\+CSQ:\s*(\d+),(\d+)", text)
    if not m:
        return {"rssi_raw": None, "ber": None, "rssi_dbm": None}
    raw = int(m.group(1))
    dbm = None if raw == 99 else -113 + raw * 2
    return {"rssi_raw": raw, "ber": int(m.group(2)), "rssi_dbm": dbm}


def parse_registration(text: str, prefix: str = "CEREG") -> dict:
    m = re.search(rf"\+{prefix}:\s*\d+,(\d+)", text)
    if not m:
        m = re.search(rf"\+{prefix}:\s*(\d+)", text)
    code = m.group(1) if m else None
    return {"code": code, "label": REG_STATE.get(code or "", "unknown")}


def parse_qnwinfo(text: str) -> dict:
    m = re.search(r'\+QNWINFO:\s*"([^"]+)","?([^",]+)"?,"([^"]+)",(\d+)', text)
    if not m:
        if "No Service" in text:
            return {"service": "No Service"}
        return {}
    return {
        "rat": m.group(1),
        "operator": m.group(2),
        "band": m.group(3),
        "channel": int(m.group(4)),
    }


def parse_apn(text: str) -> Optional[str]:
    m = re.search(r'\+CGDCONT:\s*1,"[^"]*","([^"]*)"', text)
    return m.group(1) if m else None


def parse_pdp_active(text: str) -> bool:
    m = re.search(r"\+CGACT:\s*1,(\d+)", text)
    return bool(m and m.group(1) == "1")


def parse_pdp_address(text: str) -> Optional[str]:
    m = re.search(r'\+CGPADDR:\s*1,"?([^,"\r\n]+)', text)
    if not m:
        return None
    value = m.group(1)
    return None if value == "0.0.0.0" else value


def get_device_status(config: Optional[Config] = None, *, redact: bool = True) -> dict:
    config = config or Config()
    with device_lock(lock_key_for_config(config)):
        at_port = find_responsive_at_port(config)
        # once a device is resolved/pinned, scope these to that device instead of
        # every QMI device/interface on the system -- otherwise a status response
        # for one selected device could list another physical device's QMI/net
        # nodes here even though every other field correctly reflects only the
        # selected one.
        qmi_devices = [config.qmi_device] if config.qmi_device else discover_qmi_devices()
        interfaces = [config.interface] if config.interface else discover_cellular_interfaces()
        status = {
            "ok": True,
            "at_port": at_port,
            "qmi_devices": qmi_devices,
            "interfaces": interfaces,
            "sim": {},
            "radio": {},
            "data": {},
            "qmi": {},
            "raw_available": bool(at_port),
        }
        if not at_port:
            status["ok"] = False
            status["error"] = "no AT port found"
            return status

        outputs: Dict[str, str] = {}
        for command in ["AT+QCCID", "AT+CIMI", "AT+CNUM", "AT+CSQ", "AT+CEREG?", "AT+CREG?", "AT+CGREG?", "AT+COPS?", "AT+QNWINFO", "AT+CGDCONT?", "AT+CGACT?", "AT+CGPADDR"]:
            try:
                outputs[command] = run_at(at_port, command)
            except OSError as exc:
                status["ok"] = False
                status["error"] = f"failed to open {at_port}: {exc}"
                return status

        combined_output = "\n".join(outputs.values())
        if "Permission denied" in combined_output:
            status["ok"] = False
            status["error"] = f"permission denied opening {at_port}; run as root or add the user to the modem device group"
            return status

        if not any(output.strip() for output in outputs.values()):
            status["ok"] = False
            status["error"] = "AT port opened but no AT responses were received"
            return status

        iccid = parse_iccid(outputs["AT+QCCID"])
        imsi = parse_imsi(outputs["AT+CIMI"])
        number = parse_subscriber_number(outputs["AT+CNUM"])
        status["sim"] = {
            "iccid": mask_identifier(iccid) if redact else iccid,
            "imsi": mask_identifier(imsi) if redact else imsi,
            "number": mask_identifier(number) if redact else number,
        }
        status["radio"] = {
            "signal": parse_csq(outputs["AT+CSQ"]),
            "eps_registration": parse_registration(outputs["AT+CEREG?"], "CEREG"),
            "cs_registration": parse_registration(outputs["AT+CREG?"], "CREG"),
            "gprs_registration": parse_registration(outputs["AT+CGREG?"], "CGREG"),
            "network": parse_qnwinfo(outputs["AT+QNWINFO"]),
        }
        status["data"] = {
            "apn": parse_apn(outputs["AT+CGDCONT?"]),
            "pdp_active": parse_pdp_active(outputs["AT+CGACT?"]),
            "pdp_address": parse_pdp_address(outputs["AT+CGPADDR"]),
        }
        # The QMI section is supplementary -- signal/registration/data above
        # all come from AT, and diagnose_data_connection reads none of the
        # qmi fields. AT-only mode skips it entirely so nothing touches an
        # unusable QMI stack (qmi_wwan_q CID leak; see TROUBLESHOOTING.md).
        if config.qmi_status_enabled:
            status["qmi"] = get_qmi_status(config, redact=redact)
        else:
            status["qmi"] = {"skipped": "qmi disabled (AT-only mode)"}
        return status
