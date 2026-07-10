from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Iterable, Optional


IDENTIFIER_RE = re.compile(r"\b\d{14,32}\b")
LPA_RE = re.compile(r"LPA:1\$[^ \n\r\t]+", re.IGNORECASE)


class SafetyError(RuntimeError):
    pass


def mask_identifier(value: Optional[str], keep: int = 4) -> Optional[str]:
    if value is None:
        return None
    value = str(value)
    if len(value) <= keep:
        return "*" * len(value)
    return "*" * (len(value) - keep) + value[-keep:]


def redact_text(text: str) -> str:
    text = LPA_RE.sub("LPA:1$***REDACTED***", text)
    return IDENTIFIER_RE.sub(lambda m: mask_identifier(m.group(0)) or "", text)


def require_confirm(confirm: bool, action: str) -> None:
    if not confirm:
        raise SafetyError(f"{action} requires explicit confirmation")


def ensure_allowlisted_number(number: str, allowlist: Iterable[str]) -> None:
    if number not in set(allowlist):
        raise SafetyError(f"SMS recipient {mask_identifier(number)} is not allowlisted")


def audit_event(action: str, result: str, details: Optional[dict] = None, audit_path: str = "/var/lib/euiccbridge/audit.jsonl") -> None:
    path = Path(audit_path)
    record = {
        "ts": int(time.time()),
        "action": action,
        "result": result,
        "details": details or {},
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(redact_text(json.dumps(record, ensure_ascii=True)) + "\n")
    except OSError:
        # Auditing should not crash read-only diagnostics. Callers can enforce
        # stronger policy for production services.
        return
