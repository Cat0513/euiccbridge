from __future__ import annotations

import json
import os
from typing import Any, Optional, Sequence

from .config import Config
from .device import find_responsive_at_port
from .qmi import discover_working_qmi_device
from .runner import CommandResult, run_command
from .security import SafetyError, mask_identifier, require_confirm


DEFAULT_LPAC_COMMANDS = {
    "info": ["chip", "info"],
    "list": ["profile", "list"],
    "download": ["profile", "download", "-a", "{activation_code}"],
    "enable": ["profile", "enable", "{iccid}"],
    "disable": ["profile", "disable", "{iccid}"],
    "delete": ["profile", "delete", "{iccid}"],
    "notifications": ["notification", "process"],
}


def _ensure_vohive_not_active() -> None:
    result = run_command(["systemctl", "is-active", "vohive"], timeout=5)
    if result.stdout.strip() == "active":
        raise SafetyError("vohive.service is active; stop it before eSIM write operations")


def _run_lpac(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> CommandResult:
    env = os.environ.copy()
    env["LPAC_APDU"] = config.lpac_apdu
    env["LPAC_HTTP"] = config.lpac_http
    qmi_device = config.lpac_qmi_device or discover_working_qmi_device(config)
    at_device = config.lpac_at_device or find_responsive_at_port(config)
    if qmi_device:
        env["LPAC_APDU_QMI_DEVICE"] = qmi_device
    if at_device:
        env["LPAC_APDU_AT_DEVICE"] = at_device
    return run_command([config.lpac_path, *args], input_text=input_text, timeout=180, env=env)


def _lpac(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> dict:
    return _run_lpac(config, args, input_text=input_text).to_dict(redact=True)


def _iter_lpac_json_objects(stdout: str):
    """lpac prints one JSON object per line; ignore any non-JSON noise."""
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _last_lpac_payload(stdout: str) -> Optional[dict]:
    """Return the payload of the last `{"type": "lpa", ...}` line.

    lpac can emit progress/notification lines before the final result, so the
    last matching line is the authoritative one.
    """
    payload = None
    for obj in _iter_lpac_json_objects(stdout):
        if isinstance(obj, dict) and obj.get("type") == "lpa" and "payload" in obj:
            payload = obj["payload"]
    return payload


def _parse_chip_info(data: dict) -> dict:
    euicc_info2 = data.get("EUICCInfo2") or {}
    card_resource = euicc_info2.get("extCardResource") or {}
    addresses = data.get("EuiccConfiguredAddresses") or {}
    return {
        "eid": mask_identifier(data.get("eidValue")),
        "root_ds": addresses.get("rootDsAddress"),
        "firmware": euicc_info2.get("euiccFirmwareVer"),
        "profile_version": euicc_info2.get("profileVersion"),
        "svn": euicc_info2.get("svn"),
        "sas": euicc_info2.get("sasAcreditationNumber"),
        "free_nvram_bytes": card_resource.get("freeNonVolatileMemory"),
        "free_volatile_bytes": card_resource.get("freeVolatileMemory"),
        "installed_applications": card_resource.get("installedApplication"),
    }


def _parse_profile(entry: dict) -> dict:
    nickname = entry.get("profileNickname")
    return {
        "iccid": mask_identifier(entry.get("iccid")),
        "name": nickname if nickname else entry.get("profileName"),
        "provider": entry.get("serviceProviderName"),
        "state": entry.get("profileState"),
        "class": entry.get("profileClass"),
    }


def _parse_profile_list(data: Any) -> list:
    if not isinstance(data, list):
        return []
    return [_parse_profile(item) for item in data if isinstance(item, dict)]


def _structured_or_fallback(result: CommandResult, data_type: type) -> tuple:
    """Return (payload_data, fallback_dict_or_None).

    If lpac failed, or its output could not be parsed into the expected
    shape, fall back to the previous redacted raw-stdout representation so
    callers still see something actionable.
    """
    if not result.ok:
        return None, result.to_dict(redact=True)
    payload = _last_lpac_payload(result.stdout)
    data = payload.get("data") if payload else None
    if payload is None or payload.get("code") != 0 or not isinstance(data, data_type):
        fallback = result.to_dict(redact=True)
        fallback["ok"] = False
        if payload is not None:
            fallback["lpac_message"] = payload.get("message")
        return None, fallback
    return data, None


def _lpac_args(config: Config, action: str, **values: str) -> Sequence[str]:
    template = config.lpac_commands.get(action) or DEFAULT_LPAC_COMMANDS[action]
    args = []
    for item in template:
        rendered = item
        for key, value in values.items():
            rendered = rendered.replace("{" + key + "}", value)
        args.append(rendered)
    return args


def _process_notifications_if_enabled(config: Config) -> Optional[dict]:
    if not config.auto_process_notifications:
        return None
    return _lpac(config, _lpac_args(config, "notifications"))


def esim_info(config: Optional[Config] = None) -> dict:
    config = config or Config()
    result = _run_lpac(config, _lpac_args(config, "info"))
    data, fallback = _structured_or_fallback(result, dict)
    if fallback is not None:
        return fallback
    parsed = _parse_chip_info(data)
    parsed["ok"] = True
    return parsed


def esim_list(config: Optional[Config] = None) -> dict:
    config = config or Config()
    result = _run_lpac(config, _lpac_args(config, "list"))
    data, fallback = _structured_or_fallback(result, list)
    if fallback is not None:
        return fallback
    return {"ok": True, "profiles": _parse_profile_list(data)}


def esim_download(activation_code: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    require_confirm(confirm, "eSIM download")
    _ensure_vohive_not_active()
    config = config or Config()
    result = _lpac(config, _lpac_args(config, "download", activation_code=activation_code))
    result["notification_result"] = _process_notifications_if_enabled(config)
    result["activation_code"] = "REDACTED"
    return result


def esim_enable(iccid: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    require_confirm(confirm, "eSIM enable")
    _ensure_vohive_not_active()
    config = config or Config()
    result = _lpac(config, _lpac_args(config, "enable", iccid=iccid))
    result["notification_result"] = _process_notifications_if_enabled(config)
    return result


def esim_disable(iccid: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    require_confirm(confirm, "eSIM disable")
    _ensure_vohive_not_active()
    config = config or Config()
    result = _lpac(config, _lpac_args(config, "disable", iccid=iccid))
    result["notification_result"] = _process_notifications_if_enabled(config)
    return result


def esim_delete(iccid: str, config: Optional[Config] = None, *, confirm: bool = False, force: bool = False) -> dict:
    require_confirm(confirm, "eSIM delete")
    if not force:
        raise SafetyError("eSIM delete requires --force in addition to --confirm")
    _ensure_vohive_not_active()
    config = config or Config()
    result = _lpac(config, _lpac_args(config, "delete", iccid=iccid))
    result["notification_result"] = _process_notifications_if_enabled(config)
    return result
