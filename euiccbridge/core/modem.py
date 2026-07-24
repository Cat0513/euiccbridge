"""Modem control helpers (manual recovery only -- never auto-invoked)."""

from __future__ import annotations

import time
from typing import Optional

from .config import Config
from .device import find_responsive_at_port, run_at
from .device_jobs import run_for_config
from .device_lock import lock_key_for_config
from .security import audit_event, require_confirm


def cfun_reset(
    config: Optional[Config] = None,
    *,
    confirm: bool = False,
    off_seconds: float = 3.0,
    settle_seconds: float = 5.0,
) -> dict:
    """Soft-reset radio via AT+CFUN=0 then AT+CFUN=1 on the device's AT port.

    Confirmed on real hardware to clear UIM ``voltage-mismatch`` so eSIM/QMI
    logical channels work again. **Must be user-initiated** (CLI confirm /
    API confirm / WebUI button) -- never call this from automatic eSIM paths.
    """
    require_confirm(confirm, "modem CFUN radio reset (temporary cellular drop)")
    config = config or Config()

    def _body() -> dict:
        at_port = find_responsive_at_port(config)
        if not at_port:
            return {"ok": False, "error": "no responsive AT port found", "error_type": "no_at_port"}

        steps = []
        raw0 = run_at(at_port, "AT+CFUN=0", timeout=8)
        steps.append({"command": "AT+CFUN=0", "raw": raw0[-500:]})
        if "ERROR" in raw0 and "OK" not in raw0:
            return {
                "ok": False,
                "error": "AT+CFUN=0 failed",
                "error_type": "at_error",
                "at_port": at_port,
                "steps": steps,
            }

        time.sleep(off_seconds)

        raw1 = run_at(at_port, "AT+CFUN=1", timeout=15)
        steps.append({"command": "AT+CFUN=1", "raw": raw1[-500:]})
        if "ERROR" in raw1 and "OK" not in raw1:
            return {
                "ok": False,
                "error": "AT+CFUN=1 failed",
                "error_type": "at_error",
                "at_port": at_port,
                "steps": steps,
            }

        time.sleep(settle_seconds)
        raw_pin = run_at(at_port, "AT+CPIN?", timeout=5)
        steps.append({"command": "AT+CPIN?", "raw": raw_pin[-300:]})

        audit_event(
            "modem.cfun_reset",
            "ok",
            {"device": config.device_label, "at_port": at_port},
            config.audit_path,
        )
        return {
            "ok": True,
            "device_label": config.device_label,
            "at_port": at_port,
            "steps": steps,
            "note": "Radio soft-reset completed; wait a few seconds before eSIM operations if needed.",
        }

    # Long flock: CFUN cycle sleeps several seconds under the lock so SMS/eSIM
    # cannot interleave mid-reset.
    return run_for_config(
        config,
        _body,
        job_name="modem.cfun_reset",
        timeout=60.0,
        flock_timeout=60.0,
    )
