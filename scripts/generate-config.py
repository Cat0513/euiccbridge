#!/usr/bin/env python3
"""Generates /opt/euiccbridge/{config,notify,email_notify}.config.json from
environment variables, run once at container startup (see
docker-entrypoint.sh) before the sync/notify loops start.

This is the single source of truth for those three files inside the
container -- they are regenerated (overwritten) on every start, so edit
.env, not these files directly. Power users who need config fields this
doesn't cover (lpac_commands, sms_storage, ...) can still bind-mount a
custom file elsewhere and point EUICCBRIDGE_CONFIG at it, bypassing
generation entirely (this script only ever writes the default path).

Reads (all optional -- see .env.example for the full list and defaults):
    EUICCBRIDGE_SMS_ALLOWED_NUMBERS  comma-separated
    EUICCBRIDGE_SMS_DAILY_LIMIT
    EUICCBRIDGE_SMTP_HOST            presence of this decides whether
                                      email-notify config is generated at
                                      all -- leave unset/empty to skip it
    EUICCBRIDGE_SMTP_PORT
    EUICCBRIDGE_SMTP_USER
    EUICCBRIDGE_SMTP_PASSWORD
    EUICCBRIDGE_SMTP_USE_TLS
    EUICCBRIDGE_SMTP_FROM            defaults to EUICCBRIDGE_SMTP_USER
    EUICCBRIDGE_SMTP_TO
"""

from __future__ import annotations

import json
import os

CONFIG_DIR = "/opt/euiccbridge"


def _bool_env(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in ("false", "0", "no", "off")


def generate(config_dir: str = CONFIG_DIR) -> dict:
    """Writes the config files and returns {"notify_enabled": bool} for
    callers that want to know whether email notification was configured."""
    os.makedirs(config_dir, exist_ok=True)

    allowed_numbers = [n.strip() for n in os.environ.get("EUICCBRIDGE_SMS_ALLOWED_NUMBERS", "").split(",") if n.strip()]
    # AT-only mode: EUICCBRIDGE_QMI=off routes eSIM over AT and skips every
    # supplementary QMI query -- for hardware whose QMI stack is unusable
    # (qmi_wwan_q CID leak; see docs/TROUBLESHOOTING.md). EUICCBRIDGE_LPAC_APDU
    # overrides the eSIM backend explicitly if you need something other than
    # what the QMI on/off default implies.
    qmi_enabled = _bool_env("EUICCBRIDGE_QMI", True)
    lpac_apdu = os.environ.get("EUICCBRIDGE_LPAC_APDU", "").strip() or ("qmi" if qmi_enabled else "at")
    config = {
        "sms_allowed_numbers": allowed_numbers,
        "sms_daily_limit": int(os.environ.get("EUICCBRIDGE_SMS_DAILY_LIMIT", "5") or "5"),
        "lpac_apdu": lpac_apdu,
        "qmi_status_enabled": qmi_enabled,
    }
    with open(os.path.join(config_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)

    notify_config_path = os.path.join(config_dir, "notify.config.json")
    email_config_path = os.path.join(config_dir, "email_notify.config.json")

    smtp_host = os.environ.get("EUICCBRIDGE_SMTP_HOST", "").strip()
    if not smtp_host:
        # No SMTP configured -- remove any stale generated files from a
        # previous run so a half-configured leftover can't be picked up.
        for path in (notify_config_path, email_config_path):
            if os.path.exists(path):
                os.remove(path)
        return {"notify_enabled": False}

    smtp_user = os.environ.get("EUICCBRIDGE_SMTP_USER", "")
    email_config = {
        "smtp_host": smtp_host,
        "smtp_port": int(os.environ.get("EUICCBRIDGE_SMTP_PORT", "587") or "587"),
        "smtp_user": smtp_user,
        "smtp_password": os.environ.get("EUICCBRIDGE_SMTP_PASSWORD", ""),
        "use_tls": _bool_env("EUICCBRIDGE_SMTP_USE_TLS", True),
        "from_addr": os.environ.get("EUICCBRIDGE_SMTP_FROM", "").strip() or smtp_user,
        "to_addr": os.environ.get("EUICCBRIDGE_SMTP_TO", ""),
    }
    with open(email_config_path, "w", encoding="utf-8") as fh:
        json.dump(email_config, fh, indent=2)
    os.chmod(email_config_path, 0o600)

    notify_config = {
        "euiccbridge_config": os.path.join(config_dir, "config.json"),
        "hook_command": f"python3 /app/scripts/sms_email_notify.py {email_config_path}",
    }
    with open(notify_config_path, "w", encoding="utf-8") as fh:
        json.dump(notify_config, fh, indent=2)

    return {"notify_enabled": True}


def main() -> int:
    result = generate()
    if result["notify_enabled"]:
        print("[generate-config] wrote config.json, notify.config.json, email_notify.config.json (SMTP configured)")
    else:
        print("[generate-config] wrote config.json (EUICCBRIDGE_SMTP_HOST not set -- email notify disabled)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
