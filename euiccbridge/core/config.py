from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Dict, List, Optional

from .security import audit_event, mask_identifier


DEFAULT_CONFIG_PATHS = (
    "/opt/euiccbridge/config.json",
    "./euiccbridge.config.json",
)


@dataclass
class Config:
    at_port: Optional[str] = None
    qmi_device: Optional[str] = None
    interface: Optional[str] = None
    # Fallback for `--device` when it's omitted and more than one physical
    # device is attached -- a label from `device list` (USB serial if the
    # hardware reports one, otherwise its USB bus-port path e.g. "5-3").
    default_device: Optional[str] = None
    # Set by resolve_device_config() when it resolves a --device/
    # default_device selection against discover_devices(); used to tag SMS
    # rows and scope the daily send limit per physical device rather than
    # globally. Not meant to be hand-edited in a single-device config.
    device_label: Optional[str] = None
    sms_allowed_numbers: List[str] = field(default_factory=list)
    sms_daily_limit: int = 5
    sms_storage: str = "ME"
    sms_db_path: str = "/var/lib/euiccbridge/sms.db"
    # Documents the interval euiccbridge-sms-sync.timer is deployed with
    # (scripts/euiccbridge-sms-sync.timer). Not read by the CLI at runtime --
    # systemd timers are static units -- but kept here as the single source
    # of truth for what that value should be, e.g. for a future `doctor`
    # check that the deployed timer matches.
    sms_poll_interval_seconds: int = 30
    audit_path: str = "/var/lib/euiccbridge/audit.jsonl"
    lpac_path: str = "lpac"
    lpac_apdu: str = "qmi"
    lpac_http: str = "curl"
    lpac_qmi_device: Optional[str] = None
    lpac_at_device: Optional[str] = None
    # AT-only mode: when False, skip every supplementary QMI query (the
    # `qmi` section of `device status`, doctor's QMI check). The QMI info is
    # redundant with the AT-derived radio/data fields, so this loses nothing
    # functional -- it exists for hardware whose QMI stack is unusable (e.g.
    # the qmi_wwan_q driver where qmicli leaks a CID on every call and wedges
    # the modem; see docs/TROUBLESHOOTING.md). Pair with lpac_apdu="at" to
    # avoid QMI entirely. Set via EUICCBRIDGE_QMI in .env.
    qmi_status_enabled: bool = True
    auto_process_notifications: bool = True
    lpac_commands: Dict[str, List[str]] = field(default_factory=dict)


def load_config(path: Optional[str] = None) -> Config:
    candidates = [path] if path else list(DEFAULT_CONFIG_PATHS)
    for candidate in candidates:
        if not candidate:
            continue
        p = Path(candidate)
        if p.exists():
            with p.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return Config(**data)
    return Config()


def _resolve_config_path(path: Optional[str] = None) -> str:
    """Find the config file `load_config` would read, or a sensible default
    to create one at if none exists yet."""
    candidates = [path] if path else list(DEFAULT_CONFIG_PATHS)
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return path or DEFAULT_CONFIG_PATHS[-1]


def _read_raw_config(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_raw_config(path: str, data: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def list_sms_allowlist(path: Optional[str] = None) -> dict:
    resolved = _resolve_config_path(path)
    data = _read_raw_config(resolved)
    return {"ok": True, "config_path": resolved, "sms_allowed_numbers": data.get("sms_allowed_numbers", [])}


def add_sms_allowlist_number(number: str, path: Optional[str] = None) -> dict:
    resolved = _resolve_config_path(path)
    data = _read_raw_config(resolved)
    numbers = list(data.get("sms_allowed_numbers", []))
    added = number not in numbers
    if added:
        numbers.append(number)
        data["sms_allowed_numbers"] = numbers
        _write_raw_config(resolved, data)
    audit_event(
        "sms.allowlist.add",
        "added" if added else "already_present",
        {"number": mask_identifier(number)},
        data.get("audit_path", Config.audit_path),
    )
    return {"ok": True, "config_path": resolved, "added": added, "sms_allowed_numbers": numbers}


def remove_sms_allowlist_number(number: str, path: Optional[str] = None) -> dict:
    resolved = _resolve_config_path(path)
    data = _read_raw_config(resolved)
    numbers = list(data.get("sms_allowed_numbers", []))
    removed = number in numbers
    if removed:
        numbers = [n for n in numbers if n != number]
        data["sms_allowed_numbers"] = numbers
        _write_raw_config(resolved, data)
    audit_event(
        "sms.allowlist.remove",
        "removed" if removed else "not_present",
        {"number": mask_identifier(number)},
        data.get("audit_path", Config.audit_path),
    )
    return {"ok": True, "config_path": resolved, "removed": removed, "sms_allowed_numbers": numbers}
