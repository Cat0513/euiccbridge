from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Dict, List, Optional


DEFAULT_CONFIG_PATHS = (
    "/opt/euiccbridge/config.json",
    "./euiccbridge.config.json",
)


@dataclass
class Config:
    at_port: Optional[str] = None
    qmi_device: Optional[str] = None
    interface: Optional[str] = None
    sms_allowed_numbers: List[str] = field(default_factory=list)
    sms_daily_limit: int = 5
    audit_path: str = "/var/lib/euiccbridge/audit.jsonl"
    lpac_path: str = "lpac"
    lpac_apdu: str = "qmi"
    lpac_http: str = "curl"
    lpac_qmi_device: Optional[str] = None
    lpac_at_device: Optional[str] = None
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
