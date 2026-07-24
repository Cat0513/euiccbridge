"""Classify modem/eUICC failures and attach optional manual recovery hints.

Recovery is never automatic: callers (CLI/WebUI) show the hint and the user
runs ``modem cfun-reset`` (or unplugs USB) deliberately.
"""

from __future__ import annotations

from typing import Any, Optional


def _blob(result: dict) -> str:
    parts = [
        str(result.get("error") or ""),
        str(result.get("stderr") or ""),
        str(result.get("stdout") or ""),
        str(result.get("lpac_message") or ""),
        str(result.get("message") or ""),
    ]
    return "\n".join(parts).lower()


def classify_sim_power_fault(result: dict) -> bool:
    """True when the failure matches the voltage-mismatch / QMI Internal class."""
    if result.get("ok"):
        return False
    text = _blob(result)
    if "voltage-mismatch" in text or "voltage mismatch" in text:
        return True
    # lpac open-channel failures seen on real hardware when UIM is wedged
    if "open logical channel" in text and ("internal" in text or "protocol error (3)" in text):
        return True
    if "euicc_init" in text and "internal" in text:
        return True
    if "qmi protocol error (3)" in text:
        return True
    return False


def cfun_reset_recovery(device_label: Optional[str] = None) -> dict:
    device = device_label or "<device-label>"
    return {
        "suggested": "cfun_reset",
        "hint": (
            "Modem UIM may be in a bad power/protocol state (e.g. voltage-mismatch). "
            "A radio soft-reset (AT+CFUN=0 then AT+CFUN=1) often recovers it; "
            "this is not run automatically. If it still fails, unplug/replug the USB modem."
        ),
        "cli": f"python3 -m euiccbridge --device {device} modem cfun-reset --confirm --json",
        "api": "POST /api/modem/cfun-reset",
        "api_body": {"confirm": True},
        "device": device_label,
    }


def annotate_recovery(result: dict, *, device_label: Optional[str] = None) -> dict:
    """If ``result`` looks like a sim power fault, attach recovery metadata.

    Leaves successful results and unrelated errors unchanged (aside from
    copying into a new dict only when annotating).
    """
    if not isinstance(result, dict) or result.get("ok"):
        return result
    if result.get("recovery"):
        return result
    if not classify_sim_power_fault(result):
        return result
    out = dict(result)
    out["error_type"] = out.get("error_type") or "sim_power_fault"
    if not out.get("error"):
        # Surface a short message when only raw lpac stderr was present
        err = (out.get("stderr") or out.get("lpac_message") or "modem/eUICC hardware error").strip()
        out["error"] = err.split("\n")[0][:300]
    out["recovery"] = cfun_reset_recovery(device_label)
    return out


def annotate_if_failed(result: dict, *, device_label: Optional[str] = None) -> dict:
    """Annotate failed dict results; pass through non-dicts unchanged."""
    if not isinstance(result, dict):
        return result
    return annotate_recovery(result, device_label=device_label)
