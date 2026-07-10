from __future__ import annotations

from dataclasses import dataclass
import subprocess
from typing import Iterable, Optional, Sequence

from .security import redact_text


@dataclass
class CommandResult:
    args: Sequence[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def to_dict(self, redact: bool = True) -> dict:
        stdout = redact_text(self.stdout) if redact else self.stdout
        stderr = redact_text(self.stderr) if redact else self.stderr
        return {
            "args": list(self.args),
            "returncode": self.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": self.timed_out,
            "ok": self.ok,
        }


def _to_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_command(
    args: Sequence[str],
    *,
    input_text: Optional[str] = None,
    timeout: int = 20,
    env: Optional[dict] = None,
) -> CommandResult:
    try:
        proc = subprocess.run(
            list(args),
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=False,
        )
        return CommandResult(args=args, returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            args=args,
            returncode=124,
            stdout=_to_text(exc.stdout),
            stderr=_to_text(exc.stderr) or "command timed out",
            timed_out=True,
        )
    except FileNotFoundError as exc:
        return CommandResult(args=args, returncode=127, stdout="", stderr=str(exc))


def command_exists(name: str) -> bool:
    return run_command(["/usr/bin/env", "sh", "-c", f"command -v {name} >/dev/null 2>&1"], timeout=5).ok
