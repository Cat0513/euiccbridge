from __future__ import annotations

import os
from typing import Optional, Sequence

from .config import Config
from .device import find_responsive_at_port
from .qmi import discover_working_qmi_device
from .runner import run_command
from .security import SafetyError, require_confirm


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


def _lpac(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> dict:
    env = os.environ.copy()
    env["LPAC_APDU"] = config.lpac_apdu
    env["LPAC_HTTP"] = config.lpac_http
    qmi_device = config.lpac_qmi_device or discover_working_qmi_device(config)
    at_device = config.lpac_at_device or find_responsive_at_port(config)
    if qmi_device:
        env["LPAC_APDU_QMI_DEVICE"] = qmi_device
    if at_device:
        env["LPAC_APDU_AT_DEVICE"] = at_device
    result = run_command([config.lpac_path, *args], input_text=input_text, timeout=180, env=env)
    return result.to_dict(redact=True)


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
    return _lpac(config, _lpac_args(config, "info"))


def esim_list(config: Optional[Config] = None) -> dict:
    config = config or Config()
    return _lpac(config, _lpac_args(config, "list"))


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
