from __future__ import annotations

from typing import Optional

from .config import Config
from .runner import command_exists, run_command
from .security import SafetyError, audit_event, ensure_allowlisted_number, require_confirm


def list_sms(config: Optional[Config] = None) -> dict:
    if command_exists("mmcli"):
        result = run_command(["mmcli", "-m", "any", "--messaging-list-sms"], timeout=20)
        return result.to_dict(redact=True)
    return {"ok": False, "error": "mmcli not found; AT SMS listing is not implemented yet"}


def send_sms(number: str, text: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    config = config or Config()
    require_confirm(confirm, "SMS send")
    ensure_allowlisted_number(number, config.sms_allowed_numbers)
    if not command_exists("mmcli"):
        raise SafetyError("mmcli not found; refusing to send SMS without validated backend")
    create = run_command(["mmcli", "-m", "any", "--messaging-create-sms", f"text={text},number={number}"], timeout=20)
    if not create.ok:
        audit_event("sms.send", "create_failed", {"number": number}, config.audit_path)
        return create.to_dict(redact=True)
    audit_event("sms.send", "created", {"number": number}, config.audit_path)
    return create.to_dict(redact=True)

